"""
db.py — Simple SQLite database helper with 6 easy-to-read tables.

Think of these tables like hardware registers/memories:
  1. erp_orders       -> Golden reference orders from the ERP export
  2. tracking_events  -> Cleaned carrier webhook events (deduped by event_id)
  3. invoices         -> Cleaned billing invoices (all converted to USD)
  4. quarantine       -> Bad rows saved with raw data + exact error reason
  5. exceptions       -> Problems found by our reconciliation rules
  6. audit_log        -> Ops team actions (Approve Dispute / Resolve / Escalate)
"""

import sqlite3
from config import DB_PATH


def get_connection(db_path=DB_PATH):
    """Open a SQLite connection that returns rows like Python dicts."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path=DB_PATH):
    """Create all 6 tables if they do not exist yet."""
    conn = get_connection(db_path)
    cur = conn.cursor()

    # 1. ERP Orders (primary key = order_id prevents duplicates)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS erp_orders (
            order_id TEXT PRIMARY KEY,
            customer_name TEXT NOT NULL,
            customer_tier TEXT NOT NULL,
            carrier TEXT NOT NULL,
            order_date TEXT NOT NULL,
            promised_date TEXT NOT NULL,
            order_value_usd REAL NOT NULL,
            contracted_rate_usd REAL NOT NULL,
            status TEXT NOT NULL
        )
    """)

    # 2. Tracking Events (primary key = event_id makes webhook replay safe)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS tracking_events (
            event_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            carrier TEXT NOT NULL,
            status TEXT NOT NULL,
            event_time TEXT NOT NULL,
            location TEXT
        )
    """)

    # 3. Invoices (primary key = invoice_id prevents duplicate loads)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            invoice_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            carrier TEXT NOT NULL,
            invoice_date TEXT NOT NULL,
            original_amount TEXT NOT NULL,
            currency TEXT NOT NULL,
            amount_usd REAL NOT NULL,
            invoice_type TEXT NOT NULL
        )
    """)

    # 4. Quarantine (bad records go here instead of crashing or disappearing)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS quarantine (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_system TEXT NOT NULL,
            raw_record TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open',
            created_at TEXT NOT NULL
        )
    """)

    # 5. Exceptions (rebuilt cleanly whenever reconcile_all() runs)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS exceptions (
            exception_id TEXT PRIMARY KEY,
            exception_type TEXT NOT NULL,
            order_id TEXT NOT NULL,
            carrier TEXT NOT NULL,
            customer_tier TEXT NOT NULL,
            dollar_impact REAL NOT NULL,
            summary TEXT NOT NULL,
            details TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open'
        )
    """)

    # 6. Audit Log (tracks every ops decision made in the UI)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exception_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            action TEXT NOT NULL,
            note TEXT,
            acted_at TEXT NOT NULL
        )
    """)

    conn.commit()
    conn.close()
