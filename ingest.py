"""
ingest.py — Part A: Bring messy data into SQLite safely.

Core guarantees:
  1. Never crashes on bad rows.
  2. Never duplicates records when run twice (idempotent).
  3. Never silently drops unreadable rows -> sends them to `quarantine`
     with the exact reason.
  4. Handles renamed ERP columns, mixed date/timestamp formats, and
     mixed currencies (USD, EUR, INR).
"""

import csv
import json
import re
from datetime import datetime, timezone

from config import (
    CURRENCY_SYMBOLS,
    DATA_DIR,
    DB_PATH,
    ERP_COLUMN_ALIASES,
    FX_RATES_TO_USD,
    REFERENCE_TIME_ISO,
    VALID_ORDER_STATUSES,
    VALID_STATUSES,
)
from db import get_connection, init_db


def normalize_erp_keys(raw_row):
    """Map renamed or messy column names to our standard ERP field names."""
    cleaned = {}
    for key, val in raw_row.items():
        if key is None:
            continue
        low_key = str(key).strip().lower().replace(" ", "_")
        mapped_name = low_key
        for standard_name, aliases in ERP_COLUMN_ALIASES.items():
            if low_key in aliases:
                mapped_name = standard_name
                break
        cleaned[mapped_name] = "" if val is None else str(val).strip()
    return cleaned


def parse_date(value):
    """Parse mixed date formats into standard 'YYYY-MM-DD' text."""
    text = str(value).strip()
    if not text:
        raise ValueError("Missing date")

    formats = [
        "%Y-%m-%d",   # 2026-12-18
        "%d/%m/%Y",   # 18/12/2026
        "%m-%d-%Y",   # 12-18-2026
        "%d %b %Y",   # 18 Dec 2026
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue

    raise ValueError(f"Unrecognized date format: '{text}'")


def parse_timestamp(value):
    """Parse mixed webhook timestamp formats into ISO UTC text."""
    text = str(value).strip()
    if not text:
        raise ValueError("Missing event_time")

    formats = [
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S+00:00",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue

    raise ValueError(f"Unrecognized timestamp format: '{text}'")


def parse_currency_amount(raw_value):
    """
    Parse strings like '$640.00', '€380.00', '₹38,500.00', 'USD 450.00', or '450.00'.
    Returns (currency_code, original_float, amount_usd).
    """
    text = str(raw_value).strip()
    if not text:
        raise ValueError("Missing invoice amount")

    currency = "USD"
    num_part = text

    # Check currency symbols first ($, €, ₹)
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in num_part:
            currency = code
            num_part = num_part.replace(symbol, "").strip()
            break
    else:
        # Check leading 3-letter currency code like "USD 450" or "XYZ 500"
        match = re.match(r"^([A-Za-z]{3})\s+(.*)$", num_part)
        if match:
            currency = match.group(1).upper()
            num_part = match.group(2).strip()

    if currency not in FX_RATES_TO_USD:
        raise ValueError(f"Unsupported currency '{currency}' in '{text}'")

    # Remove thousands commas and parse as float
    num_clean = num_part.replace(",", "")
    try:
        original_amount = float(num_clean)
    except ValueError:
        raise ValueError(f"Amount is not a valid number: '{text}'")

    if original_amount <= 0:
        raise ValueError(f"Invoice amount must be positive, got {original_amount}")

    amount_usd = round(original_amount * FX_RATES_TO_USD[currency], 2)
    return currency, original_amount, amount_usd


def quarantine_record(conn, source_system, raw_record, reason):
    """
    Save an invalid record into `quarantine`.
    Checks if the exact same open record is already quarantined so re-running
    the same file does not create duplicate quarantine entries.
    """
    raw_json = json.dumps(raw_record, ensure_ascii=False, sort_keys=True)
    existing = conn.execute(
        """
        SELECT id FROM quarantine
        WHERE source_system = ? AND raw_record = ? AND status = 'Open'
        """,
        (source_system, raw_json),
    ).fetchone()

    if existing:
        return "duplicate_quarantine"

    conn.execute(
        """
        INSERT INTO quarantine (source_system, raw_record, reason, status, created_at)
        VALUES (?, ?, ?, 'Open', ?)
        """,
        (source_system, raw_json, reason, datetime.now(timezone.utc).isoformat()),
    )
    return "quarantined"


def ingest_single_erp_row(conn, raw_row, quarantine_on_fail=True):
    """Validate and insert one ERP order row. Safe to call twice."""
    row = normalize_erp_keys(raw_row)
    try:
        order_id = row.get("order_id", "")
        if not order_id:
            raise ValueError("Missing order_id")

        customer_name = row.get("customer_name", "")
        if not customer_name:
            raise ValueError("Missing customer_name")

        customer_tier = row.get("customer_tier", "Standard")
        if customer_tier not in ("Enterprise", "Standard"):
            raise ValueError(f"Invalid customer_tier: '{customer_tier}'")

        carrier = row.get("carrier", "")
        if not carrier:
            raise ValueError("Missing carrier code")

        order_date = parse_date(row.get("order_date", ""))
        promised_date = parse_date(row.get("promised_date", ""))

        try:
            order_value_usd = round(float(row.get("order_value_usd", "").replace(",", "").replace("$", "")), 2)
        except ValueError:
            raise ValueError(f"Invalid order_value_usd: '{row.get('order_value_usd', '')}'")

        try:
            contracted_rate_usd = round(float(row.get("contracted_rate_usd", "").replace(",", "").replace("$", "")), 2)
        except ValueError:
            raise ValueError(f"Invalid contracted_rate_usd: '{row.get('contracted_rate_usd', '')}'")

        if order_value_usd <= 0 or contracted_rate_usd <= 0:
            raise ValueError("order_value_usd and contracted_rate_usd must be positive")

        status = row.get("status", "Active")
        if status not in VALID_ORDER_STATUSES:
            raise ValueError(f"Invalid ERP order status: '{status}'")

    except ValueError as err:
        if quarantine_on_fail:
            return quarantine_record(conn, "ERP", raw_row, str(err)), str(err)
        return "error", str(err)

    cur = conn.execute(
        """
        INSERT OR IGNORE INTO erp_orders (
            order_id, customer_name, customer_tier, carrier,
            order_date, promised_date, order_value_usd,
            contracted_rate_usd, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            order_id,
            customer_name,
            customer_tier,
            carrier,
            order_date,
            promised_date,
            order_value_usd,
            contracted_rate_usd,
            status,
        ),
    )
    if cur.rowcount == 0:
        return "duplicate", ""
    return "inserted", ""


def ingest_single_tracking_event(conn, raw_event, quarantine_on_fail=True):
    """Validate and insert one carrier tracking webhook. Safe to call twice."""
    try:
        event_id = str(raw_event.get("event_id", "")).strip()
        if not event_id:
            raise ValueError("Missing event_id")

        order_id = str(raw_event.get("order_id", "")).strip()
        if not order_id:
            raise ValueError("Missing order_id")

        carrier = str(raw_event.get("carrier", "")).strip()
        if not carrier:
            raise ValueError("Missing carrier code")

        status = str(raw_event.get("status", "")).strip()
        if status not in VALID_STATUSES:
            raise ValueError(f"Unknown tracking status: '{status}'")

        event_time = parse_timestamp(raw_event.get("event_time", ""))
        location = str(raw_event.get("location", "")).strip() or "Unknown"

    except ValueError as err:
        if quarantine_on_fail:
            return quarantine_record(conn, "Tracking", raw_event, str(err)), str(err)
        return "error", str(err)

    cur = conn.execute(
        """
        INSERT OR IGNORE INTO tracking_events (
            event_id, order_id, carrier, status, event_time, location
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (event_id, order_id, carrier, status, event_time, location),
    )
    if cur.rowcount == 0:
        return "duplicate", ""
    return "inserted", ""


def ingest_single_invoice(conn, raw_inv, quarantine_on_fail=True):
    """Validate and insert one billing invoice. Converts currency to USD."""
    try:
        invoice_id = str(raw_inv.get("invoice_id", "")).strip()
        if not invoice_id:
            raise ValueError("Missing invoice_id")

        order_id = str(raw_inv.get("order_id", "")).strip()
        if not order_id:
            raise ValueError("Missing order_id")

        carrier = str(raw_inv.get("carrier", "")).strip()
        if not carrier:
            raise ValueError("Missing carrier code")

        invoice_date = parse_date(raw_inv.get("invoice_date", ""))
        raw_amount = raw_inv.get("amount", "")
        currency, _, amount_usd = parse_currency_amount(raw_amount)
        invoice_type = str(raw_inv.get("invoice_type", "CarrierCharge")).strip() or "CarrierCharge"

    except ValueError as err:
        if quarantine_on_fail:
            return quarantine_record(conn, "Billing", raw_inv, str(err)), str(err)
        return "error", str(err)

    cur = conn.execute(
        """
        INSERT OR IGNORE INTO invoices (
            invoice_id, order_id, carrier, invoice_date,
            original_amount, currency, amount_usd, invoice_type
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            invoice_id,
            order_id,
            carrier,
            invoice_date,
            str(raw_amount).strip(),
            currency,
            amount_usd,
            invoice_type,
        ),
    )
    if cur.rowcount == 0:
        return "duplicate", ""
    return "inserted", ""


def replay_quarantined_record(quarantine_id, edited_record, db_path=DB_PATH):
    """
    Stretch Feature: Edit a quarantined record in the UI and replay it
    through the exact same ingestion function.
    """
    init_db(db_path)
    conn = get_connection(db_path)
    q_row = conn.execute(
        "SELECT source_system FROM quarantine WHERE id = ?",
        (quarantine_id,),
    ).fetchone()

    if not q_row:
        conn.close()
        return False, "Quarantine record not found."

    source = q_row["source_system"]
    if source == "ERP":
        result, err = ingest_single_erp_row(conn, edited_record, quarantine_on_fail=False)
    elif source == "Tracking":
        result, err = ingest_single_tracking_event(conn, edited_record, quarantine_on_fail=False)
    elif source == "Billing":
        result, err = ingest_single_invoice(conn, edited_record, quarantine_on_fail=False)
    else:
        conn.close()
        return False, f"Unknown source system: {source}"

    if result in ("inserted", "duplicate"):
        conn.execute(
            "UPDATE quarantine SET status = 'Replayed', raw_record = ? WHERE id = ?",
            (json.dumps(edited_record, ensure_ascii=False, sort_keys=True), quarantine_id),
        )
        conn.commit()
        conn.close()
        return True, f"Replayed successfully ({result})!"

    conn.execute(
        "UPDATE quarantine SET reason = ?, raw_record = ? WHERE id = ?",
        (err, json.dumps(edited_record, ensure_ascii=False, sort_keys=True), quarantine_id),
    )
    conn.commit()
    conn.close()
    return False, f"Still invalid: {err}"


def ingest_all(data_dir=DATA_DIR, db_path=DB_PATH):
    """Load all 3 seed files safely. Safe to run twice (idempotent)."""
    init_db(db_path)
    conn = get_connection(db_path)

    stats = {
        "ERP": {"inserted": 0, "duplicate": 0, "quarantined": 0, "duplicate_quarantine": 0},
        "Tracking": {"inserted": 0, "duplicate": 0, "quarantined": 0, "duplicate_quarantine": 0},
        "Billing": {"inserted": 0, "duplicate": 0, "quarantined": 0, "duplicate_quarantine": 0},
    }

    # 1. ERP CSV
    erp_path = data_dir / "erp_orders.csv"
    with open(erp_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            status, _ = ingest_single_erp_row(conn, row)
            stats["ERP"][status] += 1

    # 2. Tracking Webhooks JSON
    tracking_path = data_dir / "tracking_events.json"
    with open(tracking_path, "r", encoding="utf-8") as f:
        events = json.load(f)
        for event in events:
            status, _ = ingest_single_tracking_event(conn, event)
            stats["Tracking"][status] += 1

    # 3. Billing Invoices JSON
    invoices_path = data_dir / "invoices.json"
    with open(invoices_path, "r", encoding="utf-8") as f:
        invoices = json.load(f)
        for inv in invoices:
            status, _ = ingest_single_invoice(conn, inv)
            stats["Billing"][status] += 1

    conn.commit()
    conn.close()
    return stats


def simulate_dirty_feed(db_path=DB_PATH):
    """
    Stretch Feature: Push a messy live batch into the pipeline, including
    an ERP order that uses RENAMED columns ('delivery_promise', 'order_amt').
    """
    init_db(db_path)
    conn = get_connection(db_path)
    stamp = datetime.now(timezone.utc).strftime("%H%M%S")

    # Renamed-column ERP batch (handled by ERP_COLUMN_ALIASES!)
    dirty_erp = [
        {
            "ord_id": f"ORD-LIVE-{stamp}",
            "client_name": "Kestrel Medical",
            "tier": "Enterprise",
            "carrier_code": "ApexFreight",
            "created_date": "20/12/2026",
            "delivery_promise": "24/12/2026",
            "order_amt": "6500.00",
            "freight_rate": "520.00",
            "order_status": "Delivered",
        },
        {
            # Bad row missing carrier code -> quarantined!
            "ord_id": f"ORD-LIVE-BAD-{stamp}",
            "client_name": "Oakwood Supply",
            "tier": "Standard",
            "carrier_code": "",
            "created_date": "2026-12-21",
            "delivery_promise": "2026-12-27",
            "order_amt": "1800.00",
            "freight_rate": "240.00",
            "order_status": "Active",
        },
    ]

    # Out-of-order + duplicate tracking webhooks
    dirty_tracking = [
        {
            "event_id": f"EVT-LIVE-{stamp}-2",
            "order_id": f"ORD-LIVE-{stamp}",
            "carrier": "ApexFreight",
            "status": "Delivered",
            "event_time": "2026-12-27T16:45:00Z",
            "location": "Mumbai Hub",
        },
        {
            "event_id": f"EVT-LIVE-{stamp}-1",
            "order_id": f"ORD-LIVE-{stamp}",
            "carrier": "ApexFreight",
            "status": "PickedUp",
            "event_time": "20/12/2026 11:00",
            "location": "Pune Transit",
        },
        {
            # Duplicate of EVT-LIVE-...-1 -> safely ignored!
            "event_id": f"EVT-LIVE-{stamp}-1",
            "order_id": f"ORD-LIVE-{stamp}",
            "carrier": "ApexFreight",
            "status": "PickedUp",
            "event_time": "20/12/2026 11:00",
            "location": "Pune Transit",
        },
    ]

    # Foreign-currency overcharge invoice (EUR)
    dirty_invoices = [
        {
            "invoice_id": f"INV-LIVE-{stamp}",
            "order_id": f"ORD-LIVE-{stamp}",
            "carrier": "ApexFreight",
            "invoice_date": "28/12/2026",
            "amount": "€900.00",  # $972.00 vs $520.00 contracted!
            "invoice_type": "CarrierCharge",
        },
    ]

    summary = {"inserted": 0, "duplicates_skipped": 0, "quarantined": 0, "order_id": f"ORD-LIVE-{stamp}"}

    for row in dirty_erp:
        res, _ = ingest_single_erp_row(conn, row)
        if res == "inserted":
            summary["inserted"] += 1
        elif res == "duplicate":
            summary["duplicates_skipped"] += 1
        elif res == "quarantined":
            summary["quarantined"] += 1

    for evt in dirty_tracking:
        res, _ = ingest_single_tracking_event(conn, evt)
        if res == "inserted":
            summary["inserted"] += 1
        elif res == "duplicate":
            summary["duplicates_skipped"] += 1
        elif res == "quarantined":
            summary["quarantined"] += 1

    for inv in dirty_invoices:
        res, _ = ingest_single_invoice(conn, inv)
        if res == "inserted":
            summary["inserted"] += 1
        elif res == "duplicate":
            summary["duplicates_skipped"] += 1
        elif res == "quarantined":
            summary["quarantined"] += 1

    conn.commit()
    conn.close()
    return summary


if __name__ == "__main__":
    result = ingest_all()
    print("Ingestion complete:", json.dumps(result, indent=2))
    print(f"Reference time: {REFERENCE_TIME_ISO}")
