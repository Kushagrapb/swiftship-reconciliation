"""
config.py — All shared settings and business rules in one place.

If you ever need to change a tolerance, FX rate, or penalty rule
during the interview, this is the only file you need to edit.
"""

from pathlib import Path

# Base paths
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = BASE_DIR / "swiftship.db"

# Fixed "current time" so stalled-shipment and SLA calculations give
# the exact same numbers every time you run the pipeline.
REFERENCE_TIME_ISO = "2026-12-28T12:00:00+00:00"

# Fixed FX conversion rates to USD (kept simple and transparent)
FX_RATES_TO_USD = {
    "USD": 1.0,
    "EUR": 1.08,
    "INR": 0.012,
}

# Currency symbols mapped to ISO currency codes
CURRENCY_SYMBOLS = {
    "$": "USD",
    "€": "EUR",
    "₹": "INR",
}

# Allowed tracking event statuses
VALID_STATUSES = {
    "PickedUp",
    "InTransit",
    "Delayed",
    "OutForDelivery",
    "Delivered",
}

# Allowed ERP order statuses
VALID_ORDER_STATUSES = {
    "Active",
    "Delivered",
    "Cancelled",
}

# Billing rule: ignore tiny rounding differences up to $2.00
BILLING_TOLERANCE_USD = 2.00

# Stalled rule: flag shipments in transit with no update for > 48 hours
STALLED_HOURS_THRESHOLD = 48

# SLA breach penalty rates (percentage of order value, with a minimum $)
SLA_PENALTY_RULES = {
    "Enterprise": {"pct": 0.15, "min_usd": 200.0},
    "Standard": {"pct": 0.05, "min_usd": 75.0},
}

# Stalled shipment estimated risk (cost of proactive rescue / late penalty exposure)
STALLED_RISK_RULES = {
    "Enterprise": {"pct": 0.10, "min_usd": 150.0},
    "Standard": {"pct": 0.05, "min_usd": 60.0},
}

# Manual investigation cost when a tracking webhook has no matching ERP order
ORPHAN_TRACKING_TRIAGE_USD = 25.00

# Column name aliases so renamed ERP columns still load cleanly
# (used by the "Simulate dirty feed" Stretch feature too!)
ERP_COLUMN_ALIASES = {
    "order_id": ["order_id", "orderid", "ord_id", "order_number", "id"],
    "customer_name": ["customer_name", "customer", "client_name", "account"],
    "customer_tier": ["customer_tier", "tier", "account_tier", "sla_tier"],
    "carrier": ["carrier", "carrier_code", "shipping_carrier", "courier"],
    "order_date": ["order_date", "created_date", "ship_date"],
    "promised_date": ["promised_date", "delivery_promise", "sla_due_date", "due_date"],
    "order_value_usd": ["order_value_usd", "order_value", "order_amt", "value_usd"],
    "contracted_rate_usd": ["contracted_rate_usd", "contracted_rate", "freight_rate", "expected_charge"],
    "status": ["status", "order_status", "erp_status"],
}
