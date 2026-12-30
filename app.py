"""
app.py — SwiftShip Logistics Live Reconciliation Dashboard (Streamlit)

Must-haves included:
  - KPIs: Total $ at risk, SLA breach rate, Overcharges found, Quarantined records
  - Filters: Carrier, Customer Tier, Exception Type
  - Side-by-side record viewer: ERP order | Tracking events | Billing invoices
  - Top 3 fixes ranked with exact numbers + Top 3 root causes + 2 grounded emails

Stretch features included (no external API keys required):
  1. Edit a quarantined record in the UI and replay it into the pipeline
  2. "Simulate dirty feed" button (includes an ERP batch with renamed columns!)
  3. Approve Dispute / Mark Resolved / Escalate buttons saved to SQLite audit_log
"""

import json
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from config import (
    BILLING_TOLERANCE_USD,
    DATA_DIR,
    DB_PATH,
    FX_RATES_TO_USD,
    REFERENCE_TIME_ISO,
    SLA_PENALTY_RULES,
    STALLED_HOURS_THRESHOLD,
)
from db import get_connection, init_db
from diagnose import (
    generate_carrier_dispute_email,
    generate_customer_update_email,
    get_top_3_root_causes,
    verify_email_grounding,
)
from generate_seed_data import generate_all
from ingest import ingest_all, replay_quarantined_record, simulate_dirty_feed
from reconcile import (
    get_breakdown_by_carrier,
    get_breakdown_by_type,
    get_kpis,
    get_top_3_fixes,
    reconcile_all,
)

# Page setup
st.set_page_config(
    page_title="SwiftShip Logistics — Revenue Reconciliation",
    page_icon="📦",
    layout="wide",
)


def bootstrap_database():
    """
    Make sure the database is ready on first load (works automatically
    when deployed to Streamlit Cloud with zero manual setup).
    """
    init_db(DB_PATH)
    conn = get_connection(DB_PATH)
    count = conn.execute("SELECT COUNT(*) FROM erp_orders").fetchone()[0]
    conn.close()

    if count == 0:
        if not (DATA_DIR / "erp_orders.csv").exists():
            generate_all()
        ingest_all(DATA_DIR, DB_PATH)
        reconcile_all(DB_PATH)


def reset_demo_database():
    """Wipe and rebuild the clean demo dataset from scratch."""
    conn = get_connection(DB_PATH)
    for table in ("erp_orders", "tracking_events", "invoices", "quarantine", "exceptions", "audit_log"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()
    generate_all()
    ingest_all(DATA_DIR, DB_PATH)
    reconcile_all(DB_PATH)


def save_audit_action(exception_id, order_id, action, note):
    """Save an ops decision (Approve Dispute / Mark Resolved / Escalate) to SQLite."""
    conn = get_connection(DB_PATH)
    conn.execute(
        """
        INSERT INTO audit_log (exception_id, order_id, action, note, acted_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (exception_id, order_id, action, note.strip(), datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()
    reconcile_all(DB_PATH)


# Ensure DB exists and is populated
bootstrap_database()

# ---------------- Sidebar Controls ----------------
st.sidebar.title("SwiftShip Controls")
st.sidebar.caption(f"Reference clock: `{REFERENCE_TIME_ISO[:16]}Z`")

if st.sidebar.button("Simulate Dirty Feed", use_container_width=True, type="primary"):
    summary = simulate_dirty_feed(DB_PATH)
    reconcile_all(DB_PATH)
    st.sidebar.success(
        f"Live messy batch loaded!\n"
        f"- Order: `{summary['order_id']}` (renamed ERP cols)\n"
        f"- Inserted: **{summary['inserted']}**\n"
        f"- Duplicates skipped: **{summary['duplicates_skipped']}**\n"
        f"- Quarantined: **{summary['quarantined']}**"
    )

if st.sidebar.button("Re-run Safe Ingestion (Idempotency Test)", use_container_width=True):
    stats = ingest_all(DATA_DIR, DB_PATH)
    reconcile_all(DB_PATH)
    dupes = stats["ERP"]["duplicate"] + stats["Tracking"]["duplicate"] + stats["Billing"]["duplicate"]
    inserted = stats["ERP"]["inserted"] + stats["Tracking"]["inserted"] + stats["Billing"]["inserted"]
    st.sidebar.info(
        f"Re-ran all 3 seed files.\n"
        f"- New rows added: **{inserted}**\n"
        f"- Duplicates skipped: **{dupes}**"
    )

if st.sidebar.button("Reset Demo Data", use_container_width=True):
    reset_demo_database()
    st.sidebar.warning("Demo database reset to initial seed state.")
    st.rerun()

st.sidebar.divider()
st.sidebar.subheader("Filters")

conn = get_connection(DB_PATH)
all_exceptions = [
    dict(r)
    for r in conn.execute("SELECT * FROM exceptions ORDER BY dollar_impact DESC").fetchall()
]
conn.close()

carrier_options = sorted({e["carrier"] for e in all_exceptions})
tier_options = sorted({e["customer_tier"] for e in all_exceptions})
type_options = sorted({e["exception_type"] for e in all_exceptions})

selected_carriers = st.sidebar.multiselect("Carrier", carrier_options, default=carrier_options)
selected_tiers = st.sidebar.multiselect("Customer Tier", tier_options, default=tier_options)
selected_types = st.sidebar.multiselect("Exception Type", type_options, default=type_options)

# ---------------- Main Header ----------------
st.title("SwiftShip Logistics — Revenue Reconciliation")
st.caption(
    "Connects ERP orders, carrier tracking webhooks, and billing invoices. "
    "Every dollar figure is calculated in Python from SQLite."
)

# ---------------- Top KPI Strip ----------------
kpis = get_kpis(DB_PATH)
col1, col2, col3, col4 = st.columns(4)
col1.metric(
    "Total $ at Risk",
    f"${kpis['total_at_risk']:,.2f}",
    f"{kpis['total_exceptions']} exceptions found",
)
col2.metric(
    "SLA Breach Rate",
    f"{kpis['sla_breach_rate']:.1f}%",
    f"{kpis['sla_breach_count']} of {kpis['total_orders']} active orders",
)
col3.metric(
    "Overcharges Found",
    f"${kpis['overcharge_total']:,.2f}",
    f"{kpis['overcharge_count']} billing issues",
)
col4.metric(
    "Quarantined Records",
    f"{kpis['quarantined_open']}",
    "Saved with exact reason",
)

st.divider()

# ---------------- Navigation Tabs ----------------
tab_exc, tab_fixes, tab_quarantine, tab_audit = st.tabs(
    [
        "Exceptions & Inspector",
        "Top 3 Fixes & Emails",
        "Quarantine & Replay",
        "Audit Log & Rules",
    ]
)

# ==========================================================
# TAB 1: Exceptions Table + Charts + Side-by-Side Viewer
# ==========================================================
with tab_exc:
    filtered = [
        e for e in all_exceptions
        if e["carrier"] in selected_carriers
        and e["customer_tier"] in selected_tiers
        and e["exception_type"] in selected_types
    ]

    # Breakdown charts
    c_left, c_right = st.columns(2)
    with c_left:
        st.subheader("Dollar Impact by Exception Type")
        by_type = get_breakdown_by_type(DB_PATH)
        if by_type:
            df_type = pd.DataFrame(by_type).set_index("exception_type")
            st.bar_chart(df_type["total_usd"])
    with c_right:
        st.subheader("Dollar Impact by Carrier")
        by_carrier = get_breakdown_by_carrier(DB_PATH)
        if by_carrier:
            df_carrier = pd.DataFrame(by_carrier).set_index("carrier")
            st.bar_chart(df_carrier["total_usd"])

    st.subheader(f"Filtered Exceptions ({len(filtered)} of {len(all_exceptions)})")

    if not filtered:
        st.info("No exceptions match the current filters.")
    else:
        filtered_total = sum(e["dollar_impact"] for e in filtered)
        st.caption(f"Sum of filtered exceptions: **${filtered_total:,.2f}**")

        df_exc = pd.DataFrame(filtered)[
            [
                "exception_id",
                "exception_type",
                "order_id",
                "carrier",
                "customer_tier",
                "dollar_impact",
                "status",
                "summary",
            ]
        ]
        st.dataframe(
            df_exc.style.format({"dollar_impact": "${:,.2f}"}),
            use_container_width=True,
            hide_index=True,
        )

        # Side-by-side record viewer
        st.divider()
        st.subheader("Inspect Exception Side-by-Side (ERP | Tracking | Billing)")

        exc_labels = [
            f"{e['exception_id']} | {e['order_id']} | {e['exception_type']} | ${e['dollar_impact']:,.2f} [{e['status']}]"
            for e in filtered
        ]
        chosen_idx = st.selectbox(
            "Select an exception to inspect:",
            range(len(filtered)),
            format_func=lambda i: exc_labels[i],
        )
        chosen = filtered[chosen_idx]

        st.info(f"**{chosen['exception_type']} — ${chosen['dollar_impact']:,.2f}**\n\n{chosen['details']}")

        conn = get_connection(DB_PATH)
        erp_rec = conn.execute(
            "SELECT * FROM erp_orders WHERE order_id = ?", (chosen["order_id"],)
        ).fetchone()
        trk_recs = conn.execute(
            "SELECT event_id, status, event_time, carrier, location FROM tracking_events WHERE order_id = ? ORDER BY event_time ASC",
            (chosen["order_id"],),
        ).fetchall()
        inv_recs = conn.execute(
            "SELECT invoice_id, invoice_date, original_amount, currency, amount_usd, invoice_type FROM invoices WHERE order_id = ? ORDER BY invoice_date ASC",
            (chosen["order_id"],),
        ).fetchall()
        conn.close()

        s_erp, s_trk, s_inv = st.columns(3)
        with s_erp:
            st.markdown("#### ERP Order")
            if erp_rec:
                st.json(dict(erp_rec))
            else:
                st.error("No matching ERP order found (orphan record).")

        with s_trk:
            st.markdown("#### Tracking Events (sorted by time)")
            if trk_recs:
                st.dataframe(pd.DataFrame([dict(r) for r in trk_recs]), use_container_width=True, hide_index=True)
            else:
                st.warning("No tracking events recorded.")

        with s_inv:
            st.markdown("#### Billing Invoices")
            if inv_recs:
                df_inv = pd.DataFrame([dict(r) for r in inv_recs])
                st.dataframe(
                    df_inv.style.format({"amount_usd": "${:,.2f}"}),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.warning("No invoices recorded.")

        # Stretch: Action buttons saved to audit_log
        st.markdown("#### Ops Decision (saved to Audit Log)")
        note = st.text_input("Optional note for this decision:", key=f"note_{chosen['exception_id']}")
        b1, b2, b3 = st.columns(3)
        if b1.button("Approve Dispute", key=f"disp_{chosen['exception_id']}", use_container_width=True):
            save_audit_action(chosen["exception_id"], chosen["order_id"], "Approve Dispute", note)
            st.success("Dispute approved and saved to audit log.")
            st.rerun()
        if b2.button("Mark Resolved", key=f"res_{chosen['exception_id']}", use_container_width=True):
            save_audit_action(chosen["exception_id"], chosen["order_id"], "Mark Resolved", note)
            st.success("Exception marked resolved and saved to audit log.")
            st.rerun()
        if b3.button("Escalate", key=f"esc_{chosen['exception_id']}", use_container_width=True):
            save_audit_action(chosen["exception_id"], chosen["order_id"], "Escalate", note)
            st.warning("Exception escalated and saved to audit log.")
            st.rerun()

# ==========================================================
# TAB 2: Top 3 Fixes, Root Causes & Grounded Emails
# ==========================================================
with tab_fixes:
    st.subheader("Top 3 Fixes Ranked by Dollars Saved")
    fixes = get_top_3_fixes(DB_PATH)
    for fix in fixes:
        with st.container(border=True):
            st.markdown(
                f"### #{fix['rank']} — {fix['fix_name']}  \n"
                f"**Impact: ${fix['value_usd']:,.2f}** ({fix['count']} exceptions in `{fix['category']}`)  \n"
                f"{fix['why']}"
            )

    st.divider()
    st.subheader("Top 3 Exception Root Causes (Plain English)")
    for rc in get_top_3_root_causes(DB_PATH):
        with st.container(border=True):
            st.markdown(
                f"**{rc['exception_id']}** · `{rc['order_id']}` · **{rc['exception_type']}** · "
                f"**${rc['dollar_impact']:,.2f}**"
            )
            st.write(rc["root_cause"])

    st.divider()
    st.subheader("Ready-to-Send Emails (with Database Grounding Check)")

    e_col1, e_col2 = st.columns(2)

    with e_col1:
        st.markdown("#### 1. Carrier Dispute Notice")
        c_email = generate_carrier_dispute_email(DB_PATH)
        c_check = verify_email_grounding(c_email["body"], DB_PATH)
        if c_check["passed"]:
            st.success(
                f"Grounding Check PASSED — Verified {len(c_check['checked_ids'])} order IDs "
                f"and {len(c_check['checked_amounts'])} dollar amounts against SQLite."
            )
        else:
            st.error(f"Grounding Check FAILED: {c_check['errors']}")
        st.text_area("Carrier Dispute Email", c_email["body"], height=360)

    with e_col2:
        st.markdown("#### 2. Customer Update Email")
        u_email = generate_customer_update_email(DB_PATH)
        u_check = verify_email_grounding(u_email["body"], DB_PATH)
        if u_check["passed"]:
            st.success(
                f"Grounding Check PASSED — Verified {len(u_check['checked_ids'])} order IDs "
                f"and {len(u_check['checked_amounts'])} dollar amounts against SQLite."
            )
        else:
            st.error(f"Grounding Check FAILED: {u_check['errors']}")
        st.text_area("Customer Update Email", u_email["body"], height=360)

# ==========================================================
# TAB 3: Quarantine Editor & Replay (Stretch Feature)
# ==========================================================
with tab_quarantine:
    st.subheader("Quarantined Records (Never Silently Dropped)")
    st.caption("Fix a bad record below and replay it through the exact same ingestion validator.")

    conn = get_connection(DB_PATH)
    q_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM quarantine ORDER BY status ASC, id ASC").fetchall()
    ]
    conn.close()

    if not q_rows:
        st.success("Quarantine queue is empty!")
    else:
        st.dataframe(pd.DataFrame(q_rows), use_container_width=True, hide_index=True)

        open_q = [q for q in q_rows if q["status"] == "Open"]
        if open_q:
            st.divider()
            st.subheader("Edit & Replay an Open Quarantined Record")
            q_labels = [
                f"#{q['id']} [{q['source_system']}] — {q['reason']}" for q in open_q
            ]
            q_idx = st.selectbox(
                "Pick a quarantined record to fix:",
                range(len(open_q)),
                format_func=lambda i: q_labels[i],
            )
            chosen_q = open_q[q_idx]
            st.write(f"**Source System:** `{chosen_q['source_system']}`")
            st.write(f"**Why it was rejected:** {chosen_q['reason']}")

            edited_text = st.text_area(
                "Edit the JSON record to fix the error, then click Replay:",
                value=json.dumps(json.loads(chosen_q["raw_record"]), indent=2, ensure_ascii=False),
                height=230,
                key=f"q_edit_{chosen_q['id']}",
            )

            if st.button("Save & Replay into Pipeline", type="primary"):
                try:
                    edited_dict = json.loads(edited_text)
                except json.JSONDecodeError as err:
                    st.error(f"Invalid JSON syntax: {err}")
                else:
                    ok, msg = replay_quarantined_record(chosen_q["id"], edited_dict, DB_PATH)
                    if ok:
                        reconcile_all(DB_PATH)
                        st.success(f"{msg} Exception rules re-run automatically.")
                        st.rerun()
                    else:
                        st.error(msg)
        else:
            st.success("All quarantined records have been fixed and replayed!")

# ==========================================================
# TAB 4: Audit Log & Transparent Business Rules
# ==========================================================
with tab_audit:
    st.subheader("Ops Audit Log")
    conn = get_connection(DB_PATH)
    audit_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM audit_log ORDER BY id DESC").fetchall()
    ]
    conn.close()

    if audit_rows:
        st.dataframe(pd.DataFrame(audit_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No ops decisions recorded yet. Go to Tab 1 and click Approve Dispute / Mark Resolved / Escalate.")

    st.divider()
    st.subheader("Fixed Rules Used by This Pipeline (see `config.py`)")
    st.markdown(
        f"""
- **Reference timestamp**: `{REFERENCE_TIME_ISO}` (keeps demo numbers stable and reproducible)
- **FX conversion rates to USD**: `USD = {FX_RATES_TO_USD['USD']}`, `EUR = {FX_RATES_TO_USD['EUR']}`, `INR = {FX_RATES_TO_USD['INR']}`
- **Billing tolerance**: `${BILLING_TOLERANCE_USD:.2f}` (tiny rounding differences below this are ignored)
- **Stalled shipment threshold**: `{STALLED_HOURS_THRESHOLD}` hours with no update while still in transit
- **SLA breach penalties**:
  - Enterprise: `{int(SLA_PENALTY_RULES['Enterprise']['pct'] * 100)}%` of order value (min `${SLA_PENALTY_RULES['Enterprise']['min_usd']:.2f}`)
  - Standard: `{int(SLA_PENALTY_RULES['Standard']['pct'] * 100)}%` of order value (min `${SLA_PENALTY_RULES['Standard']['min_usd']:.2f}`)
        """
    )
