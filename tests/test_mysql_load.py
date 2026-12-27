"""Tests for the MySQL warehouse (Milestone 3).

They need MySQL running and the data loaded (python src/load_mysql.py).
If MySQL cannot be reached they are SKIPPED, not failed, so the Milestone 2
tests can still run on a computer without a database.
"""
import sys
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import PROJECT_ROOT  # noqa: E402
from src.load_mysql import LOAD_ORDER, get_engine  # noqa: E402


@pytest.fixture(scope="module")
def conn():
    try:
        engine = get_engine()
        c = engine.connect()
    except (FileNotFoundError, OperationalError) as exc:
        pytest.skip(f"MySQL not available: {exc}")
    yield c
    c.close()
    engine.dispose()


def scalar(conn, sql):
    return conn.execute(text(sql)).scalar()


def test_table_counts_match_gold_files(conn):
    for t in LOAD_ORDER:
        expected = len(pd.read_csv(PROJECT_ROOT / "lake" / "gold" / f"{t}.csv"))
        assert scalar(conn, f"SELECT COUNT(*) FROM {t}") == expected, t


def test_no_orphan_fact_rows(conn):
    assert scalar(conn, """SELECT COUNT(*) FROM fact_market_price m
                           LEFT JOIN dim_date d ON d.date_key = m.date_key WHERE d.date_key IS NULL""") == 0
    assert scalar(conn, """SELECT COUNT(*) FROM fact_production p
                           LEFT JOIN dim_farm f ON f.farm_id = p.farm_id WHERE f.farm_id IS NULL""") == 0


def test_seeded_bad_records_not_in_warehouse(conn):
    assert scalar(conn, """SELECT COUNT(*) FROM fact_market_price
                           WHERE market_price_id IN ('MP00011','MP00023','MP00031')""") == 0
    assert scalar(conn, """SELECT COUNT(*) FROM fact_production
                           WHERE production_record_id IN ('PR00006','PR00008')""") == 0


@pytest.mark.parametrize("sql", [
    # negative price -> CHECK constraint
    """INSERT INTO fact_market_price (market_price_id, date_key, district_id, crop_id, price_ugx_per_kg,
       submitted_by, submission_channel, ingestion_path)
       VALUES ('TEST1', 20250106, 'D001', 'C001', -500, 'x', 'x', 'x')""",
    # unknown district -> FOREIGN KEY
    """INSERT INTO fact_market_price (market_price_id, date_key, district_id, crop_id, price_ugx_per_kg,
       submitted_by, submission_channel, ingestion_path)
       VALUES ('TEST2', 20250106, 'D999', 'C001', 1200, 'x', 'x', 'x')""",
    # impossible temperature -> CHECK constraint
    """INSERT INTO fact_weather (observation_id, date_key, district_id, temperature_c)
       VALUES ('TEST3', 20250107, 'D001', 85)""",
])
def test_database_rejects_bad_rows(conn, sql):
    conn.rollback()                      # start clean
    try:
        with pytest.raises((IntegrityError, OperationalError)):
            conn.execute(text(sql))
    finally:
        conn.rollback()                  # nothing is ever saved
