"""
test_pipeline.py — Simple sanity tests you can run with one command:
    python test_pipeline.py

Proves:
  1. Seed data meets assignment minimums (50+ orders, 150+ events, 50+ invoices).
  2. Running ingest_all() TWICE does NOT duplicate records (idempotent).
  3. Bad records are quarantined with reasons (not crashed or dropped).
  4. All 4 exception types are raised with exact Python math.
  5. Small rounding variance (ORD-1060, +$1.10) is NOT falsely flagged.
  6. Both Part C emails pass the database grounding check.
"""

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from db import get_connection, init_db
from diagnose import (
    generate_carrier_dispute_email,
    generate_customer_update_email,
    verify_email_grounding,
)
from generate_seed_data import generate_all
from ingest import ingest_all, replay_quarantined_record, simulate_dirty_feed
from reconcile import get_breakdown_by_type, get_kpis, reconcile_all


def run_tests():
    generate_all()

    with tempfile.TemporaryDirectory() as tmpdir:
        test_db = Path(tmpdir) / "test.db"
        init_db(test_db)

        # 1. First ingestion run
        ingest_all(db_path=test_db)
        conn = get_connection(test_db)
        erp_1 = conn.execute("SELECT COUNT(*) FROM erp_orders").fetchone()[0]
        trk_1 = conn.execute("SELECT COUNT(*) FROM tracking_events").fetchone()[0]
        inv_1 = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        q_1 = conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
        conn.close()

        assert erp_1 >= 50, f"Expected >=50 ERP orders, got {erp_1}"
        assert trk_1 >= 150, f"Expected >=150 tracking events, got {trk_1}"
        assert inv_1 >= 50, f"Expected >=50 invoices, got {inv_1}"
        assert q_1 >= 6, f"Expected quarantined bad rows, got {q_1}"

        # 2. Second ingestion run MUST produce exact same counts (idempotency!)
        ingest_all(db_path=test_db)
        conn = get_connection(test_db)
        erp_2 = conn.execute("SELECT COUNT(*) FROM erp_orders").fetchone()[0]
        trk_2 = conn.execute("SELECT COUNT(*) FROM tracking_events").fetchone()[0]
        inv_2 = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        q_2 = conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
        conn.close()

        assert (erp_1, trk_1, inv_1, q_1) == (erp_2, trk_2, inv_2, q_2), (
            f"Idempotency failed! Before={(erp_1, trk_1, inv_1, q_1)}, After={(erp_2, trk_2, inv_2, q_2)}"
        )

        # 3. Reconciliation checks
        reconcile_all(db_path=test_db)
        types = {r["exception_type"] for r in get_breakdown_by_type(test_db)}
        expected_types = {
            "SLA Breach",
            "Billing Overcharge",
            "Stalled Shipment",
            "Orphan or Conflict",
        }
        assert expected_types.issubset(types), f"Missing exception types: {expected_types - types}"

        # 4. Rounding tolerance check: ORD-1060 (+$1.10 <= $2.00) must NOT be flagged
        conn = get_connection(test_db)
        ord_1060_exc = conn.execute(
            "SELECT * FROM exceptions WHERE order_id = 'ORD-1060'"
        ).fetchall()
        conn.close()
        assert len(ord_1060_exc) == 0, f"ORD-1060 rounding variance should be ignored, got {ord_1060_exc}"

        # 5. Email grounding checks
        c_email = generate_carrier_dispute_email(test_db)
        u_email = generate_customer_update_email(test_db)
        c_check = verify_email_grounding(c_email["body"], test_db)
        u_check = verify_email_grounding(u_email["body"], test_db)
        assert c_check["passed"], f"Carrier email grounding failed: {c_check}"
        assert u_check["passed"], f"Customer email grounding failed: {u_check}"

        # 6. Fake-number check must CATCH mismatches
        fake_check = verify_email_grounding("Order ORD-8888 overcharged $999,999.99", test_db)
        assert not fake_check["passed"], "Grounding check should catch fake ID and dollar amount!"

        kpis = get_kpis(test_db)

        # 7. Stretch: Audit log status survives re-reconciliation
        conn = get_connection(test_db)
        conn.execute(
            "INSERT INTO audit_log (exception_id, order_id, action, note, acted_at) VALUES (?, ?, ?, ?, ?)",
            ("EXC-BIL-INV-0045", "ORD-1045", "Approve Dispute", "Sent to ApexFreight", datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()
        reconcile_all(db_path=test_db)
        conn = get_connection(test_db)
        status_after = conn.execute(
            "SELECT status FROM exceptions WHERE exception_id = 'EXC-BIL-INV-0045'"
        ).fetchone()[0]
        conn.close()
        assert status_after == "Dispute Approved", f"Expected Dispute Approved, got {status_after}"

        # 8. Stretch: Simulate dirty feed (renamed ERP columns + duplicate + bad row)
        dirty_summary = simulate_dirty_feed(test_db)
        assert dirty_summary["inserted"] == 4, f"Expected 4 inserted from dirty feed, got {dirty_summary}"
        assert dirty_summary["duplicates_skipped"] == 1, f"Expected 1 duplicate skipped, got {dirty_summary}"
        assert dirty_summary["quarantined"] == 1, f"Expected 1 quarantined, got {dirty_summary}"

        # 9. Stretch: Edit & replay a quarantined record (missing carrier code)
        conn = get_connection(test_db)
        q_row = conn.execute(
            "SELECT id, raw_record FROM quarantine WHERE source_system = 'ERP' AND raw_record LIKE '%ORD-NO-CARRIER%'"
        ).fetchone()
        conn.close()
        fixed_rec = json.loads(q_row["raw_record"])
        fixed_rec["carrier"] = "BlueLine"
        ok, msg = replay_quarantined_record(q_row["id"], fixed_rec, test_db)
        assert ok, f"Quarantine replay failed: {msg}"

        print("ALL TESTS PASSED! (Must-haves + 3 Stretch features)")
        print(f"Loaded: {erp_1} orders, {trk_1} events, {inv_1} invoices, {q_1} quarantined.")
        print(f"KPIs: {kpis}")


if __name__ == "__main__":
    run_tests()
