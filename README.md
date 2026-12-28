# NARO Agricultural Data Platform

MSc Data Science — Data Engineering and Cloud Computing (Advent 2026), Question One.

A cloud-style data platform that brings together farmer registrations, farms, crop production,
market prices, weather observations and geospatial attributes for five districts
(Masaka, Mbarara, Mbale, Gulu, Wakiso), and serves indicators to agricultural officers and
policy makers through Power BI.

The target design is Microsoft Azure. Because no paid cloud subscription is used, every
Azure component is simulated locally with free tools, as the examination allows.

| Azure component (design) | Local simulation (this repository) |
|---|---|
| ADLS Gen2 data lake (bronze / silver / gold) | `lake/` folders |
| Functions + Storage Queue (offline sync API) | Python sync simulator (`src/`, Milestone 2) |
| Data Factory pipelines | Python ETL scripts (`src/`, Milestone 2) |
| Azure Database for MySQL – Flexible Server | MySQL 8.0 on localhost (`sql/`) |
| Power BI Service + Entra ID row-level security | Power BI Desktop, "View as role" (`powerbi/`) |
| Key Vault | `config.ini` (never committed) |

## Folder structure

```
naro-agri-data-platform/
├── data/                 source dataset exactly as supplied (read-only input)
│   ├── raw/              the five source systems
│   ├── reference/        districts, crops, data dictionary
│   └── processed/        supplied "clean" copy, used only for comparison
├── lake/
│   ├── bronze/           raw copies, partitioned by ingest date (generated)
│   ├── silver/           validated, cleaned tables (generated)
│   ├── gold/             star-schema tables ready for MySQL (generated)
│   └── quarantine/       rejected rows + data-quality log (generated)
├── src/                  Python ingestion, sync simulation and ETL
├── sql/                  MySQL DDL, load scripts and indicator queries
├── tests/                automated data-quality and pipeline tests
├── powerbi/              Power BI Desktop file (.pbix) and DAX measures
└── docs/
    ├── diagrams/         NARO_diagrams.drawio (editable) + PNG exports
    ├── screenshots/      evidence for the report
    └── 01_requirements_and_architecture.md
```

## Setup

1. Python 3.11+: `pip install -r requirements.txt`
2. MySQL 8.0+: create the database and ETL user (see `docs/01_requirements_and_architecture.md`, section 7).
3. Copy `config.example.ini` to `config.ini` and enter your MySQL password.
4. Power BI Desktop (Microsoft Store) and MySQL Connector/NET (needed by Power BI's MySQL connector).

## Running the pipeline (Milestone 2)

```
python src/run_pipeline.py     # bronze -> offline sync -> silver -> gold
python -m pytest -v            # 11 automated tests
```

Outputs appear in `lake/`; data-quality results are in `lake/quarantine/dq_summary.csv` and
`lake/quarantine/dq_log.csv`. See `docs/02_ingestion_and_transformation.md`.

## Loading the MySQL warehouse (Milestone 3)

1. In MySQL Workbench (NARO ETL connection) run `sql/01_create_schema.sql`.
2. `python src/run_pipeline.py --load-mysql`   (pipeline + load + row-count verification)
3. In Workbench run `sql/02_verify_schema.sql` and `sql/03_constraint_tests.sql`.
4. As root, run `sql/04_create_bi_user.sql` once (read-only login for Power BI).

See `docs/03_data_model.md`.

## Indicators and dashboard (Milestone 4)

1. In Workbench run `sql/05_indicators.sql` (7 indicators as views + queries).
2. Build the Power BI dashboard following `docs/04_dashboard_guide.md`
   (measures in `powerbi/measures.dax`, theme `powerbi/naro_theme.json`, layouts in `powerbi/wireframes/`).

## Milestones

| # | Deliverable | Status |
|---|---|---|
| 1 | Cloud architecture, data-flow and offline-sync diagrams; requirements | Done |
| 2 | Ingestion and transformation workflows, offline synchronisation | Done |
| 3 | Logical warehouse schema (MySQL star schema) | Done |
| 4 | Analytical queries, indicators and Power BI dashboard | Done |
| 5 | Technical report: implementation, testing, risks, recommendations | — |

## Data notice

All records in `data/` are synthetic teaching data, not real NARO, farmer, weather, market or
satellite records.
