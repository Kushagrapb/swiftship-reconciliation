"""
generate_seed_data.py — Creates a realistic, messy SwiftShip dataset.

Output files inside data/:
  - erp_orders.csv       (60 valid orders + duplicates + 3 bad rows)
  - tracking_events.json (200+ events, out of order, duplicates, orphans, 3 bad rows)
  - invoices.json        (65+ invoices, mixed currencies, overcharges, dupes, 3 bad rows)

Uses a fixed random seed (42) so the dataset is 100% repeatable.
"""

import csv
import json
import random
from datetime import datetime, timedelta, timezone

from config import DATA_DIR


def format_mixed_date(dt, idx):
    """Return dates in 4 messy formats to mimic real-world ERP exports."""
    choice = idx % 4
    if choice == 0:
        return dt.strftime("%Y-%m-%d")       # 2026-12-18
    if choice == 1:
        return dt.strftime("%d/%m/%Y")       # 18/12/2026
    if choice == 2:
        return dt.strftime("%m-%d-%Y")       # 12-18-2026
    return dt.strftime("%d %b %Y")           # 18 Dec 2026


def format_mixed_timestamp(dt, idx):
    """Return webhook timestamps in 3 messy formats."""
    choice = idx % 3
    if choice == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if choice == 1:
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return dt.strftime("%d/%m/%Y %H:%M")


def format_mixed_currency(amount_usd, idx):
    """Return an invoice amount string in USD, EUR, or INR with symbols/commas."""
    choice = idx % 5
    if choice == 0:
        return f"€{round(amount_usd / 1.08, 2):,.2f}"
    if choice == 1:
        return f"₹{round(amount_usd / 0.012, 2):,.2f}"
    if choice == 2:
        return f"${amount_usd:,.2f}"
    if choice == 3:
        return f"USD {amount_usd:.2f}"
    return f"{amount_usd:.2f}"


def generate_all():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)

    carriers = ["ApexFreight", "BlueLine", "RapidHaul", "MetroExpress"]
    carrier_weights = [0.35, 0.28, 0.22, 0.15]

    enterprise_customers = [
        "NorthStar Mfg",
        "Kestrel Medical",
        "Helios Retail",
        "Vanguard Pharma",
        "Crescent Auto",
    ]
    standard_customers = [
        "Oakwood Supply",
        "Harbor Tools",
        "Riverbend Foods",
        "Pinecrest Office",
        "Summit Hardware",
        "Loomis Apparel",
    ]
    locations = [
        "Mumbai Hub",
        "Delhi Sort Center",
        "Bengaluru Depot",
        "Chennai Gate",
        "Pune Transit",
        "Hyderabad Hub",
    ]

    ref_time = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

    erp_rows = []
    tracking_events = []
    invoices = []
    event_counter = 1
    invoice_counter = 1

    def next_evt_id():
        nonlocal event_counter
        eid = f"EVT-{event_counter:04d}"
        event_counter += 1
        return eid

    def next_inv_id():
        nonlocal invoice_counter
        iid = f"INV-{invoice_counter:04d}"
        invoice_counter += 1
        return iid

    # Build 60 valid ERP orders with deliberately planted scenarios
    # Orders 1..28  : Normal delivered on time (clean baseline)
    # Orders 29..36 : Delivered LATE -> SLA breach (mix of Enterprise & Standard)
    # Orders 37..39 : Past promised date & still NOT delivered -> SLA breach + Stalled
    # Orders 40..44 : In transit, no update for > 48h (not yet past promised) -> Stalled
    # Orders 45..52 : Billing overcharges (above contracted rate by > $2.00)
    # Orders 53..55 : Duplicate invoices (billed twice)
    # Orders 56..57 : Cancelled orders that got billed (Billing overcharge)
    # Order  58     : Cancelled in ERP, but carrier shows Delivered (Orphan/Conflict)
    # Order  59     : Delivered timestamp earlier than PickedUp (Orphan/Conflict)
    # Order  60     : Small rounding difference (+$1.10) -> should NOT raise exception

    for i in range(1, 61):
        order_id = f"ORD-{1000 + i}"
        tier = "Enterprise" if i in (
            1, 2, 3, 4, 29, 30, 31, 32, 37, 38, 40, 41, 45, 46, 47, 53, 56, 58
        ) else "Standard"

        customer = rng.choice(enterprise_customers if tier == "Enterprise" else standard_customers)

        # Concentrate the worst overcharges/delays on ApexFreight so the VP gets a clear culprit
        if i in (29, 30, 37, 45, 46, 47, 48, 49, 53, 54, 56):
            carrier = "ApexFreight"
        elif i in (31, 32, 33, 38, 40, 41, 50, 55, 58):
            carrier = "BlueLine"
        elif i in (34, 35, 42, 43, 51, 57, 59):
            carrier = "RapidHaul"
        else:
            carrier = rng.choices(carriers, weights=carrier_weights, k=1)[0]

        if tier == "Enterprise":
            order_value = round(rng.uniform(4000, 12000), 2)
            contracted_rate = round(rng.uniform(450, 1100), 2)
        else:
            order_value = round(rng.uniform(900, 3500), 2)
            contracted_rate = round(rng.uniform(180, 480), 2)

        order_dt = ref_time - timedelta(days=rng.randint(8, 22))
        promised_dt = order_dt + timedelta(days=rng.randint(4, 7))
        erp_status = "Delivered"
        billed_amount = contracted_rate

        # Pick scenario per order range
        if 29 <= i <= 36:
            # Delivered late (2 to 5 days after promised window)
            promised_dt = ref_time - timedelta(days=rng.randint(4, 8))
            order_dt = promised_dt - timedelta(days=4)
            delivered_dt = promised_dt + timedelta(days=rng.randint(2, 5), hours=6)
            pickup_dt = order_dt + timedelta(hours=10)
            erp_status = "Delivered"
            tracking_plan = [
                ("PickedUp", pickup_dt),
                ("InTransit", pickup_dt + timedelta(days=1, hours=4)),
                ("Delayed", promised_dt + timedelta(hours=3)),
                ("OutForDelivery", delivered_dt - timedelta(hours=5)),
                ("Delivered", delivered_dt),
            ]
        elif 37 <= i <= 39:
            # Past promised date AND stalled > 48 hours while still in transit
            promised_dt = ref_time - timedelta(days=rng.randint(2, 4))
            order_dt = promised_dt - timedelta(days=5)
            pickup_dt = order_dt + timedelta(hours=8)
            last_dt = ref_time - timedelta(hours=rng.randint(60, 100))
            erp_status = "Active"
            tracking_plan = [
                ("PickedUp", pickup_dt),
                ("InTransit", pickup_dt + timedelta(days=1)),
                ("Delayed", last_dt),
            ]
        elif 40 <= i <= 44:
            # Still within promised window, but stalled > 48 hours
            order_dt = ref_time - timedelta(days=4)
            promised_dt = ref_time + timedelta(days=rng.randint(2, 4))
            last_dt = ref_time - timedelta(hours=rng.randint(56, 86))
            erp_status = "Active"
            tracking_plan = [
                ("PickedUp", order_dt + timedelta(hours=6)),
                ("InTransit", last_dt),
            ]
        elif 45 <= i <= 52:
            # Overcharged well beyond $2.00 tolerance (e.g. $220 - $950 extra)
            promised_dt = ref_time - timedelta(days=2)
            order_dt = promised_dt - timedelta(days=5)
            delivered_dt = promised_dt - timedelta(hours=12)
            pickup_dt = order_dt + timedelta(hours=6)
            extra = round(rng.uniform(220, 950), 2)
            # Make ORD-1045 and ORD-1046 big, memorable disputes
            if i == 45:
                extra = 1240.00
                contracted_rate = 680.00
            elif i == 46:
                extra = 890.00
                contracted_rate = 540.00
            billed_amount = round(contracted_rate + extra, 2)
            erp_status = "Delivered"
            tracking_plan = [
                ("PickedUp", pickup_dt),
                ("InTransit", pickup_dt + timedelta(days=1)),
                ("OutForDelivery", delivered_dt - timedelta(hours=4)),
                ("Delivered", delivered_dt),
            ]
        elif 53 <= i <= 55:
            # Duplicate invoice (same order billed twice!)
            promised_dt = ref_time - timedelta(days=3)
            order_dt = promised_dt - timedelta(days=4)
            delivered_dt = promised_dt - timedelta(hours=8)
            pickup_dt = order_dt + timedelta(hours=6)
            erp_status = "Delivered"
            tracking_plan = [
                ("PickedUp", pickup_dt),
                ("InTransit", pickup_dt + timedelta(days=1)),
                ("Delivered", delivered_dt),
            ]
        elif 56 <= i <= 57:
            # Cancelled in ERP, still invoiced (no delivery!)
            promised_dt = ref_time - timedelta(days=4)
            order_dt = promised_dt - timedelta(days=5)
            erp_status = "Cancelled"
            tracking_plan = [
                ("PickedUp", order_dt + timedelta(hours=5)),
            ]
        elif i == 58:
            # Conflict: Cancelled in ERP, but carrier delivered it!
            promised_dt = ref_time - timedelta(days=3)
            order_dt = promised_dt - timedelta(days=5)
            erp_status = "Cancelled"
            tracking_plan = [
                ("PickedUp", order_dt + timedelta(hours=5)),
                ("InTransit", order_dt + timedelta(days=1)),
                ("Delivered", promised_dt - timedelta(hours=10)),
            ]
        elif i == 59:
            # Conflict: Delivered timestamp is earlier than PickedUp timestamp
            promised_dt = ref_time - timedelta(days=3)
            order_dt = promised_dt - timedelta(days=4)
            erp_status = "Delivered"
            tracking_plan = [
                ("PickedUp", order_dt + timedelta(days=2)),
                ("Delivered", order_dt + timedelta(hours=12)),
            ]
        elif i == 60:
            # Small rounding variance (+$1.10) — within $2.00 tolerance, NO alert!
            promised_dt = ref_time - timedelta(days=2)
            order_dt = promised_dt - timedelta(days=4)
            delivered_dt = promised_dt - timedelta(hours=6)
            erp_status = "Delivered"
            billed_amount = round(contracted_rate + 1.10, 2)
            tracking_plan = [
                ("PickedUp", order_dt + timedelta(hours=8)),
                ("InTransit", order_dt + timedelta(days=1)),
                ("Delivered", delivered_dt),
            ]
        else:
            # Normal on-time delivered order
            promised_dt = ref_time - timedelta(days=rng.randint(1, 6))
            order_dt = promised_dt - timedelta(days=rng.randint(4, 6))
            delivered_dt = promised_dt - timedelta(hours=rng.randint(4, 24))
            pickup_dt = order_dt + timedelta(hours=8)
            erp_status = "Delivered"
            tracking_plan = [
                ("PickedUp", pickup_dt),
                ("InTransit", pickup_dt + timedelta(days=1, hours=2)),
                ("OutForDelivery", delivered_dt - timedelta(hours=4)),
                ("Delivered", delivered_dt),
            ]

        # Build ERP row (using mixed date formats)
        erp_rows.append({
            "order_id": order_id,
            "customer_name": customer,
            "customer_tier": tier,
            "carrier": carrier,
            "order_date": format_mixed_date(order_dt, i),
            "promised_date": format_mixed_date(promised_dt, i + 1),
            "order_value_usd": f"{order_value:.2f}",
            "contracted_rate_usd": f"{contracted_rate:.2f}",
            "status": erp_status,
        })

        # Build tracking webhook events for this order
        for step_idx, (st, ts) in enumerate(tracking_plan):
            tracking_events.append({
                "event_id": next_evt_id(),
                "order_id": order_id,
                "carrier": carrier,
                "status": st,
                "event_time": format_mixed_timestamp(ts, event_counter),
                "location": rng.choice(locations),
            })

        # Build invoice (skip invoice for order 58 just to keep it a clean status conflict)
        if i != 58:
            inv_amount_str = format_mixed_currency(billed_amount, i)
            inv_date_str = format_mixed_date(promised_dt + timedelta(days=1), i + 2)
            invoices.append({
                "invoice_id": next_inv_id(),
                "order_id": order_id,
                "carrier": carrier,
                "invoice_date": inv_date_str,
                "amount": inv_amount_str,
                "invoice_type": "CarrierCharge",
            })

            # Duplicate invoices for orders 53..55
            if 53 <= i <= 55:
                invoices.append({
                    "invoice_id": next_inv_id(),
                    "order_id": order_id,
                    "carrier": carrier,
                    "invoice_date": format_mixed_date(promised_dt + timedelta(days=2), i + 3),
                    "amount": format_mixed_currency(contracted_rate, i + 2),
                    "invoice_type": "CarrierCharge",
                })

    # Make ERP messy: add 4 exact duplicate rows
    for dup_idx in (0, 10, 25, 44):
        erp_rows.append(dict(erp_rows[dup_idx]))

    # Make ERP messy: add 3 bad rows that must be QUARANTINED (never dropped silently)
    erp_rows.extend([
        {
            "order_id": "",
            "customer_name": "Mystery Corp",
            "customer_tier": "Standard",
            "carrier": "RapidHaul",
            "order_date": "2026-12-10",
            "promised_date": "2026-12-15",
            "order_value_usd": "1200.00",
            "contracted_rate_usd": "210.00",
            "status": "Active",
        },
        {
            "order_id": "ORD-BAD-DATE",
            "customer_name": "Oakwood Supply",
            "customer_tier": "Standard",
            "carrier": "BlueLine",
            "order_date": "2026-12-12",
            "promised_date": "TBD-next-week",
            "order_value_usd": "1500.00",
            "contracted_rate_usd": "250.00",
            "status": "Active",
        },
        {
            "order_id": "ORD-NO-CARRIER",
            "customer_name": "Harbor Tools",
            "customer_tier": "Enterprise",
            "carrier": "",
            "order_date": "2026-12-14",
            "promised_date": "2026-12-20",
            "order_value_usd": "4200.00",
            "contracted_rate_usd": "510.00",
            "status": "Active",
        },
    ])

    # Make tracking messy: add 10 duplicate webhook events (same event_id)
    for dup_idx in range(0, 50, 5):
        tracking_events.append(dict(tracking_events[dup_idx]))

    # Make tracking messy: add 4 orphan tracking events (no matching ERP order!)
    orphan_tracking = [
        ("ORD-9901", "ApexFreight", "PickedUp", "2026-12-20T09:00:00Z", "Mumbai Hub"),
        ("ORD-9901", "ApexFreight", "InTransit", "2026-12-21T14:00:00Z", "Pune Transit"),
        ("ORD-9902", "BlueLine", "Delayed", "2026-12-22 18:30:00", "Delhi Sort Center"),
        ("ORD-9903", "RapidHaul", "Delivered", "23/12/2026 11:15", "Chennai Gate"),
    ]
    for oid, car, st, ts, loc in orphan_tracking:
        tracking_events.append({
            "event_id": next_evt_id(),
            "order_id": oid,
            "carrier": car,
            "status": st,
            "event_time": ts,
            "location": loc,
        })

    # Make tracking messy: add 3 bad webhook rows for QUARANTINE
    tracking_events.extend([
        {
            "event_id": "",
            "order_id": "ORD-1005",
            "carrier": "ApexFreight",
            "status": "InTransit",
            "event_time": "2026-12-22T10:00:00Z",
            "location": "Mumbai Hub",
        },
        {
            "event_id": next_evt_id(),
            "order_id": "ORD-1006",
            "carrier": "BlueLine",
            "status": "LostInSpace",
            "event_time": "2026-12-22T11:00:00Z",
            "location": "Unknown",
        },
        {
            "event_id": next_evt_id(),
            "order_id": "ORD-1007",
            "carrier": "RapidHaul",
            "status": "Delivered",
            "event_time": "yesterday afternoon",
            "location": "Pune Transit",
        },
    ])

    # Shuffle tracking events so they arrive OUT OF ORDER!
    rng.shuffle(tracking_events)

    # Make billing messy: add 2 orphan invoices (no matching ERP order!)
    invoices.extend([
        {
            "invoice_id": next_inv_id(),
            "order_id": "ORD-9950",
            "carrier": "ApexFreight",
            "invoice_date": "2026-12-22",
            "amount": "$640.00",
            "invoice_type": "CarrierCharge",
        },
        {
            "invoice_id": next_inv_id(),
            "order_id": "ORD-9951",
            "carrier": "BlueLine",
            "invoice_date": "23/12/2026",
            "amount": "€380.00",
            "invoice_type": "CarrierCharge",
        },
    ])

    # Make billing messy: add 3 bad invoice rows for QUARANTINE
    invoices.extend([
        {
            "invoice_id": next_inv_id(),
            "order_id": "ORD-1010",
            "carrier": "ApexFreight",
            "invoice_date": "2026-12-20",
            "amount": "-150.00",
            "invoice_type": "CarrierCharge",
        },
        {
            "invoice_id": next_inv_id(),
            "order_id": "ORD-1011",
            "carrier": "BlueLine",
            "invoice_date": "2026-12-21",
            "amount": "",
            "invoice_type": "CarrierCharge",
        },
        {
            "invoice_id": next_inv_id(),
            "order_id": "ORD-1012",
            "carrier": "MetroExpress",
            "invoice_date": "2026-12-21",
            "amount": "XYZ 500.00",
            "invoice_type": "CarrierCharge",
        },
    ])

    # Write CSV and JSON files
    erp_path = DATA_DIR / "erp_orders.csv"
    fieldnames = [
        "order_id",
        "customer_name",
        "customer_tier",
        "carrier",
        "order_date",
        "promised_date",
        "order_value_usd",
        "contracted_rate_usd",
        "status",
    ]
    with open(erp_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(erp_rows)

    tracking_path = DATA_DIR / "tracking_events.json"
    with open(tracking_path, "w", encoding="utf-8") as f:
        json.dump(tracking_events, f, indent=2, ensure_ascii=False)

    invoices_path = DATA_DIR / "invoices.json"
    with open(invoices_path, "w", encoding="utf-8") as f:
        json.dump(invoices, f, indent=2, ensure_ascii=False)

    print(
        f"Seed data created: {len(erp_rows)} ERP rows, "
        f"{len(tracking_events)} tracking events, {len(invoices)} invoices."
    )


if __name__ == "__main__":
    generate_all()
