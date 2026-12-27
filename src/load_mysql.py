"""Step 5 - Load the GOLD star schema into MySQL (naro_dw).

Usage (from the project folder, after run_pipeline.py and sql/01_create_schema.sql):
    python src/load_mysql.py

What it does
    1. reads the login details from config.ini (user naro_etl - never root)
    2. opens ONE transaction and
         - empties the tables, children first (fact -> dim) so foreign keys never break
         - inserts the gold CSV files, parents first (dim -> fact)
       if anything fails, MySQL rolls back and the previous data stays untouched
    3. loads the data-quality and sync results into the etl_ tables
    4. counts the rows in every table, compares them with the CSV files and
       writes the result to etl_load_audit

Strategy: FULL REFRESH. With ~5,000 rows a complete reload takes a few seconds and
is the simplest way to stay consistent with the lake. At national scale this would
switch to incremental loads (INSERT ... ON DUPLICATE KEY UPDATE on new partitions).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import get_logger, lake_paths, read_config  # noqa: E402

log = get_logger("load")

# parents first: a fact row can only be inserted after the dimension rows it points to
LOAD_ORDER = ["dim_district", "dim_crop", "dim_date", "dim_farmer", "dim_farm",
              "fact_production", "fact_market_price", "fact_weather"]
BOOL_COLUMNS = {"has_phone_on_file", "is_yield_outlier", "is_price_outlier"}


def get_engine():
    c = read_config()["mysql"]
    url = URL.create("mysql+pymysql", username=c["user"], password=c["password"],
                     host=c.get("host", "localhost"), port=int(c.get("port", 3306)),
                     database=c["database"], query={"charset": "utf8mb4"})
    return create_engine(url)


def _prepare(df: pd.DataFrame) -> pd.DataFrame:
    for col in BOOL_COLUMNS & set(df.columns):
        df[col] = df[col].astype(bool).astype(int)
    return df.astype(object).where(df.notna(), None)      # NaN -> SQL NULL


def load(lake_dir: Path | None = None) -> pd.DataFrame:
    z = lake_paths(lake_dir)
    missing = [t for t in LOAD_ORDER if not (z["gold"] / f"{t}.csv").exists()]
    if missing:
        raise FileNotFoundError(f"gold files missing {missing} - run  python src/run_pipeline.py  first")

    frames = {t: pd.read_csv(z["gold"] / f"{t}.csv", dtype={"age_years": "Int64", "harvest_year": "Int64"})
              for t in LOAD_ORDER}
    dq_summary = pd.read_csv(z["quarantine"] / "dq_summary.csv")
    dq_log = pd.read_csv(z["quarantine"] / "dq_log.csv", dtype=str)
    sync_stats = pd.read_csv(z["bronze"] / "_sync_stats.csv")
    run_id = str(dq_summary["run_id"].iloc[0])

    engine = get_engine()
    with engine.begin() as conn:                               # one transaction: all or nothing
        for t in reversed(LOAD_ORDER):
            conn.execute(text(f"DELETE FROM {t}"))
        for t in ("etl_dq_summary", "etl_dq_log", "etl_sync_stats"):
            conn.execute(text(f"DELETE FROM {t}"))

        for t in LOAD_ORDER:
            _prepare(frames[t]).to_sql(t, conn, if_exists="append", index=False, method="multi", chunksize=500)
            log.info("loaded  %-18s %5d rows", t, len(frames[t]))

        _prepare(dq_summary).to_sql("etl_dq_summary", conn, if_exists="append", index=False, method="multi")
        _prepare(dq_log).to_sql("etl_dq_log", conn, if_exists="append", index=False, method="multi", chunksize=500)
        _prepare(sync_stats).to_sql("etl_sync_stats", conn, if_exists="append", index=False, method="multi")
        log.info("loaded  data-quality log (%d events), DQ summary, sync statistics", len(dq_log))

    # verification: row counts in MySQL must equal row counts in the gold files
    audit = []
    with engine.begin() as conn:
        for t in LOAD_ORDER:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            status = "OK" if n == len(frames[t]) else "MISMATCH"
            audit.append(dict(run_id=run_id, table_name=t, rows_in_file=len(frames[t]),
                              rows_in_table=n, status=status))
        pd.DataFrame(audit).to_sql("etl_load_audit", conn, if_exists="append", index=False)
    engine.dispose()

    result = pd.DataFrame(audit)
    print("\nLOAD VERIFICATION (gold file rows vs MySQL table rows)")
    print(result[["table_name", "rows_in_file", "rows_in_table", "status"]].to_string(index=False))
    if (result["status"] != "OK").any():
        raise SystemExit("Row counts do not match - check the log above")
    log.info("all %d tables loaded and verified", len(result))
    return result


if __name__ == "__main__":
    load()
