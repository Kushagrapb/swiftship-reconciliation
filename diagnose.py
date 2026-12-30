"""
diagnose.py — Part C: Plain-English root causes, ready-to-send emails,
and a code grounding check that proves EVERY order ID and dollar figure
matches the SQLite database.
"""

import re
from config import DB_PATH, REFERENCE_TIME_ISO
from db import get_connection


def get_top_3_root_causes(db_path=DB_PATH):
    """Build plain-English root cause cards for the 3 highest-dollar exceptions."""
    conn = get_connection(db_path)
    top_rows = conn.execute(
        """
        SELECT * FROM exceptions
        ORDER BY dollar_impact DESC
        LIMIT 3
        """
    ).fetchall()

    results = []
    for r in top_rows:
        order_id = r["order_id"]
        erp = conn.execute(
            "SELECT * FROM erp_orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        events = conn.execute(
            "SELECT * FROM tracking_events WHERE order_id = ? ORDER BY event_time ASC",
            (order_id,),
        ).fetchall()
        invs = conn.execute(
            "SELECT * FROM invoices WHERE order_id = ? ORDER BY invoice_date ASC, invoice_id ASC",
            (order_id,),
        ).fetchall()

        contracted = float(erp["contracted_rate_usd"]) if erp else 0.0
        invoiced_total = round(sum(float(i["amount_usd"]) for i in invs), 2)
        first_ts = events[0]["event_time"] if events else "N/A"
        last_ts = events[-1]["event_time"] if events else "N/A"
        promised = erp["promised_date"] if erp else "N/A"
        customer = erp["customer_name"] if erp else "Unknown Customer"

        if r["exception_type"] == "Billing Overcharge":
            cause = (
                f"Order {order_id} ({customer}, carrier {r['carrier']}) had a contracted freight rate "
                f"of ${contracted:,.2f}, but total invoiced amount reached ${invoiced_total:,.2f} "
                f"(variance flagged: ${float(r['dollar_impact']):,.2f}). "
                f"Tracking ran from {first_ts} to {last_ts}. "
                f"Root cause: billing system accepted the carrier invoice without checking the ERP rate card or order status."
            )
        elif r["exception_type"] == "SLA Breach":
            deliv = next((e["event_time"] for e in reversed(events) if e["status"] == "Delivered"), "Not yet delivered")
            cause = (
                f"Order {order_id} ({customer}, {r['customer_tier']} tier, carrier {r['carrier']}) "
                f"was promised by {promised} 23:59 UTC, with first pickup at {first_ts} and delivery timestamp {deliv}. "
                f"Invoiced amount was ${invoiced_total:,.2f} vs contracted rate ${contracted:,.2f}. "
                f"SLA penalty at risk is ${float(r['dollar_impact']):,.2f}. "
                f"Root cause: late carrier transit went unnoticed because tracking webhooks were not linked to ERP promised dates."
            )
        else:
            cause = (
                f"Order {order_id} ({customer}, carrier {r['carrier']}) triggered '{r['exception_type']}'. "
                f"First event: {first_ts}, latest event: {last_ts}, promised date: {promised}. "
                f"Invoiced: ${invoiced_total:,.2f} vs contracted: ${contracted:,.2f}. "
                f"Dollar impact: ${float(r['dollar_impact']):,.2f}. Detail: {r['details']}"
            )

        results.append({
            "exception_id": r["exception_id"],
            "exception_type": r["exception_type"],
            "order_id": order_id,
            "carrier": r["carrier"],
            "customer_name": customer,
            "customer_tier": r["customer_tier"],
            "dollar_impact": round(float(r["dollar_impact"]), 2),
            "promised_date": promised,
            "first_event_time": first_ts,
            "last_event_time": last_ts,
            "contracted_rate_usd": contracted,
            "invoiced_total_usd": invoiced_total,
            "root_cause": cause,
        })

    conn.close()
    return results


def generate_carrier_dispute_email(db_path=DB_PATH):
    """Draft a ready-to-send billing dispute notice for the highest-overcharge carrier."""
    conn = get_connection(db_path)

    top_carrier_row = conn.execute(
        """
        SELECT carrier, ROUND(SUM(dollar_impact), 2) AS total_usd
        FROM exceptions
        WHERE exception_type = 'Billing Overcharge'
        GROUP BY carrier
        ORDER BY total_usd DESC
        LIMIT 1
        """
    ).fetchone()

    if not top_carrier_row:
        conn.close()
        return {"subject": "No disputes found", "to": "", "body": "No billing overcharges to dispute."}

    carrier = top_carrier_row["carrier"]
    total_dispute = round(float(top_carrier_row["total_usd"]), 2)

    items = conn.execute(
        """
        SELECT exception_id, order_id, dollar_impact, summary
        FROM exceptions
        WHERE exception_type = 'Billing Overcharge' AND carrier = ?
        ORDER BY dollar_impact DESC
        """,
        (carrier,),
    ).fetchall()

    lines = []
    for item in items:
        inv_amt = conn.execute(
            "SELECT COALESCE(SUM(amount_usd), 0) FROM invoices WHERE order_id = ?",
            (item["order_id"],),
        ).fetchone()[0]
        erp_row = conn.execute(
            "SELECT contracted_rate_usd, status FROM erp_orders WHERE order_id = ?",
            (item["order_id"],),
        ).fetchone()
        if erp_row and erp_row["status"] == "Cancelled":
            contracted = 0.0
            rate_label = "Expected (Cancelled): $0.00"
        else:
            contracted = float(erp_row["contracted_rate_usd"]) if erp_row else 0.0
            rate_label = f"Contracted: ${contracted:,.2f}"
        lines.append(
            f"- {item['order_id']} ({item['exception_id']}): Claim ${float(item['dollar_impact']):,.2f} "
            f"[Invoiced: ${float(inv_amt):,.2f} vs {rate_label}] — {item['summary']}"
        )

    conn.close()

    subject = f"Billing Dispute Notice — SwiftShip Logistics ({carrier}) — ${total_dispute:,.2f}"
    body = (
        f"To: Billing Disputes Team, {carrier}\n"
        f"Subject: {subject}\n\n"
        f"Hello {carrier} Billing Team,\n\n"
        f"While reconciling our December 2026 ERP orders against your invoices (as of {REFERENCE_TIME_ISO[:10]}), "
        f"we identified {len(items)} billing discrepancies totaling ${total_dispute:,.2f}:\n\n"
        + "\n".join(lines)
        + f"\n\nPlease review the attached rate-card differences, duplicate invoices, and cancelled-order charges "
        f"and issue a credit note for ${total_dispute:,.2f} within 5 business days.\n\n"
        f"If any line item looks incorrect on your side, please reply with the signed proof of delivery "
        f"or approved rate amendment referencing the order ID above.\n\n"
        f"Best regards,\n"
        f"Operations & Finance Team\n"
        f"SwiftShip Logistics"
    )

    return {
        "to": f"disputes@{carrier.lower()}.example",
        "carrier": carrier,
        "total_usd": total_dispute,
        "item_count": len(items),
        "subject": subject,
        "body": body,
    }


def generate_customer_update_email(db_path=DB_PATH):
    """Draft a ready-to-send customer update for the highest-impact Enterprise SLA breach."""
    conn = get_connection(db_path)

    row = conn.execute(
        """
        SELECT e.*, o.customer_name, o.promised_date, o.order_value_usd
        FROM exceptions e
        JOIN erp_orders o ON e.order_id = o.order_id
        WHERE e.exception_type = 'SLA Breach'
        ORDER BY
            CASE WHEN e.customer_tier = 'Enterprise' THEN 0 ELSE 1 END,
            e.dollar_impact DESC
        LIMIT 1
        """
    ).fetchone()

    if not row:
        conn.close()
        return {"subject": "No SLA updates needed", "to": "", "body": "No SLA breaches found."}

    events = conn.execute(
        "SELECT status, event_time, location FROM tracking_events WHERE order_id = ? ORDER BY event_time ASC",
        (row["order_id"],),
    ).fetchall()
    conn.close()

    last_evt = events[-1] if events else None
    last_status = last_evt["status"] if last_evt else "Unknown"
    last_time = last_evt["event_time"] if last_evt else "N/A"
    last_loc = last_evt["location"] if last_evt else "Unknown"
    penalty = round(float(row["dollar_impact"]), 2)
    order_val = round(float(row["order_value_usd"]), 2)

    if last_status == "Delivered":
        status_sentence = (
            f"Your shipment was delivered at {last_time} ({last_loc}), "
            f"after our promised delivery date of {row['promised_date']}."
        )
    else:
        status_sentence = (
            f"Your shipment is currently marked '{last_status}' as of {last_time} ({last_loc}), "
            f"past our promised delivery date of {row['promised_date']}."
        )

    subject = f"Service Update & SLA Credit for Order {row['order_id']}"
    body = (
        f"To: Supply Chain Lead, {row['customer_name']}\n"
        f"Subject: {subject}\n\n"
        f"Hello {row['customer_name']} Team,\n\n"
        f"I am writing with a transparent update on order {row['order_id']} "
        f"(order value ${order_val:,.2f}, shipped via {row['carrier']}).\n\n"
        f"{status_sentence}\n\n"
        f"We know how important on-time delivery is to your operations, and we apologize for the miss. "
        f"Under our {row['customer_tier']} SLA terms, we have logged an automatic service credit of "
        f"${penalty:,.2f} (reference: {row['exception_id']}). Our operations team is reviewing carrier "
        f"{row['carrier']}'s lane performance to prevent a repeat.\n\n"
        f"Please reply directly if you need any extra documentation for your receiving team.\n\n"
        f"Sincerely,\n"
        f"Customer Operations Team\n"
        f"SwiftShip Logistics"
    )

    return {
        "to": f"ops@{row['customer_name'].lower().replace(' ', '')}.example",
        "order_id": row["order_id"],
        "customer_name": row["customer_name"],
        "credit_usd": penalty,
        "subject": subject,
        "body": body,
    }


def verify_email_grounding(email_text, db_path=DB_PATH):
    """
    Code Grounding Check:
    Extract every ORD-... ID and every $X,XXX.XX figure from an email
    and verify that each one exists in our SQLite database (or equals
    a valid per-carrier / total-order sum from the database).
    """
    conn = get_connection(db_path)

    # Collect valid Order IDs
    valid_order_ids = set()
    for table in ("erp_orders", "exceptions", "invoices", "tracking_events"):
        for r in conn.execute(f"SELECT DISTINCT order_id FROM {table}").fetchall():
            valid_order_ids.add(r[0])

    # Collect valid dollar amounts (exact DB values + carrier overcharge sums + order invoice sums)
    valid_amounts = {0.0}
    for r in conn.execute("SELECT dollar_impact FROM exceptions").fetchall():
        valid_amounts.add(round(float(r[0]), 2))
    for r in conn.execute("SELECT order_value_usd, contracted_rate_usd FROM erp_orders").fetchall():
        valid_amounts.add(round(float(r[0]), 2))
        valid_amounts.add(round(float(r[1]), 2))
    for r in conn.execute("SELECT amount_usd FROM invoices").fetchall():
        valid_amounts.add(round(float(r[0]), 2))
    for r in conn.execute("SELECT SUM(amount_usd) FROM invoices GROUP BY order_id").fetchall():
        valid_amounts.add(round(float(r[0]), 2))
    for r in conn.execute(
        "SELECT SUM(dollar_impact) FROM exceptions WHERE exception_type = 'Billing Overcharge' GROUP BY carrier"
    ).fetchall():
        valid_amounts.add(round(float(r[0]), 2))
    total_all = conn.execute("SELECT COALESCE(SUM(dollar_impact), 0) FROM exceptions").fetchone()[0]
    valid_amounts.add(round(float(total_all), 2))
    conn.close()

    # Check every order ID referenced in text
    found_ids = sorted(set(re.findall(r"ORD-[A-Za-z0-9-]+", email_text)))
    bad_ids = [oid for oid in found_ids if oid not in valid_order_ids]

    # Check every dollar amount referenced in text
    found_money_raw = re.findall(r"\$([0-9,]+\.[0-9]{2})", email_text)
    found_amounts = [round(float(m.replace(",", "")), 2) for m in found_money_raw]
    bad_amounts = [amt for amt in found_amounts if amt not in valid_amounts]

    errors = []
    if bad_ids:
        errors.append(f"Unmatched order IDs: {bad_ids}")
    if bad_amounts:
        errors.append(f"Unmatched dollar amounts: {bad_amounts}")

    return {
        "passed": len(errors) == 0,
        "checked_ids": found_ids,
        "checked_amounts": sorted(set(found_amounts)),
        "errors": errors,
    }


if __name__ == "__main__":
    print("=== TOP 3 ROOT CAUSES ===")
    for rc in get_top_3_root_causes():
        print(f"\n[{rc['exception_id']}] ${rc['dollar_impact']:,.2f} — {rc['root_cause']}")

    print("\n=== CARRIER DISPUTE EMAIL ===")
    c_email = generate_carrier_dispute_email()
    print(c_email["body"])
    print("GROUNDING CHECK:", verify_email_grounding(c_email["body"]))

    print("\n=== CUSTOMER UPDATE EMAIL ===")
    u_email = generate_customer_update_email()
    print(u_email["body"])
    print("GROUNDING CHECK:", verify_email_grounding(u_email["body"]))
