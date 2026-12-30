# SwiftShip Logistics — Revenue Reconciliation Pipeline & Dashboard

A simple, transparent Python + SQLite + Streamlit solution for the **AntBox Forward Deployed Engineer Intern Take-Home Assignment**.

It connects three messy logistics systems (**ERP order export**, **carrier tracking webhooks**, and **billing invoices**), calculates every dollar at risk in deterministic Python code, generates grounded customer/carrier emails, and gives the VP of Operations a live dashboard to act on.

> **Live Demo:** https://swiftship-kushagra.streamlit.app/ *(opens without login, no API key needed)*

---

## Key Results (from the Seed Dataset)

Loaded safely from messy CSV/JSON files (67 ERP rows → **60** clean orders, 239 webhooks → **226** clean events, 67 invoices → **64** clean invoices, **9** quarantined with exact reasons):

- **Total $ at Risk:** **$19,750.22** across **39** exceptions
- **Billing Overcharges:** **$8,657.86** (13 issues — overcharges, duplicates, cancelled orders billed)
- **SLA Breaches:** **$6,816.79** (11 issues — **19.3%** breach rate across 57 active orders)
- **Stalled Shipments (>48h):** **$3,000.17** (8 issues)
- **Orphan or Conflict Records:** **$1,275.40** (7 issues)
- **Biggest Carrier Exposure:** **ApexFreight** — **$11,496.56** (58.2% of total risk; **$7,084.00** in billing disputes)

---

## What's Included

### Must-Haves
- **Part A — Safe Ingestion (`ingest.py`)**
  - Deterministic messy seed dataset (`generate_seed_data.py`): **60** valid orders, **226** valid tracking events, **64** valid invoices (plus duplicates, out-of-order events, mixed dates/currencies `USD`/`EUR`/`INR`, orphans, and 9 invalid rows).
  - **Idempotent:** running `ingest.py` twice never duplicates clean or quarantined rows (uses SQLite `PRIMARY KEY` + `INSERT OR IGNORE`).
  - **Quarantine, never drop:** invalid rows are saved to `quarantine` with the raw JSON and exact error reason.
- **Part B — Reconciliation & Dollar Impact (`reconcile.py`)**
  - Flags all 4 exception types (`SLA Breach`, `Billing Overcharge`, `Stalled Shipment`, `Orphan or Conflict`).
  - Ignores tiny rounding differences up to `$2.00` (e.g., `ORD-1060` with `+$1.10` is NOT falsely flagged).
  - Calculates total risk, breakdown by exception type, breakdown by carrier, and **top 3 fixes ranked by dollars saved**.
- **Part C — Diagnosis & Emails (`diagnose.py`)**
  - Plain-English root causes for the top 3 exceptions citing exact order IDs, timestamps, and invoiced vs. contracted amounts.
  - Two ready-to-send emails: **ApexFreight Billing Dispute ($7,084.00)** and **NorthStar Mfg SLA Update (`ORD-1029`, $1,726.72 credit)**.
  - **Code grounding check (`verify_email_grounding`)** verifies every `ORD-*` ID and `$X,XXX.XX` figure in each email against SQLite.
- **Part D — Customer Handover Pack (`CUSTOMER_HANDOVER.md`)**
  - 1–2 page plain-English plan written for SwiftShip's VP of Operations: diagnosis, Day 1 vs. Weeks 2–4 roadmap, ops runbook, and 30-day KPIs.
- **Live Dashboard (`app.py`)**
  - KPI strip, filters (carrier, tier, exception type), breakdown charts, and side-by-side record inspector (**ERP | Tracking | Billing**).

### Stretch Items Completed (Zero External API Keys)
1. **Edit & Replay Quarantined Records** right in the dashboard (`Quarantine & Replay` tab) — validates through the same ingestion functions and re-runs reconciliation.
2. **Simulate Dirty Feed button** in the sidebar — pushes a live messy batch including an **ERP row with renamed columns** (`ord_id`, `delivery_promise`, `order_amt`), out-of-order + duplicate webhooks, a EUR overcharge invoice, and a quarantined bad row.
3. **Ops Action Buttons + Audit Log** (`Approve Dispute`, `Mark Resolved`, `Escalate`) — persisted in SQLite `audit_log` and preserved across re-reconciliations.

---

## Project Structure

```text
├── config.py                # All business rules, FX rates, tolerances & column aliases
├── db.py                    # SQLite schema (6 clean tables)
├── generate_seed_data.py    # Creates reproducible messy CSV/JSON seed files in data/
├── ingest.py                # Part A: Safe validation, parsing, deduplication & quarantine
├── reconcile.py             # Part B: 4 deterministic rules & dollar calculations
├── diagnose.py              # Part C: Top 3 root causes, 2 emails & DB grounding check
├── app.py                   # Streamlit dashboard + 3 Stretch features
├── test_pipeline.py         # Automated checks (counts, idempotency, rules, grounding)
├── data/                    # Generated messy seed files (ERP CSV, Tracking & Billing JSON)
├── CUSTOMER_HANDOVER.md     # Part D: VP of Operations handover pack
└── requirements.txt         # streamlit, pandas
```

---

## Run Locally

```bash
pip install -r requirements.txt
python test_pipeline.py      # Generates seed data & runs all checks
streamlit run app.py         # Opens the live dashboard in your browser
```

---

## Assumptions & Fixed Rules (All Editable in `config.py`)

- **Reference clock:** `2026-12-28T12:00:00+00:00` (keeps stalled/SLA numbers reproducible).
- **FX rates to USD:** `USD = 1.0`, `EUR = 1.08`, `INR = 0.012`.
- **Billing tolerance:** `$2.00` (differences `<= $2.00` are ignored).
- **Stalled threshold:** `> 48` hours without a tracking update while still in transit.
- **SLA penalty rates:** Enterprise = `15%` of order value (min `$200`), Standard = `5%` (min `$75`).
