# Milestone 2 — Ingestion, Offline Synchronisation and Transformation

Covers examination parts (b) and (d). Code: `src/`. Tests: `tests/test_pipeline.py`.

---

## 1. How the pipeline runs

```
python src/run_pipeline.py
```

`run_pipeline.py` plays the role of Azure Data Factory. It runs four steps in order, times each one,
stops on the first failure and records every run in `lake/run_log.csv`.

| Step | Script | Azure equivalent | Reads | Writes |
|---|---|---|---|---|
| 1 Ingest | `ingest_bronze.py` | Blob landing zone + Data Factory copy | `data/raw/` | `lake/bronze/<source>/ingest_date=YYYY-MM-DD/` + `_manifest.csv` |
| 2 Sync | `sync_simulator.py` | Functions + Storage Queue sync API | mobile-form price rows | `lake/bronze/market_prices_sync/` + `_sync_register.sqlite` + `_sync_stats.csv` |
| 3 Clean | `transform_silver.py` | Data Factory / Python job | bronze | `lake/silver/*.csv`, `lake/quarantine/*` |
| 4 Model | `build_gold.py` | Data Factory / Python job | silver | `lake/gold/*.csv` (star schema) |

## 2. Ingestion workflows (bronze)

| Source | Path into the platform | Bronze format | Frequency (design) |
|---|---|---|---|
| Farmer master CSV | District CSV upload | CSV, byte-for-byte copy | On upload |
| Farmer mobile export | Mobile-form export | CSV, byte-for-byte copy | Daily |
| Farms | District CSV upload | CSV | On upload |
| Crop production | District office upload | CSV | Per season |
| Market prices (CSV channel, 988 rows) | Officer CSV upload | CSV | Weekly |
| Market prices (mobile channel, 1,092 rows) | **Offline sync API** | JSON batches | Whenever a device is online |
| Weather | Scheduled API pull | JSON (API response) | Daily |
| Geospatial | Monthly GIS extract | CSV | Monthly |

Design rules:

- **Bronze is never edited.** Wrong values (e.g. date `2025-13-40`) are kept so that every cleaning
  decision can be audited and re-run.
- **Partitioned by ingest date**, so a day's data can be reprocessed on its own.
- **A manifest** records each file's row count, size and SHA-256 fingerprint, which proves the file
  was not altered after arrival.
- **Batch sources are full snapshots**: silver reads only the newest one.
  **Sync data is incremental**: silver reads every batch and removes duplicates.

## 3. Offline data collection and synchronisation

`sync_simulator.py` reproduces page 3 of the diagrams day by day through 2025:

1. Each mobile-form price is captured on an officer's tablet (`TAB-<district>-<officer>`), stamped
   with a **UUID v4** and a capture time, and placed in the device **outbox**.
2. Each day the tablet has a chance of finding a network. The assumed probabilities reflect
   connectivity: Wakiso 90 %, Masaka 60 %, Mbarara 55 %, Mbale 45 %, Gulu 30 %.
3. When online it uploads the outbox in **batches of at most 50 records**.
4. Two failures are simulated on purpose:
   - **network failure (7 %)**: the batch never arrives; the records stay pending and are retried;
   - **lost acknowledgement (8 %)**: the server stored the batch but the tablet never heard back,
     so it sends the same records again later.
5. The server checks every UUID against a **register** (SQLite table). A known UUID is acknowledged
   but **not stored again**.

### Results (seed 42)

| District | Records captured | Upload attempts | Network failures | Acks lost | Avg. delay (days) | Max delay (days) |
|---|---|---|---|---|---|---|
| D001 Masaka | 221 | 154 | 10 | 9 | 0.91 | 6 |
| D002 Mbarara | 206 | 166 | 20 | 13 | 1.32 | 10 |
| D003 Mbale | 216 | 152 | 9 | 9 | 1.43 | 8 |
| D004 Gulu | 221 | 155 | 10 | 11 | **2.93** | **14** |
| D005 Wakiso | 227 | 162 | 10 | 9 | **0.25** | 2 |
| D999 (invalid) | 1 | 1 | 0 | 0 | 2.00 | 2 |

**1,092 records captured → 1,092 stored; 83 duplicate uploads rejected; 0 lost.**
Delivery was *at least once*, storage was *exactly once*. Gulu, with the weakest connectivity, waits
up to two weeks for some prices, which is why the dashboard shows data freshness by district.
Replaying every upload a second time (a tablet restored from backup) stores **zero** new records
(test `test_replaying_all_uploads_stores_nothing_new`).

## 4. Validation and cleaning (silver)

Every rule has an id, a severity and a message:

| Severity | What happens |
|---|---|
| **reject** | Row removed from silver and written to `lake/quarantine/<table>_rejected.csv` with the rule and reason |
| **fix** | Value corrected automatically; old and new value logged |
| **nullify** | An impossible value is set to NULL; the rest of the row is kept |
| **warn** | Row kept; issue logged for analysts |

All events go to `lake/quarantine/dq_log.csv` (this run) and `dq_log_history.csv` (all runs).

### Rule catalogue

| Rule | Table | Check | Severity |
|---|---|---|---|
| FAR-01 | farmers | Duplicate farmer_id | reject |
| FAR-02 | farmers | district_id not in reference list | reject (master) / nullify (mobile) |
| FAR-03 | farmers | Age missing or outside 18–100 | nullify |
| FAR-04 | farmers | Phone missing or not `07XXXXXXXX` | nullify |
| FAR-05 | farmers | Sex not Male/Female | nullify |
| FAR-06 | farmers | Registration date invalid or in the future | nullify |
| FAR-07 | farmers | Extra spaces / wrong capitals in name | fix |
| FAR-08 | farmers | Mobile export disagrees with master CSV | fix (master value used) |
| FAM-01 | farms | Duplicate farm_id | reject |
| FAM-02 | farms | Owner farmer_id not found | reject |
| FAM-03 | farms | district_id not in reference list | reject |
| FAM-04 | farms | Area missing, ≤ 0 or > 100 ha | reject |
| FAM-05 | farms | Unknown land tenure / farming system | warn |
| FAM-06 | farms | Farm district differs from farmer's district | warn |
| GEO-01 | geospatial | farm_id not found, or duplicated | reject |
| GEO-02 | geospatial | Coordinates missing or outside Uganda | reject |
| GEO-03 | geospatial | Farm more than 75 km from its district centre | warn |
| GEO-04 | geospatial | Elevation outside 600–4,500 m | nullify |
| GEO-05 | geospatial | Unknown soil type / slope class | warn |
| PRD-01 | production | Duplicate record id | reject |
| PRD-02 | production | crop_id not in reference list | reject |
| PRD-03 | production | farm_id not found | reject |
| PRD-04 | production | district_id not in reference list | reject |
| PRD-05 | production | Planted area missing or zero | reject |
| PRD-06 | production | Quantity missing or negative | reject |
| PRD-07 | production | Season not `YYYYA` / `YYYYB` | reject |
| PRD-08 | production | Planted area larger than farm | warn |
| PRD-09 | production | farmer_id / district inconsistent with the farm | fix |
| PRD-10 | production | Supplied yield ≠ quantity ÷ area (> 1 %) | fix (recalculated) |
| PRD-11 | production | harvest_year differs from season year | warn |
| PRD-12 | production | Yield is an extreme outlier for the crop (3 × IQR) | warn |
| MKT-01 | market | price_date not a valid date | reject |
| MKT-02 | market | price_date in the future | reject |
| MKT-03 | market | Price missing, zero or negative | reject |
| MKT-04 | market | district_id not in reference list | reject |
| MKT-05 | market | crop_id not in reference list | reject |
| MKT-06 | market | Not UGX per kg | reject |
| MKT-07 | market | Same record twice, or two prices for the same district + crop + date | reject older |
| MKT-08 | market | Price > 4 robust SD from the crop median | warn |
| WTH-01 | weather | district_id not in reference list | reject |
| WTH-02 | weather | Invalid observation date | reject |
| WTH-03 | weather | Two observations for the same district + date | reject older |
| WTH-04 | weather | Temperature outside −5 to 45 °C | nullify |
| WTH-05 | weather | Rainfall < 0 or > 500 mm | nullify |
| WTH-06 | weather | Humidity outside 0–100 % | nullify |
| WTH-07 | weather | Wind speed outside 0–150 km/h | nullify |

### Results

| Table | Received | Accepted | Rejected | Fixed | Nullified | Warnings |
|---|---|---|---|---|---|---|
| farmers | 500 | 500 | 0 | 0 | 0 | 0 |
| farms | 579 | 579 | 0 | 0 | 0 | 0 |
| farm_geospatial | 579 | 579 | 0 | 0 | 0 | 0 |
| production | 1,145 | 1,143 | 2 | 0 | 0 | 568 |
| market_prices | 2,080 | 2,077 | 3 | 0 | 0 | 0 |
| weather | 180 | 180 | 0 | 0 | 2 | 0 |
| farmers_mobile (reconciled) | 500 | — | 0 | 4 | 3 | 0 |

The 11 seeded anomalies and how each was handled:

| Record | Problem | Rule | Outcome |
|---|---|---|---|
| F0005 | Mobile age 0 | FAR-03 → FAR-08 | Master value 70 used |
| F0013 | Mobile phone missing | FAR-04 → FAR-08 | Master phone used |
| F0021 | Mobile district D999 | FAR-02 → FAR-08 | Master district D001 used |
| F0032 | "  RUTH AKELLO  " | FAR-07 | Cleaned to "Ruth Akello" |
| PR00006 | Planted area 0 | PRD-05 | Quarantined |
| PR00008 | Crop C999 | PRD-02 | Quarantined |
| MP00011 | Price −500 | MKT-03 | Quarantined |
| MP00023 | Date 2025-13-40 | MKT-01 | Quarantined |
| MP00031 | District D999 | MKT-04 | Quarantined |
| W00004 | Temperature 85 °C | WTH-04 | Temperature set to NULL; rainfall kept |
| W00010 | Rainfall −12 mm | WTH-05 | Rainfall set to NULL; temperature kept |

The 568 PRD-11 warnings are the season / harvest-year mismatch found during profiling. They are kept
and flagged rather than rejected, because the season label is consistent and rejecting half the
production data would distort every indicator.

Why some problems are quarantined and others nullified: a market price with an invalid date cannot be
placed on a timeline at all, so the whole row is unusable. A weather row with one impossible
temperature still has a valid rainfall, humidity and wind reading, so only the bad value is removed.

## 5. Integration (gold star schema)

| Table | Rows | Grain / content |
|---|---|---|
| dim_district | 5 | District, region, centre coordinates |
| dim_crop | 8 | Crop, category, unit |
| dim_farmer | 500 | Sex, age, age band, group, district. **No name or phone** |
| dim_farm | 579 | Area, size class, tenure, farming system, coordinates, soil, elevation, slope |
| dim_date | 730 | Every day of 2025–2026 with week, month, quarter, season |
| fact_production | 1,143 | Farm × crop × season: area, quantity, yield |
| fact_market_price | 2,077 | District × crop × date: UGX/kg, channel, sync delay |
| fact_weather | 180 | District × date: temperature, rainfall, humidity, wind |

Before writing, `build_gold.py` checks 12 foreign keys and 8 primary keys and stops if any is broken.
Personal data stays in silver; the gold layer (and therefore Power BI) never receives farmer names
or phone numbers. This is privacy by design (Data Protection and Privacy Act, 2019).

## 6. Testing

`python -m pytest -v` runs 11 automated tests in a temporary lake:

| Test | Proves |
|---|---|
| test_all_eleven_known_anomalies_are_caught | Each seeded problem is detected by the expected rule |
| test_rejected_rows_are_not_in_silver | Quarantined rows never reach analysis |
| test_mobile_conflicts_resolved_from_master | Reconciliation picks the trusted value |
| test_every_row_is_accounted_for | received = accepted + rejected for every table |
| test_silver_values_are_valid | No negative prices, impossible weather or unknown ids remain |
| test_yield_equals_quantity_divided_by_area | The yield indicator is internally consistent |
| test_sync_delivers_every_record_exactly_once | No record lost, none stored twice |
| test_replaying_all_uploads_stores_nothing_new | The sync API is idempotent |
| test_gold_star_schema_integrity | All foreign and primary keys are valid |
| test_no_personal_data_in_gold | Names and phone numbers never reach the dashboard layer |
| test_pipeline_is_repeatable | Re-running gives the same result |

## 7. Assumptions and limitations

- District connectivity probabilities and failure rates in the sync simulator are illustrative
  assumptions, fixed with a random seed (42) so results are reproducible.
- The supplied market file mixes both submission channels; it is split by `submission_channel` to
  simulate the two ingestion paths.
- The master CSV is trusted over the mobile export when they disagree.
- Plausibility limits (age 18–100, temperature −5 to 45 °C, etc.) are documented assumptions that a
  NARO agronomist should confirm.
- pandas is suitable at this volume (≈ 5,000 rows). At national scale the same rules would run in
  Spark / Databricks or as SQL in the warehouse.
