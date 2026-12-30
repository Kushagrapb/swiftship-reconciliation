# SwiftShip Logistics — Operations Handover Pack

**Prepared for:** VP of Operations, SwiftShip Logistics  
**Period Reviewed:** December 2026 (snapshot as of December 28, 2026)  
**Scope:** ERP Orders, Carrier Tracking Updates, and Billing Invoices  

---

## 1. Where the Money Is Going (Diagnosis)

Right now, SwiftShip's three systems do not check each other before money leaves the building. When we connected and matched all 60 orders, 226 tracking updates, and 64 invoices, we found **$19,750.22 at risk** across **39 issues** (close to your earlier estimate of $18,000 a month).

| Problem Category | Count | Dollar Impact | Share of Total |
| :--- | ---: | ---: | ---: |
| **Billing Overcharges** (above rate, duplicate bills, cancelled orders billed) | 13 | **$8,657.86** | 43.8% |
| **Late Deliveries (SLA Breaches)** (19.3% of active orders) | 11 | **$6,816.79** | 34.5% |
| **Stalled Shipments** (no update for 48+ hours) | 8 | **$3,000.17** | 15.2% |
| **Unmatched / Conflicting Records** (unknown orders or wrong status) | 7 | **$1,275.40** | 6.5% |
| **Total** | **39** | **$19,750.22** | **100%** |

**One carrier drives more than half the loss:**
- **ApexFreight:** **$11,496.56** (58.2% of all exposure — including **$7,084.00** in billing disputes across 9 invoices).
- **BlueLine:** **$6,794.37** (34.4%).
- **RapidHaul:** **$1,459.29** (7.4%).
- **MetroExpress:** **$0.00** (clean baseline).

**Your 3 highest-value fixes (93.5% of total exposure — $18,474.82):**
1. **Check every invoice against the agreed rate card and block duplicates** *(start with ApexFreight)* — **$8,657.86/month opportunity**.
2. **Send early warning alerts for late deliveries and shift at-risk Enterprise lanes** — **$6,816.79/month opportunity**.
3. **Review a daily 48-hour stalled shipment list** before delays turn into SLA credits — **$3,000.17/month opportunity**.

*Realistic 30-day savings expectation:* Even recovering 70%–80% of billing disputes and cutting repeat delays in half puts roughly **$10,000–$12,500/month** back into margin within the first month. *(The exact dispute email for $7,084.00 to ApexFreight is already generated in the dashboard.)*

---

## 2. Day 1 vs. Weeks 2 to 4 Plan

### What Works on Day 1 (Today)
- **Live reconciliation dashboard** showing total dollars at risk, SLA breach rate, overcharges, and quarantined bad records.
- **Side-by-side record lookup** so ops staff can click any issue and see the order, tracking timeline, and invoice together on one screen.
- **Safe file loading** that skips repeated records, converts EUR and INR bills to USD, handles mixed dates, and parks unreadable rows in a quarantine list instead of dropping them.
- **Ready-to-send emails** (ApexFreight dispute for **$7,084.00** and Enterprise customer update for **ORD-1029**) checked automatically against the database so every ID and dollar figure matches.
- **Decision tracking** so ops can approve disputes, mark issues resolved, or escalate them with notes.

### What Needs SwiftShip IT / ERP Access (Weeks 2 to 4)
- **Week 2:** Connect live, scheduled ERP order exports (read-only) instead of manual CSV uploads.
- **Week 3:** Connect real carrier webhook feeds and agree on a required order ID check so unknown shipments are rejected earlier.
- **Week 4:** Automate daily morning alerts (Slack or email) for stalled shipments and open quarantine items, and wire the finance team's ERP credit-note workflow to the dispute log.

---

## 3. Daily Operations Runbook

### A. If a Carrier Tracking Feed Goes Down
1. **Confirm the gap:** Filter the dashboard by that carrier and check the **Stalled Shipments** count and latest update timestamp.
2. **Do not auto-issue customer refunds yet** — a silent feed can look like a stuck truck.
3. **Request a manual status sheet** from the carrier account manager for all open Enterprise orders first, then Standard orders.
4. **Re-upload when the feed returns:** Loading duplicate updates is safe — our pipeline skips repeated event IDs automatically and sorts events by real delivery time.
5. **Log the incident** in the dashboard notes so finance knows why a temporary spike appeared.

### B. If Quarantined Records Pile Up (More Than 10 Open Items)
1. Open the **Quarantine & Replay** tab in the dashboard.
2. Sort by **Source System** (ERP, Tracking, or Billing) to spot whether one feed suddenly changed a column name or format.
3. **If one or two rows have typos** (missing carrier code, bad date, negative amount): fix the field directly in the editor and click **Save & Replay into Pipeline**.
4. **If many rows fail with the same reason** (for example, a new currency code or renamed column): pause that feed batch, contact the vendor/IT team to confirm the format change, and send the exact error message shown in the quarantine table.
5. **Never delete quarantined rows** — every fixed record replays safely and re-updates the totals automatically.

---

## 4. 30-Day KPIs to Prove the Money Is Coming Back

| KPI | Today (Baseline) | 30-Day Target | How We Measure It |
| :--- | ---: | ---: | :--- |
| **Total Monthly $ at Risk** | $19,750.22 | Under $6,000 | Dashboard top KPI |
| **Billing Overcharges Approved for Recovery** | $0 disputed | 100% of verified disputes sent (starting with $7,084.00 ApexFreight claim) | Audit log ("Approve Dispute") |
| **SLA Breach Rate (Active Orders)** | 19.3% (11/57) | Under 8% | Dashboard top KPI |
| **Stalled Shipments Over 48h** | 8 open | 2 or fewer open at any time | Daily ops morning check |
| **Open Quarantined Records** | 9 open | 0 items older than 24 hours | Quarantine & Replay tab |

> **Note:** All baseline figures above come from the December 2026 reconciliation database using fixed rules ($2.00 billing tolerance, 48-hour stalled threshold, and fixed FX rates of `EUR = 1.08 USD`, `INR = 0.012 USD`). Adjusting any rule in `config.py` recalculates every table and email automatically.
