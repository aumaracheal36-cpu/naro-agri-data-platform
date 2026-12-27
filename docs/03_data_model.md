# Milestone 3 — Storage Technologies and Data Model

Covers examination part (c). SQL: `sql/`. Loader: `src/load_mysql.py`. Tests: `tests/test_mysql_load.py`.

---

## 1. Recommended storage technologies

Different data needs different storage. The platform uses each technology for what it does best.

| Layer / need | Recommended (Azure) | Local simulation | Why |
|---|---|---|---|
| On the field device | SQLite inside KoboCollect / ODK | Python outbox in `sync_simulator.py` | Works with no network; small; built into the collection app |
| Sync idempotency register | Azure Table Storage | SQLite file `_sync_register.sqlite` | Very fast key lookup ("have I seen this UUID?"), cheap |
| Raw, cleaned and modelled files (bronze / silver / gold) | Azure Data Lake Storage Gen2 (Parquet files in production) | `lake/` folders (CSV / JSON) | Cheapest storage for any format; keeps history; Parquet is compressed and columnar |
| Analytical warehouse | **Azure Database for MySQL – Flexible Server** | MySQL 8.0.46 | Relational integrity, SQL, spatial functions, native Power BI connector, low cost at this volume |
| Backups | Automated backups, geo-redundant, point-in-time restore | `mysqldump` + Git for code | Recover from mistakes or regional failure |

### Alternatives considered for the warehouse

| Option | Verdict |
|---|---|
| Azure Synapse / Databricks SQL / BigQuery | Built for terabytes; minimum cost far above what ~5,000 rows (or a few GB nationally) justify |
| Azure SQL Database | Equally suitable; MySQL chosen because it is free locally and the team already uses it |
| PostgreSQL + PostGIS | Stronger GIS functions; a good upgrade path if satellite raster analysis grows |
| Cosmos DB / MongoDB (document store) | Good for raw form JSON, but weak for the joins and aggregations dashboards need |

## 2. Why a star schema

The warehouse uses a **star schema**: central **fact** tables hold measurements, surrounded by
**dimension** tables that describe them.

- **Simple for Power BI.** Each fact table connects to its dimensions one-to-many, which is the
  model Power BI is designed for. Slicers on district, crop and date filter every visual.
- **Conformed dimensions.** `dim_district`, `dim_crop` and `dim_date` are shared by several fact
  tables, so one slicer can compare production, prices and weather together. For example,
  "maize in Gulu" can be selected once and every chart updates.
- **Fast aggregation.** Facts are narrow (keys + numbers); descriptions live once in dimensions.
- **Clear grain.** Each fact table states exactly what one row means, which prevents double counting.

## 3. Entity-relationship diagram

```mermaid
erDiagram
    dim_district ||--o{ dim_farmer : "home of"
    dim_district ||--o{ dim_farm : "contains"
    dim_farmer   ||--o{ dim_farm : "owns"
    dim_farm     ||--o{ fact_production : "produces"
    dim_farmer   ||--o{ fact_production : "reports"
    dim_crop     ||--o{ fact_production : "crop grown"
    dim_district ||--o{ fact_production : "district"
    dim_date     ||--o{ fact_market_price : "price date"
    dim_district ||--o{ fact_market_price : "market district"
    dim_crop     ||--o{ fact_market_price : "crop priced"
    dim_date     ||--o{ fact_weather : "observation date"
    dim_district ||--o{ fact_weather : "station district"

    dim_district {
        char district_id PK
        varchar district_name
        varchar region
        decimal centroid_latitude
        decimal centroid_longitude
    }
    dim_crop {
        char crop_id PK
        varchar crop_name
        varchar crop_category
        varchar production_unit
    }
    dim_date {
        int date_key PK
        date full_date
        smallint year
        tinyint quarter
        tinyint month
        char month_label
        tinyint iso_week
        date week_start_date
        char season
    }
    dim_farmer {
        char farmer_id PK
        varchar sex
        tinyint age_years
        varchar age_band
        char district_id FK
        varchar farmer_group
        date registration_date
        boolean has_phone_on_file
    }
    dim_farm {
        varchar farm_id PK
        char farmer_id FK
        char district_id FK
        decimal farm_area_ha
        varchar farm_size_class
        varchar land_tenure
        varchar farming_system
        decimal latitude
        decimal longitude
        varchar soil_type
        decimal elevation_m
        varchar slope_class
        point location
    }
    fact_production {
        varchar production_record_id PK
        varchar farm_id FK
        char farmer_id FK
        char district_id FK
        char crop_id FK
        char season
        decimal area_planted_ha
        decimal production_quantity_kg
        decimal yield_kg_per_ha
        boolean is_yield_outlier
    }
    fact_market_price {
        varchar market_price_id PK
        int date_key FK
        char district_id FK
        char crop_id FK
        decimal price_ugx_per_kg
        varchar submission_channel
        decimal sync_delay_days
        boolean is_price_outlier
    }
    fact_weather {
        varchar observation_id PK
        int date_key FK
        char district_id FK
        decimal temperature_c
        decimal rainfall_mm
        decimal relative_humidity_pct
        decimal wind_speed_kmh
    }
```

(GitHub draws this diagram automatically. The MySQL Workbench EER diagram in
`docs/screenshots/m3_eer_diagram.png` is generated from the live database.)

## 4. Tables, grain and keys

| Table | Type | Grain (one row = …) | Primary key | Rows |
|---|---|---|---|---|
| dim_district | Dimension | one district | district_id | 5 |
| dim_crop | Dimension | one crop | crop_id | 8 |
| dim_date | Dimension | one calendar day (2025–2026) | date_key (YYYYMMDD) | 730 |
| dim_farmer | Dimension | one registered farmer | farmer_id | 500 |
| dim_farm | Dimension | one farm plot | farm_id | 579 |
| fact_production | Fact | one farm × crop × season | production_record_id | 1,143 |
| fact_market_price | Fact | one district × crop × price date | market_price_id (+ unique grain) | 2,077 |
| fact_weather | Fact | one district × observation date | observation_id (+ unique grain) | 180 |

Key design choices:

- **Natural keys** from the source systems (e.g. `F0001`, `C001`) are kept. They are stable, short
  and meaningful to officers. `dim_date` uses a "smart" integer key `YYYYMMDD`, which is readable and
  sorts correctly.
- **The season** is stored directly in `fact_production` (a degenerate dimension), because
  production is reported by season, not by day.
- **`dim_farm` references `dim_farmer`** (a small snowflake), so farm-level analysis can still be
  broken down by the farmer's sex or age band.
- **Personal data is excluded.** Farmer names and phone numbers stay in the silver layer;
  `dim_farmer` only records whether a phone is on file.
- **Geospatial.** `dim_farm.location` is a `POINT` that MySQL calculates from longitude and
  latitude, with a spatial index. `ST_Distance_Sphere` answers questions such as "farms within
  5 km of the district centre".

## 5. Data integrity built into the database

The database is a second line of defence after the Python validation.

| Mechanism | Examples |
|---|---|
| Primary keys | Every table; prevents duplicate records |
| Foreign keys (12) | A price cannot reference district D999 or a non-existent date |
| Unique grain constraints | Only one price per district + crop + date; one weather reading per district + date |
| CHECK constraints | Price > 0; planted area > 0; temperature −5 to 45 °C; humidity 0–100 %; coordinates inside Uganda; age 18–100 |
| NOT NULL | Required fields cannot be empty |

`sql/03_constraint_tests.sql` tries 7 deliberately bad inserts and deletes. **All 7 are rejected**
by MySQL (errors 3819 check constraint, 1452 foreign key, 1062 duplicate, 1451 parent row in use),
and nothing is saved.

## 6. Indexes

| Index | Supports |
|---|---|
| `ix_prod_district_crop_season` | Yield by district, crop and season |
| `uq_price_grain (district_id, crop_id, date_key)` | Price trends per district and crop; also enforces the grain |
| `ix_price_crop_date` | Comparing one crop's price across districts over time |
| `sx_farm_location` (spatial) | Distance and area queries on farm locations |
| Foreign-key indexes (created automatically) | Joins between facts and dimensions |

## 7. Access control in the database

| Account | Privileges | Used by |
|---|---|---|
| `root` | Everything | Administrator only (creating users) |
| `naro_etl` | ALL on `naro_dw` only | Python loader (`load_mysql.py`) |
| `naro_bi` | **SELECT only** on `naro_dw` | Power BI; cannot change or delete data |

Tested: `naro_etl` is refused access to other databases, and `naro_bi` is refused a DELETE
(error 1142).

## 8. Loading strategy

`src/load_mysql.py` performs a **full refresh inside a single transaction**:

1. Delete existing rows, children first (facts, then dimensions), so foreign keys are never broken.
2. Insert the gold files, parents first (dimensions, then facts).
3. If any step fails, MySQL rolls back and the previous data remains. Dashboards never see a
   half-loaded warehouse.
4. Count rows in every table and compare them with the gold files. Results are written to
   `etl_load_audit`; the load fails if any count differs.

The data-quality summary, the full DQ log and the sync statistics are also loaded (`etl_` tables)
so the dashboard can include a data-quality page.

At national scale, the design would move to **incremental loads** (`INSERT … ON DUPLICATE KEY
UPDATE` for new partitions only) and **yearly partitions** on the fact tables.

## 9. Verification results

| Check | Result |
|---|---|
| Row counts (MySQL vs gold files) | 8 / 8 tables match |
| Orphan fact rows | 0 for every relationship |
| Seeded bad records in the warehouse | 0 (all 5 rejected rows absent) |
| Bad records documented in `etl_dq_log` | All 11 present, with rule and values |
| Constraint tests | 7 / 7 bad statements rejected |
| Automated tests (`python -m pytest -v`) | 17 passed (11 pipeline + 6 database) |
| Example star query | Average maize price by district: Gulu 1,418, Wakiso 1,384, Mbarara 1,319, Masaka 1,245, Mbale 1,149 UGX/kg |

## 10. Future evolution

- **Slowly changing dimensions.** If a farmer moves district or changes group, `dim_farmer` could
  keep history (SCD Type 2: valid-from / valid-to columns) so past production stays attributed
  correctly.
- **More dimensions** as data grows: `dim_market` (individual markets), `dim_officer`, `dim_season`.
- **Satellite rasters** (NDVI, rainfall grids) would be stored as files in the lake and summarised per
  farm or district into a new `fact_vegetation_index`.
