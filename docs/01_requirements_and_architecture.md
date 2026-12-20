# Milestone 1 — Requirements and Cloud Architecture

Covers examination part (a), and the architecture and data-flow parts of (b).
Diagrams: `docs/diagrams/NARO_diagrams.drawio` (three pages), exported as
`01_cloud_architecture.png`, `02_data_flow_diagram.png`, `03_offline_sync_flow.png`.

---

## 1. Problem summary

NARO works with farmer groups in Masaka, Mbarara, Mbale, Gulu and Wakiso. Its data is scattered
across five sources that use different formats and arrive on different schedules. Some field
locations have unreliable internet. NARO needs a single platform that integrates the data and
delivers timely indicators to agricultural officers and policy makers.

## 2. Users and stakeholders

| User group | Main needs | Data access |
|---|---|---|
| Field officers | Submit market prices and farmer registrations offline; see their submission status | Own district, own submissions |
| District agricultural officers | Upload production records; monitor yields and prices in their district | Own district only |
| NARO data analysts | Run and monitor the pipeline; investigate data quality; ad-hoc analysis | All districts, including quarantine |
| Policy makers | National comparisons of yield, prices and weather risk | All districts, aggregated, read-only |
| System administrator | Accounts, backups, security, cost | Platform configuration (no routine data access) |

## 3. Functional requirements

| ID | Requirement |
|---|---|
| FR-01 | Capture farmer registrations and market prices on mobile devices **without network connectivity**, and synchronise automatically when a connection returns. |
| FR-02 | Accept CSV uploads of farmer, farm and crop-production records from district offices. |
| FR-03 | Pull weather observations from an external JSON API on a schedule (daily). |
| FR-04 | Ingest geospatial farm attributes (coordinates, soil type, elevation, slope). |
| FR-05 | Keep an unmodified copy of every input for audit and re-processing (bronze layer). |
| FR-06 | Validate every record against type, range, reference and business rules; quarantine failures with a reason instead of deleting them. |
| FR-07 | Remove duplicates created by repeated synchronisation. |
| FR-08 | Integrate all sources on common keys (district, crop, farm, farmer, date) into a star schema. |
| FR-09 | Compute indicators: yield by district and crop, production totals, price trends and week-on-week change, and rainfall and temperature trends. |
| FR-10 | Provide dashboards for officers and policy makers, filtered automatically by the user's district. |
| FR-11 | Report data-quality results per load (rows received, accepted, rejected, by rule). |

## 4. Non-functional requirements

| ID | Category | Target |
|---|---|---|
| NFR-01 | Offline tolerance | Devices hold at least 7 days of submissions without data loss. |
| NFR-02 | Low bandwidth | A sync batch of ≤ 50 records stays under ~100 KB compressed and completes on 2G/3G. |
| NFR-03 | Freshness | Market prices available on the dashboard within 24 h of sync; weather daily. |
| NFR-04 | Reliability | Retried uploads never create duplicates (idempotent ingestion). |
| NFR-05 | Security | TLS 1.2+ in transit, encryption at rest, role-based access, secrets outside code. |
| NFR-06 | Privacy | Complies with Uganda's Data Protection and Privacy Act, 2019: farmer phone numbers and names are not shown on dashboards; least-privilege accounts are used. |
| NFR-07 | Scalability | Adding a district or crop requires only a new reference row, not code changes. |
| NFR-08 | Recoverability | Point-in-time restore of the warehouse; raw data can always be re-processed from bronze. |
| NFR-09 | Cost | Serverless and consumption-priced services; no always-on clusters at this data volume. |
| NFR-10 | Auditability | Every silver and gold row can be traced to its source file and pipeline run. |

## 5. Source data profile

| Source | Format and channel | Records | Frequency |
|---|---|---|---|
| Farmer registrations | Mobile form export (CSV) + master CSV | 500 farmers | Continuous |
| Farms | CSV upload | 579 farms | On registration |
| Crop production | District-office CSV | 1,145 farm-season records | Per season (A/B) |
| Market prices | Field-officer mobile form or CSV | 2,080 (weekly, 5 districts × 8 crops, 2025) | Weekly |
| Weather | External API, JSON | 180 (3 per month × 5 districts, 2025) | Daily in production |
| Geospatial | CSV with coordinates and land attributes | 579 farms | Monthly refresh |
| Reference | Districts (5), crops (8) | 13 | Rarely changes |

### Data-quality findings from profiling the raw files

| Source | Record | Issue | Planned handling |
|---|---|---|---|
| Mobile farmer forms | F0005 | Age = 0 (implausible) | Reject field; take value from master CSV (70) |
| Mobile farmer forms | F0013 | Missing phone number | Fill from master CSV |
| Mobile farmer forms | F0021 | Unknown district D999 | Fill from master CSV (D001) |
| Mobile farmer forms | F0032 | Name with spaces/upper case ("  RUTH AKELLO  ") | Trim and apply proper case |
| Production | PR00006 | Planted area = 0 (yield undefined) | Quarantine |
| Production | PR00008 | Unknown crop C999 | Quarantine |
| Market prices | MP00011 | Negative price (−500) | Quarantine |
| Market prices | MP00023 | Invalid date "2025-13-40" | Quarantine |
| Market prices | MP00031 | Unknown district D999 | Quarantine |
| Weather | W00004 | Temperature 85 °C | Set to null and flag; keep rainfall |
| Weather | W00010 | Rainfall −12 mm | Set to null and flag; keep temperature |

Additional observations:

- `season` and `harvest_year` disagree in about half of the production records (e.g. season
  2025A with harvest year 2026). `season` is treated as authoritative and the mismatch is logged
  as a warning.
- The supplied `processed/` files are not a cleaned version of every raw file. The farmer file
  equals the master CSV, and the market-price file replaces invalid values with new numbers
  (e.g. −500 becomes 1,010). This project performs and documents its own cleaning instead of
  relying on them.

## 6. Proposed architecture

See page 1 of the diagrams. The platform has five layers in a single Azure region
(South Africa North, the closest Azure region to Uganda), with users in the districts at the edge.

1. **Ingestion — three paths, matched to how each source behaves**
   - *Sync API* (API Management → Azure Functions → Storage Queue) for mobile submissions that
     arrive whenever a device regains signal. The queue absorbs bursts when many officers
     reconnect at once.
   - *Blob landing zone* for district CSV uploads through a simple web page using short-lived
     SAS tokens.
   - *Data Factory scheduled pulls* for the weather API (daily) and geospatial sources (monthly).
2. **Data lake (ADLS Gen2), medallion pattern**
   - Bronze: raw files and JSON exactly as received, partitioned by ingest date. Never modified.
   - Silver: typed, validated, deduplicated tables.
   - Gold: conformed dimension and fact tables ready for the warehouse.
   - Quarantine + DQ log: rejected rows with rule, reason, source file and run id.
3. **Processing and orchestration**: Python ETL jobs run by Data Factory on a daily schedule,
   with retries and failure alerts.
4. **Serving**: Azure Database for MySQL – Flexible Server holds the star schema (`naro_dw`).
   A Power BI semantic model imports from it on a schedule.
5. **Security and operations**: Entra ID groups per district drive Power BI row-level security;
   Key Vault stores credentials; Azure Monitor collects pipeline logs; automated backups give
   point-in-time restore.

### Design decisions and alternatives considered

| Decision | Chosen | Alternative | Reason |
|---|---|---|---|
| Cloud provider | Azure | AWS, GCP | Native integration with Power BI and Entra ID, which makes per-district access control simpler; free student offer; nearby region. |
| Lake vs. straight to database | Lake (bronze/silver/gold) in front of the database | Load sources directly into MySQL | Raw data is preserved for audit and re-processing; bad data is caught before it reaches reports. |
| Warehouse engine | Azure Database for MySQL (Flexible Server) | Synapse, Databricks SQL, BigQuery | Data volume is megabytes, and would be gigabytes even nationally. A managed relational database is far cheaper. MySQL 8 has window functions, spatial types and a native Power BI connector. |
| Mobile collection | ODK / KoboCollect | Custom app, paper forms | Offline-first, free for this scale, widely used for field data collection in development programmes, with built-in validation and pick-lists. |
| Sync mechanism | Asynchronous queue + idempotent UUIDs | Direct database inserts from devices | Short connections suit weak networks; retries are safe; database credentials never live on phones. |
| Processing engine | Python (pandas) | Apache Spark | Spark adds cost and complexity with no benefit below hundreds of GB. The design can move to Spark/Databricks if volume grows. |
| Dashboard | Power BI | Tableau, Looker Studio | Free Desktop authoring, row-level security, and the organisation's Microsoft identity. |

## 7. Supporting users in different districts

- **Offline-first capture.** Forms are stored on the device and queued until a connection is
  available. Each record has a device-generated UUID, so repeated uploads are harmless.
  See page 3 of the diagrams.
- **Low-bandwidth design.** Small compressed batches, asynchronous acknowledgement, and a
  web-upload fallback for officers without smartphones.
- **Validation at the source.** Pick-lists for district and crop, range checks and date pickers on
  the form stop most errors before they travel.
- **Correction loop.** Quarantined rows generate correction requests to the submitting officer
  (dashed flow on page 2).
- **District-scoped access.** Every table carries `district_id`. Power BI row-level security maps
  each user's Entra ID group to their district, so one report serves all five districts.
- **Expandability.** A new district is a new row in `dim_district` plus a new security group.

## 8. Local simulation (no paid cloud)

| Azure | Local |
|---|---|
| ADLS Gen2 | `lake/bronze`, `lake/silver`, `lake/gold`, `lake/quarantine` |
| Functions + Queue | Python offline-sync simulator |
| Data Factory | Python ETL scripts |
| Azure Database for MySQL | MySQL 8.0.46 on localhost |
| Power BI Service | Power BI Desktop |
| Entra ID RLS | Power BI Desktop "View as role" |
| Key Vault | `config.ini`, excluded from Git |

Database setup (run once in MySQL Workbench):

```sql
CREATE DATABASE naro_dw CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'naro_etl'@'localhost' IDENTIFIED BY '<your password>';
GRANT ALL PRIVILEGES ON naro_dw.* TO 'naro_etl'@'localhost';
FLUSH PRIVILEGES;
```

## 9. Assumptions

1. All data is synthetic. Coordinates are illustrative points near district centres.
2. Market prices are in UGX per kilogram; production in kilograms; area in hectares.
3. Seasons A and B are illustrative labels; `season` takes precedence over `harvest_year`.
4. The weather JSON file represents responses from an API such as Open-Meteo.
5. The master CSV is the trusted source for farmer attributes when the mobile export conflicts.
6. Commercial cloud access is simulated locally, as the examination allows.
7. Dashboard users authenticate through the organisation's Microsoft accounts.
