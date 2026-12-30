"""
reconcile.py — Part B: Match all 3 systems with fixed rules and calculate exact dollars.

Rule: Every single dollar figure here is computed in plain Python from SQLite.
Zero LLM math. Zero guesses.
"""

from datetime import datetime, timezone

from config import (
    BILLING_TOLERANCE_USD,
    DB_PATH,
    ORPHAN_TRACKING_TRIAGE_USD,
    REFERENCE_TIME_ISO,
    SLA_PENALTY_RULES,
    STALLED_HOURS_THRESHOLD,
    STALLED_RISK_RULES,
)
from db import get_connection, init_db


def parse_iso(ts_text):
    """Turn stored ISO timestamp text back into a Python datetime object."""
    return datetime.fromisoformat(ts_text.replace("Z", "+00:00"))


def end_of_day_utc(date_str):
    """Treat a promised date 'YYYY-MM-DD' as due by 23:59:59 UTC that day."""
    return datetime.strptime(date_str, "%Y-%m-%d").replace(
        hour=23, minute=59, second=59, tzinfo=timezone.utc
    )


def calc_penalty(order_value, tier, rules_dict):
    """Apply percentage penalty rule with a minimum dollar floor."""
    rule = rules_dict.get(tier, rules_dict["Standard"])
    return round(max(rule["min_usd"], order_value * rule["pct"]), 2)


def reconcile_all(db_path=DB_PATH):
    """
    Compare erp_orders, tracking_events, and invoices.
    Writes fresh rows into `exceptions` while preserving any previous
    ops status (Approved Dispute / Resolved / Escalated) from `audit_log`.
    """
    init_db(db_path)
    conn = get_connection(db_path)
    ref_time = parse_iso(REFERENCE_TIME_ISO)

    # Remember latest ops status per exception_id from audit_log
    status_map = {}
    audit_rows = conn.execute(
        "SELECT exception_id, action FROM audit_log ORDER BY id ASC"
    ).fetchall()
    action_to_status = {
        "Approve Dispute": "Dispute Approved",
        "Mark Resolved": "Resolved",
        "Escalate": "Escalated",
    }
    for row in audit_rows:
        status_map[row["exception_id"]] = action_to_status.get(row["action"], "Open")

    # Load all clean records into simple Python dictionaries
    erp_rows = conn.execute("SELECT * FROM erp_orders ORDER BY order_id").fetchall()
    erp_by_id = {r["order_id"]: dict(r) for r in erp_rows}

    tracking_rows = conn.execute(
        "SELECT * FROM tracking_events ORDER BY order_id, event_time ASC"
    ).fetchall()
    tracking_by_order = {}
    for t in tracking_rows:
        tracking_by_order.setdefault(t["order_id"], []).append(dict(t))

    invoice_rows = conn.execute(
        "SELECT * FROM invoices ORDER BY order_id, invoice_date ASC, invoice_id ASC"
    ).fetchall()
    invoices_by_order = {}
    for inv in invoice_rows:
        invoices_by_order.setdefault(inv["order_id"], []).append(dict(inv))

    found_exceptions = []

    def add_exception(exc_id, exc_type, order_id, carrier, tier, dollar_impact, summary, details):
        found_exceptions.append({
            "exception_id": exc_id,
            "exception_type": exc_type,
            "order_id": order_id,
            "carrier": carrier,
            "customer_tier": tier,
            "dollar_impact": round(float(dollar_impact), 2),
            "summary": summary,
            "details": details,
            "status": status_map.get(exc_id, "Open"),
        })

    # ------------------------------------------------------------
    # CHECK 1, 2, 3, and Status Conflicts for every known ERP order
    # ------------------------------------------------------------
    for order_id, order in erp_by_id.items():
        tier = order["customer_tier"]
        carrier = order["carrier"]
        order_val = float(order["order_value_usd"])
        contracted = float(order["contracted_rate_usd"])
        promised_dt = end_of_day_utc(order["promised_date"])
        events = tracking_by_order.get(order_id, [])
        invs = invoices_by_order.get(order_id, [])

        # Sort events by REAL timestamp (solves out-of-order webhooks!)
        events_sorted = sorted(events, key=lambda e: parse_iso(e["event_time"]))
        delivered_events = [e for e in events_sorted if e["status"] == "Delivered"]
        picked_events = [e for e in events_sorted if e["status"] == "PickedUp"]

        # --- Rule: Orphan or Conflict (contradictory status / impossible timestamps) ---
        if order["status"] == "Cancelled" and delivered_events:
            deliv_ts = delivered_events[-1]["event_time"]
            billed_total = sum(float(i["amount_usd"]) for i in invs)
            impact = billed_total if billed_total > 0 else 75.00
            add_exception(
                f"EXC-CNF-{order_id}",
                "Orphan or Conflict",
                order_id,
                carrier,
                tier,
                impact,
                f"Cancelled in ERP but delivered at {deliv_ts[:16]} UTC",
                f"Order {order_id} is marked Cancelled in ERP, yet {carrier} sent a Delivered webhook at {deliv_ts}. Manual investigation needed to prevent billing/refund mismatch.",
            )
        elif picked_events and delivered_events:
            first_pickup = parse_iso(picked_events[0]["event_time"])
            last_delivered = parse_iso(delivered_events[-1]["event_time"])
            if last_delivered < first_pickup:
                add_exception(
                    f"EXC-TS-{order_id}",
                    "Orphan or Conflict",
                    order_id,
                    carrier,
                    tier,
                    50.00,
                    "Delivered timestamp is earlier than PickedUp timestamp",
                    f"Order {order_id} shows Delivered at {delivered_events[-1]['event_time']} but PickedUp at {picked_events[0]['event_time']}. Likely carrier clock skew or corrupt webhook timestamp.",
                )

        # --- Rule: SLA Breach (only for non-cancelled orders) ---
        if order["status"] != "Cancelled":
            if delivered_events:
                deliv_dt = parse_iso(delivered_events[-1]["event_time"])
                if deliv_dt > promised_dt:
                    hours_late = round((deliv_dt - promised_dt).total_seconds() / 3600, 1)
                    penalty = calc_penalty(order_val, tier, SLA_PENALTY_RULES)
                    add_exception(
                        f"EXC-SLA-{order_id}",
                        "SLA Breach",
                        order_id,
                        carrier,
                        tier,
                        penalty,
                        f"[{tier}] Delivered {hours_late}h late (promised {order['promised_date']})",
                        f"Order {order_id} ({tier}, value ${order_val:,.2f}) promised by {order['promised_date']} 23:59 UTC, delivered {delivered_events[-1]['event_time']}. Penalty = ${penalty:,.2f}.",
                    )
            elif ref_time > promised_dt:
                hours_overdue = round((ref_time - promised_dt).total_seconds() / 3600, 1)
                penalty = calc_penalty(order_val, tier, SLA_PENALTY_RULES)
                add_exception(
                    f"EXC-SLA-{order_id}",
                    "SLA Breach",
                    order_id,
                    carrier,
                    tier,
                    penalty,
                    f"[{tier}] Past promised date by {hours_overdue}h and still NOT delivered",
                    f"Order {order_id} ({tier}, value ${order_val:,.2f}) promised by {order['promised_date']} 23:59 UTC, still undelivered as of {REFERENCE_TIME_ISO}. Penalty = ${penalty:,.2f}.",
                )

        # --- Rule: Stalled Shipment (> 48 hours with no update while still in transit) ---
        if order["status"] != "Cancelled" and not delivered_events and events_sorted:
            latest_evt = events_sorted[-1]
            latest_dt = parse_iso(latest_evt["event_time"])
            idle_hours = round((ref_time - latest_dt).total_seconds() / 3600, 1)
            if idle_hours > STALLED_HOURS_THRESHOLD:
                risk = calc_penalty(order_val, tier, STALLED_RISK_RULES)
                add_exception(
                    f"EXC-STL-{order_id}",
                    "Stalled Shipment",
                    order_id,
                    carrier,
                    tier,
                    risk,
                    f"[{tier}] No update for {idle_hours}h (last: {latest_evt['status']})",
                    f"Order {order_id} ({carrier}) last reported '{latest_evt['status']}' at {latest_evt['event_time']} ({latest_evt['location']}), which is {idle_hours} hours before {REFERENCE_TIME_ISO}.",
                )

        # --- Rule: Billing Overcharge (cancelled billed, duplicate invoice, or > tolerance) ---
        if order["status"] == "Cancelled" and invs:
            for inv in invs:
                amt = float(inv["amount_usd"])
                add_exception(
                    f"EXC-BIL-{inv['invoice_id']}",
                    "Billing Overcharge",
                    order_id,
                    inv["carrier"],
                    tier,
                    amt,
                    f"Cancelled order billed (${amt:,.2f} on {inv['invoice_id']})",
                    f"Invoice {inv['invoice_id']} ({inv['original_amount']} -> ${amt:,.2f}) charged for cancelled order {order_id}. Contracted charge should be $0.00.",
                )
        elif invs:
            # First invoice compared against contracted rate
            first_inv = invs[0]
            first_amt = float(first_inv["amount_usd"])
            diff = round(first_amt - contracted, 2)
            if diff > BILLING_TOLERANCE_USD:
                add_exception(
                    f"EXC-BIL-{first_inv['invoice_id']}",
                    "Billing Overcharge",
                    order_id,
                    first_inv["carrier"],
                    tier,
                    diff,
                    f"Overcharged ${diff:,.2f} (invoiced ${first_amt:,.2f} vs ${contracted:,.2f})",
                    f"Invoice {first_inv['invoice_id']} ({first_inv['original_amount']} -> ${first_amt:,.2f}) exceeds contracted rate ${contracted:,.2f} by ${diff:,.2f} (tolerance ${BILLING_TOLERANCE_USD:.2f}).",
                )

            # Any extra invoice for the same order is a duplicate bill!
            for dup_inv in invs[1:]:
                dup_amt = float(dup_inv["amount_usd"])
                add_exception(
                    f"EXC-DUP-{dup_inv['invoice_id']}",
                    "Billing Overcharge",
                    order_id,
                    dup_inv["carrier"],
                    tier,
                    dup_amt,
                    f"Duplicate invoice {dup_inv['invoice_id']} (${dup_amt:,.2f})",
                    f"Order {order_id} was already billed on {first_inv['invoice_id']}. Duplicate invoice {dup_inv['invoice_id']} ({dup_inv['original_amount']} -> ${dup_amt:,.2f}) should be credited in full.",
                )

    # ------------------------------------------------------------
    # CHECK 4: Orphan Tracking Events & Orphan Invoices (no ERP order)
    # ------------------------------------------------------------
    for order_id, evts in tracking_by_order.items():
        if order_id not in erp_by_id:
            carrier = evts[0]["carrier"]
            impact = round(len(evts) * ORPHAN_TRACKING_TRIAGE_USD, 2)
            evt_ids = ", ".join(e["event_id"] for e in evts)
            add_exception(
                f"EXC-ORP-TRK-{order_id}",
                "Orphan or Conflict",
                order_id,
                carrier,
                "Unknown",
                impact,
                f"Orphan tracking ({len(evts)} webhook(s), no ERP order)",
                f"Received {len(evts)} tracking webhook(s) ({evt_ids}) for unknown order {order_id}. Estimated manual ops investigation cost = ${impact:,.2f}.",
            )

    for order_id, invs in invoices_by_order.items():
        if order_id not in erp_by_id:
            for inv in invs:
                amt = float(inv["amount_usd"])
                add_exception(
                    f"EXC-ORP-INV-{inv['invoice_id']}",
                    "Orphan or Conflict",
                    order_id,
                    inv["carrier"],
                    "Unknown",
                    amt,
                    f"Orphan invoice {inv['invoice_id']} (${amt:,.2f}, no ERP order)",
                    f"Invoice {inv['invoice_id']} ({inv['original_amount']} -> ${amt:,.2f}) arrived for order {order_id}, which does not exist in ERP.",
                )

    # Replace exceptions table atomically
    conn.execute("DELETE FROM exceptions")
    for exc in found_exceptions:
        conn.execute(
            """
            INSERT INTO exceptions (
                exception_id, exception_type, order_id, carrier,
                customer_tier, dollar_impact, summary, details, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                exc["exception_id"],
                exc["exception_type"],
                exc["order_id"],
                exc["carrier"],
                exc["customer_tier"],
                exc["dollar_impact"],
                exc["summary"],
                exc["details"],
                exc["status"],
            ),
        )

    conn.commit()
    conn.close()
    return found_exceptions


def get_kpis(db_path=DB_PATH):
    """Return top-line KPIs computed directly from SQLite."""
    conn = get_connection(db_path)

    total_orders = conn.execute(
        "SELECT COUNT(*) FROM erp_orders WHERE status != 'Cancelled'"
    ).fetchone()[0]
    total_at_risk = conn.execute(
        "SELECT COALESCE(SUM(dollar_impact), 0) FROM exceptions"
    ).fetchone()[0]
    sla_count = conn.execute(
        "SELECT COUNT(*) FROM exceptions WHERE exception_type = 'SLA Breach'"
    ).fetchone()[0]
    overcharge_total = conn.execute(
        "SELECT COALESCE(SUM(dollar_impact), 0) FROM exceptions WHERE exception_type = 'Billing Overcharge'"
    ).fetchone()[0]
    overcharge_count = conn.execute(
        "SELECT COUNT(*) FROM exceptions WHERE exception_type = 'Billing Overcharge'"
    ).fetchone()[0]
    quarantined_open = conn.execute(
        "SELECT COUNT(*) FROM quarantine WHERE status = 'Open'"
    ).fetchone()[0]
    total_exceptions = conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0]

    conn.close()

    sla_rate = round((sla_count / total_orders * 100), 1) if total_orders > 0 else 0.0
    return {
        "total_orders": total_orders,
        "total_exceptions": total_exceptions,
        "total_at_risk": round(float(total_at_risk), 2),
        "sla_breach_count": sla_count,
        "sla_breach_rate": sla_rate,
        "overcharge_total": round(float(overcharge_total), 2),
        "overcharge_count": overcharge_count,
        "quarantined_open": quarantined_open,
    }


def get_breakdown_by_type(db_path=DB_PATH):
    """Group dollar impact by exception type."""
    conn = get_connection(db_path)
    rows = conn.execute(
        """
        SELECT exception_type, COUNT(*) AS count, ROUND(SUM(dollar_impact), 2) AS total_usd
        FROM exceptions
        GROUP BY exception_type
        ORDER BY total_usd DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_breakdown_by_carrier(db_path=DB_PATH):
    """Group dollar impact by carrier."""
    conn = get_connection(db_path)
    rows = conn.execute(
        """
        SELECT carrier, COUNT(*) AS count, ROUND(SUM(dollar_impact), 2) AS total_usd
        FROM exceptions
        GROUP BY carrier
        ORDER BY total_usd DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_top_3_fixes(db_path=DB_PATH):
    """
    Rank the 3 fixes worth the most money, using real SQLite numbers.
    """
    by_type = get_breakdown_by_type(db_path)
    by_carrier = get_breakdown_by_carrier(db_path)
    type_map = {r["exception_type"]: r for r in by_type}

    fixes = []

    if "SLA Breach" in type_map:
        r = type_map["SLA Breach"]
        fixes.append({
            "fix_name": "Proactive SLA alerts & Enterprise carrier rerouting",
            "category": "SLA Breach",
            "value_usd": float(r["total_usd"]),
            "count": r["count"],
            "why": f"Eliminates/reduces penalties across {r['count']} late or overdue shipments.",
        })

    if "Billing Overcharge" in type_map:
        r = type_map["Billing Overcharge"]
        top_car = by_carrier[0]["carrier"] if by_carrier else "top carrier"
        fixes.append({
            "fix_name": f"Automated invoice rate-card & duplicate check (start with {top_car})",
            "category": "Billing Overcharge",
            "value_usd": float(r["total_usd"]),
            "count": r["count"],
            "why": f"Stops paying above contracted rate, duplicates, and cancelled bills ({r['count']} items).",
        })

    if "Stalled Shipment" in type_map:
        r = type_map["Stalled Shipment"]
        fixes.append({
            "fix_name": "48-hour stalled shipment escalation queue",
            "category": "Stalled Shipment",
            "value_usd": float(r["total_usd"]),
            "count": r["count"],
            "why": f"Rescues {r['count']} stuck shipments before they turn into SLA penalties.",
        })

    if "Orphan or Conflict" in type_map:
        r = type_map["Orphan or Conflict"]
        fixes.append({
            "fix_name": "Enforce order_id handshake between ERP and carrier feeds",
            "category": "Orphan or Conflict",
            "value_usd": float(r["total_usd"]),
            "count": r["count"],
            "why": f"Blocks {r['count']} unmatched records and cancelled-but-delivered conflicts.",
        })

    fixes.sort(key=lambda x: x["value_usd"], reverse=True)
    for idx, fix in enumerate(fixes[:3], start=1):
        fix["rank"] = idx
    return fixes[:3]


if __name__ == "__main__":
    excs = reconcile_all()
    print(f"Found {len(excs)} exceptions.")
    print("KPIs:", get_kpis())
    print("By type:", get_breakdown_by_type())
    print("By carrier:", get_breakdown_by_carrier())
    print("Top 3 fixes:", get_top_3_fixes())
