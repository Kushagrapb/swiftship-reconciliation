# SwiftShip Logistics — Operations Handover Pack

**Delivered to:** VP of Operations, SwiftShip Logistics  
**Period Reviewed:** December 2026 (snapshot as of 28 December 2026)  
**Scope:** ERP Orders, Carrier Tracking Updates, and Billing Invoices  

---

## 1. Where the Money Is Going (Diagnosis)

At this time, SwiftShip's three systems have no cross-checking before invoices are paid. After connecting and matching all 60 orders, 226 tracking updates, and 64 invoices, we found **$19,750.22 at risk** across **39 issues** (close to your previous estimate of $18,000 per month).

| Problem Category | Count | Dollar Impact | Share of Total |
| :--- | ---: | ---: | ---: |
| **Billing Overcharges** (above rate, duplicate bills, cancelled orders billed) | 13 | **$8,657.86** | 43.8% |
| **Late Deliveries (SLA Breaches)** (19.3% of active orders) | 11 | **$6,816.79** | 34.5% |
| **Stalled Shipments** (no update for 48+ hours) | 8 | **$3,000.17** | 15.2% |
| **Unmatched / Conflicting Records** (unknown orders or wrong status) | 7 | **$1,275.40** | 6.5% |
| **Total** | **39** | **$19,750.22** | **100%** |

One carrier accounts for over 50% of the loss:
- **ApexFreight:** **$11,496.56** (58.2% of all exposure — including **$7,084.00** in billing disputes across 9 invoices).
- **BlueLine:** **$6,794.37** (34.4%).
- **RapidHaul:** **$1,459.29** (7.4%).
- **MetroExpress:** **$0.00** (clean baseline).

**Your 3 highest-value fixes (93.5% of total exposure — $18,474.82):**
1. Review all invoices for correct rates on the rate card and duplicate invoice blocking (starting with ApexFreight) — **$8,657.86/month opportunity**.
2. Early warning alerts for late deliveries and shift at-risk Enterprise lanes — **$6,816.79/month opportunity**.
3. Before delays become SLA credits, review a daily 48-hour stalled shipment list — **$3,000.17/month opportunity**.

The first month alone sees about **$10,000–$12,500/month** back in margin, just from resolving billing disputes and reducing repeat delays by 50% or more. The dispute email for **$7,084.00** to ApexFreight is already created in the dashboard.

---

## 2. Day 1 vs. Weeks 2 to 4 Plan

### What Works on Day 1 (Today)
- Real-time reconciliation reporting of total dollars at risk, SLA breach rate, overcharges, and quarantined bad records.
- Side-by-side record lookup to enable ops staff to click on any issue and view the order, tracking history, and invoice on one screen.
- Safe file loading which does not load duplicate records, converts EUR and INR bills to USD, supports mixed dates, and quarantines unreadable rows rather than dropping them.
- Ready-to-send emails (ApexFreight dispute for **$7,084.00** and Enterprise customer update for **ORD-1029**) were automatically checked against the database to ensure that all IDs and dollar amounts were correct.
- Decision tracking to allow ops to approve disputes, mark issues resolved, or escalate with notes.

### What Needs SwiftShip IT / ERP Access (Weeks 2 to 4)
- **Week 2:** Connect live, scheduled ERP order exports (read-only) instead of manual CSV uploads.
- **Week 3:** Set up real carrier webhook feeds and agree on the need to check the order ID in order to reject unknown shipments earlier.
- **Week 4:** Create automated alerts for stalled shipments and open quarantine items (Slack or email), and connect the finance team's ERP credit-note workflow to the dispute log.

---

## 3. Daily Operations Runbook

### A. If a Carrier Tracking Feed Goes Down
1. Ensure the gap is confirmed: filter the dashboard by that carrier and look at the count of **Stalled Shipments** and the last update time.
2. Avoid automatically refunding customers — a silent feed may appear to be a stuck truck.
3. Ask the carrier account manager for a manual status sheet of all Enterprise orders, then Standard orders.
4. Re-upload when the feed returns: re-uploading duplicate events is safe, as our pipeline will automatically skip any repeated event IDs and sort events by real delivery time.
5. Record the incident in the dashboard notes to inform finance of the reason for the temporary increase.

### B. If Quarantined Records Pile Up (More Than 10 Open Items)
1. In the dashboard, click on the **Quarantine & Replay** tab.
2. Look at **Source System** (ERP, Tracking, or Billing) to see if a column name or format in one feed suddenly changed.
3. If there are typos in one or two rows (e.g. missing carrier code, bad date, negative amount): correct the field in the editor and click **Save & Replay into Pipeline**.
4. If many rows fail for the same reason (such as a new currency code or a renamed column): pause that feed batch, contact the vendor/IT team to verify the format change, and send the exact error message listed in the quarantine table.
5. Do not delete quarantined rows — every fixed record replays safely and updates the totals automatically.

---

## 4. 30-Day KPIs to Prove the Money Is Coming Back

| KPI | Today (Baseline) | 30-Day Target | How We Measure It |
| :--- | ---: | ---: | :--- |
| **Total Monthly $ at Risk** | $19,750.22 | Under $6,000 | Dashboard top KPI |
| **Billing Overcharges Disputed** | $0 disputed | 100% of verified disputes sent (starting with $7,084.00 ApexFreight claim) | Audit log ("Approve Dispute") |
| **SLA Breach Rate (Active Orders)** | 19.3% (11/57) | Under 8% | Dashboard top KPI |
| **Stalled Shipments Over 48h** | 8 open | 2 or fewer open at any time | Daily ops morning check |
| **Open Quarantined Records** | 9 open | 0 older than 24 hours | Quarantine & Replay tab |

> **Note:** The above baseline figures are based on the December 2026 reconciliation database and fixed rules ($2.00 billing tolerance, 48-hour stalled threshold, and fixed FX rates `EUR = 1.08 USD`, `INR = 0.012 USD`). If you change any of the rules in `config.py`, all tables and emails are automatically recalculated.
