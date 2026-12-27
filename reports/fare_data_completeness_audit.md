# RAILCLI Fare Data Completeness Audit

**Audit date:** 27 December 2026  
**Repository baseline:** `2df97dd367ea4a4b0d654ef029fa83b0ca71c351` (`main`)  
**Branch:** `audit/fare-data-completeness-2026-12-27`  
**Scope:** fare tables, train/class coverage, service-specific fare rules, quota restrictions, cancellation/refund rules, source provenance, and reference-page data freshness.

> This is a source-code and dataset audit, not a live PRS/IRCTC fare certification. An absent tariff column proves the current local engine cannot calculate that combination through its selected mapping; it does not prove that the train/class is actually sold or that an official fare table does not exist.

## Executive summary

| Area | Finding | Severity |
|---|---|---|
| Fare-table catalogue | 17 tables; existing tests check slab continuity and monotonic fares | Good foundation |
| Train dataset | 9,329 records across 13 category files; 9,329 unique train numbers in the category lists | Good coverage, freshness still needs reconciliation |
| Train/class coverage | 85 timetable class records have no matching class column after the existing fare-table routing is applied | High |
| Vande Bharat Sleeper | Two records are labelled `VANDE BHARAT SL` but contain `CC/EC` classes and route to the ordinary Vande Bharat Chair Car tariff | Critical |
| Amrit Bharat II | The data model does not distinguish Amrit Bharat I from Amrit Bharat II; class-specific minimums and quota/refund rules therefore cannot be safely applied | Critical |
| Premium Tatkal | Local calculator uses the starting multiplier; it does not know current demand-based dynamic pricing | High |
| Source provenance | Fare and surcharge JSON do not carry per-table circular/source/version/verification metadata | High |
| UI wording | Fare page says “updates live”, but it calls the local static fare engine rather than a live IRCTC quote service | High |

## 1. Dataset inventory

The 13 current train JSON files contain **9,329 train records across 13 category files**, with no duplicate train numbers across those files:

| Category | Records |
|---|---:|
| Passenger/Local | 4,567 |
| Express/Mail | 2,668 |
| Superfast | 1,407 |
| Vande Bharat | 160 |
| Suvidha | 103 |
| Humsafar | 91 |
| Jan Shatabdi | 68 |
| Amrit Bharat | 48 |
| Rajdhani | 52 |
| Garib Rath | 52 |
| Duronto | 49 |
| Namo Bharat RRTS | 4 |
| **Total** | **9,329** |

The category arrays in `data/processed/categorized_trains.json` also total 9,329 unique numbers, but its cached `metadata.total_categorized` still says **9,370** and its cached category_counts are stale (for example Vande Bharat 164 vs the actual 160; Express/Mail 2,699 vs 2,668; Passenger/Local 4,577 vs 4,567). Its cached `deduplicated_cross_file: 45` no longer describes the current train JSON files, which have zero cross-file duplicate numbers. Regenerate all metadata counters from the actual arrays and files in one step.

The repository's `fare_reference.html` still shows **9,090 trains / 11,070 stations**. The train figure is confirmed stale against the 9,329 train JSON records. The station figure is not yet a confirmed gap: the earlier station-enrichment summary has 10,759 unique station records, but that is a different/older dataset snapshot than the compressed station directory embedded in this HTML. Reconcile the embedded station directory against the latest station master before changing the 11,070 figure. In both cases, generate KPIs from the source data rather than hard-coding them.

The separate `data/reference/missing_active_trains.json` inventory describes 1,528 active trains missing from the timetable files, but it is a **25 November 2026 snapshot**. Do not present 1,528 as the current missing count until that list has been diffed against the 27 December dataset. Likewise, the December 22 station-enrichment summary is stale after the December 27 district/state/coordinate backfills.
## 2. Train-class coverage gaps

A scan of all current timetable classes against the fare-table routing in `src/services/fare.py` produced **85 timetable train/class records** for which the selected table has no matching fare column:

| Category | Fare table selected | Timetable class | Records | Example trains |
|---|---|---:|---:|---|
| Jan Shatabdi | Jan_Shatabdi | EC | 68 | 12021, 12022, 12023, 12024 |
| Passenger/Local | Ordinary_NonSuburban | CC | 8 | 31861, 31863, 31864, 33684 |
| Superfast | Mail_Express_AC | EC | 6 | 12813, 12814, 12985, 12986 |
| Express/Mail | Mail_Express_NonAC | VS | 2 | 52453, 52454 |
| Passenger/Local | Ordinary_NonSuburban | 3A | 1 | 57661 |
| **Total** | | | **85** | |

These are **unresolved train/class mappings**, not 85 confirmed purchasable classes. The next step is to verify each class against a trustworthy timetable/PRS source:
- Jan Shatabdi EC and Superfast EC may be valid special-service classes or stale/misclassified source metadata. If valid, route the class to the correct fare table (for example, an applicable Executive tariff) only after verifying the relevant train tariff.
- Passenger/Local CC and 3A require verification; do not silently substitute 2S or another class.
- `VS` is the Railway Board booking code for **Non-AC Vistadome** (coach code DV), not an alias for ordinary non-AC Mail/Express. The current fare selector falls through to `Mail_Express_NonAC`; VS needs a separately verified fare method or an explicit unsupported result. Railway Board Commercial Circular 07/2021 defines the VS code; the Railway Board circular archive lists CC-07 as “Defining of abbreviation as well as code for Vistadome coaches”.

## 3. Vande Bharat Sleeper: tariff and train metadata mismatch

Railway Board **Commercial Circular 06/2026**, dated 15 January 2026, introduces a separate Vande Bharat Sleeper basic-fare table for **1AC, 2AC and 3AC**. The circular specifies:
- minimum chargeable distance: **400 km**;
- GST is levied separately;
- fare rounding follows the existing principle;
- no RAC;
- only Ladies, PwD, Senior Citizen and Duty Pass quotas are permitted; no other reservation quota applies;
- normal child-fare rules apply.

The existing `fare_rates.json` contains no Vande Bharat Sleeper table. The fare engine maps all `Vande Bharat` trains to `Shatabdi_Vande`, with CC/EC Vande Bharat-specific columns.

The current `data/Trains/Vande_Bharat.json` includes:
- `27575` — `VANDE BHARAT SL`, classes `CC/EC`;
- `27576` — `VANDE BHARAT SL`, classes `CC/EC`.

Those class codes conflict with CC06/2026's 1A/2A/3A sleeper fare classes. The records therefore cannot safely use the current Vande Bharat Chair Car mapping. Check the original train data source and correct the service type, train classes, route, and timetable before exposing a sleeper fare calculation.

**Required implementation:** a distinct `Vande Bharat Sleeper` service/fare profile, the complete circular tariff table, 400 km minimum, GST/rounding treatment, normal child rules, and explicit quota/RAC validation. Do not add arbitrary surcharge layers to the circular fare until their applicability is confirmed.

Source: [Railway Board 2026 circular index](https://rb.indianrailways.gov.in/show-directorate/preview/419) · [CC06/2026 PDF](https://rb.indianrailways.gov.in/uploads/directorate/traffic_comm/2026/CC%2006%20of%202026.pdf).

## 4. Amrit Bharat II must be distinguished from Amrit Bharat I

Railway Board **Commercial Circular 07/2026**, dated 15 January 2026, states:
- Amrit Bharat II basic fares are the same as Amrit Bharat fares under CC24/2025;
- other applicable charges such as reservation and superfast surcharge are levied separately;
- minimum chargeable distance is **200 km for Sleeper** and **50 km for Second Class**;
- no RAC;
- Sleeper reservation quotas are restricted to Ladies, PwD and Senior Citizen; unreserved Second Class follows existing rules.

Current `_effective_distance()` applies the 200 km Sleeper floor to the Amrit Bharat table, but has no Amrit Bharat II-specific 50 km Second Class floor. The test suite currently asserts that a 30 km Amrit Bharat 2S journey is charged at 30 km. That assertion may remain correct for the older product; do not globally change all Amrit Bharat 2S fares. Introduce an explicit service-generation/profile field and test both products separately.

The data currently has one `Amrit Bharat` category and 48 train records. The fare/refund engines need to distinguish:
- older Amrit Bharat Express;
- Amrit Bharat II Express;
- special/TOD services using an Amrit Bharat rake.

Source: [CC07/2026 PDF (Railway Board)](https://rb.indianrailways.gov.in/uploads/directorate/traffic_comm/2026/CC%2007%20of%202026.pdf) · [Railway Board circular archive for CC07/2021 (Vistadome class codes)](https://rb.indianrailways.gov.in/public/cms/viewContents?documentMasterId=12241).

## 5. Amrit Bharat II / Vande Bharat Sleeper cancellation rules

G.S.R. 41(E), effective 16 January 2026 and circulated by CC08/2026, specifies for confirmed Vande Bharat Sleeper tickets:
- more than 72 hours: 25% cancellation charge;
- 72 hours to 8 hours: 50%;
- less than 8 hours: no refund;
- for Vande Bharat Sleeper, no refund if the ticket is not cancelled or an online TDR is not filed up to 8 hours before departure.

IRCTC's current refund-rules PDF also states that **reserved Amrit Bharat II tickets** are governed by the Vande Bharat Sleeper rules.

For ordinary reserved tickets, the March 24, 2026 Ministry of Railways Reform Express announcement changed the cancellation windows from 48/12/4 hours to **72/24/8 hours**. The existing `surcharges.json` 72/24/8 profile is consistent with that announcement. However, the IRCTC refund PDF linked below still displays the old 48/12/4-hour baseline in its general section while also including the later Vande Bharat Sleeper / Amrit Bharat II clauses. Treat that IRCTC PDF as a mixed-version reference: use the March 24 Ministry announcement for ordinary reserved-ticket windows and the PDF special clauses for the sleeper/Amrit Bharat II case. Record this source-version conflict in the data provenance rather than relying on a single document.

Two integration problems exist:
1. `CancellationCalculator.is_strict_cancellation_train()` currently treats any train whose category/name contains “Amrit Bharat” as strict. This can incorrectly apply the Amrit Bharat II reserved-ticket cancellation rule to older Amrit Bharat trains and unreserved Second Class tickets.
2. The timetable does not carry an explicit Amrit Bharat I/II generation or reserved-vs-unreserved ticket profile. Service name/category alone is insufficient to decide the refund rule.

The train-aware `refund` CLI does pass the train category and name into `calc_cancellation()`. However, the standalone `cancel` CLI accepts only a base fare, class, and hours, so it cannot select a service-specific rule. More importantly, the `refund` flow passes only broad category/name strings; because the train data has no Amrit Bharat I/II generation or reserved/unreserved ticket profile, the calculator still cannot reliably distinguish the special case. Add a structured train/service profile to the refund path, and keep reserved and unreserved ticket treatment separate.

RAC must not be offered as an ordinary availability/status for the services where the circular prohibits RAC. Waitlisted and partial-confirmation refund treatment should be implemented from the complete applicable rules, not inferred from the confirmed-ticket 25%/50% rule.

Sources: [Railway Ministry / PIB announcement, 24 March 2026](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2244597&lang=1&reg=20) · [Railway Board CC08/2026 listing](https://rb.indianrailways.gov.in/show-directorate/preview/419) · [CC08/2026 circular and G.S.R. 41(E) reproduction](https://www.staffnews.in/wp-content/uploads/2026/01/CC-8-of-2026.pdf) · [IRCTC Refund/Cancellation Rules PDF](https://contents.irctc.co.in/en/RefundCancellationRules.pdf).

## 6. Amrit Bharat rake special trains: time-bounded exception

CC16/2026, issued 21 August 2026, says special/TOD trains running with Amrit Bharat rakes are categorized as Mail/Express specials and charged under CC30/2015 and related instructions. The relaxation is for six months from the instruction date.

That creates a temporary classification exception through approximately **21 February 2027**. A train must not automatically receive the Amrit Bharat fare table just because an Amrit Bharat rake is used. Record the special-service/rake profile and the effective dates in data; do not infer it from a name string.

Sources: [Railway Board 2026 Commercial Circular index](https://rb.indianrailways.gov.in/show-directorate/preview/419) · [CC16/2026 PDF copy](https://www.indianrailwayrules.com/wp-content/uploads/2026/11/Fare-structure-of-special-trains-when-Amrit-Bharat-rake-is-utilized-%E2%80%93-CC-16-of-2026-%E2%80%93-21.08.2026-indianrailwayrules.com_.pdf).

## 7. Tatkal and Premium Tatkal

The current calculator reads a generic `tatkal_rules.json` for regular and Premium Tatkal calculations. It does not contain a train/service quota eligibility matrix. The UI exposes General, Tatkal and Premium Tatkal as common choices, and the static fare engine determines eligibility mostly from class codes.

For Vande Bharat Sleeper and Amrit Bharat II, the relevant circulars specify restricted quotas and no RAC. Add explicit per-product quota eligibility; do not assume generic SL/2S Tatkal rules apply to these services.

Premium Tatkal is documented in the repository as demand-dependent, but the code uses only the fixed `base_multiplier` (2x) and cap. It does **not** read a live demand factor or live IRCTC Premium Tatkal amount. The result is an indicative starting-rule estimate, not the actual current Premium Tatkal quote. Label it accordingly or integrate an authoritative live price source.

## 8. Payment, tariff provenance and product wording

- `data/reference/surcharges.json` has no per-charge `source_circular`, `effective_from`, `effective_to`, `last_verified`, or `source_snapshot` metadata.
- Its `payment_gateway_charges._rate_card_url` points to a Tatkal scheme information page rather than a specific gateway rate-card circular.
- The UI says “Exact IRCTC tariff ... updates live”, but `railtools-web/app.js` calls `STATIC.calculateFare()`, which calculates from local JSON/timetable data. It does not request a live IRCTC fare quote. Change the label to “Published tariff estimate” (or equivalent) and show the local source verification date.
- Keep gateway/convenience fees separate from the rail fare. Payment method fees are likely to change independently of fare tables and need their own source/version history.

## 9. Suggested implementation order

| Priority | Work item | Acceptance criteria |
|---|---|---|
| P0 | Correct train profile for 27575/27576 and add CC06 Vande Sleeper tariff | 1A/2A/3A classes; 400 km floor; no RAC/Tatkal/PT; sample comparisons against the circular table |
| P0 | Split Amrit Bharat I, Amrit Bharat II, and special AB-rake trains | Version/profile field on train data; CC07 200 km SL / 50 km 2S; unreserved 2S treatment stays separate |
| P0 | Correct cancellation profile selection | Strict G.S.R. 41(E) rules only for Vande Sleeper and reserved Amrit Bharat II; older AB I and unreserved AB II 2S retain the proper rules |
| P1 | Quota eligibility matrix by service/class | General/special quotas validated per product; no prohibited RAC or Tatkal/PT |
| P1 | Resolve the 85 train/class mapping rows | Each row verified against source; correct fare table or explicit unsupported state; no silent fallback |
| P1 | Premium Tatkal estimate/live distinction | Dynamic amount sourced live or marked as starting-rule estimate |
| P2 | Add tariff provenance metadata | Every table/charge has circular, effective date, source, verification date |
| P2 | Fix reference KPIs and UI wording | Current dataset counts generated automatically; UI no longer claims live quote where it is static |

## 10. Automated audit script

Run from repository root:

```powershell
python scripts/audit_fare_data_completeness.py
python scripts/audit_fare_data_completeness.py --json
```

The script checks fare-table slab continuity/monotonicity and scans timetable class codes against the fare-table routing currently implemented in `src/services/fare.py`. It deliberately reports unsupported combinations for source review; it does not automatically modify fares or timetable data.
