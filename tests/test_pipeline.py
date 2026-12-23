"""Automated tests for the Milestone 2 pipeline.

Run from the project folder with:   python -m pytest -v

Each test runs against a temporary lake folder, so your real lake/ is untouched.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import build_gold, run_pipeline, sync_simulator  # noqa: E402
from src.common import load_reference  # noqa: E402


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    lake_dir = tmp_path_factory.mktemp("lake")
    run_pipeline.run(lake_dir=lake_dir, fresh=True)
    return lake_dir


def read(lake, zone, name):
    return pd.read_csv(lake / zone / f"{name}.csv", dtype=str)


# ----------------------------------------------------------------- data quality
EXPECTED_ANOMALIES = {
    ("farmers_mobile", "F0005", "FAR-03"),   # age 0
    ("farmers_mobile", "F0013", "FAR-04"),   # missing phone
    ("farmers_mobile", "F0021", "FAR-02"),   # district D999
    ("farmers_mobile", "F0032", "FAR-07"),   # '  RUTH AKELLO  '
    ("production", "PR00006", "PRD-05"),     # planted area 0
    ("production", "PR00008", "PRD-02"),     # crop C999
    ("market_prices", "MP00011", "MKT-03"),  # price -500
    ("market_prices", "MP00023", "MKT-01"),  # date 2025-13-40
    ("market_prices", "MP00031", "MKT-04"),  # district D999
    ("weather", "W00004", "WTH-04"),         # temperature 85 C
    ("weather", "W00010", "WTH-05"),         # rainfall -12 mm
}


def test_all_eleven_known_anomalies_are_caught(lake):
    log = read(lake, "quarantine", "dq_log")
    found = set(zip(log["table_name"], log["record_id"], log["rule_id"]))
    missing = EXPECTED_ANOMALIES - found
    assert not missing, f"anomalies not detected: {missing}"


def test_rejected_rows_are_not_in_silver(lake):
    assert not {"PR00006", "PR00008"} & set(read(lake, "silver", "production")["production_record_id"])
    assert not {"MP00011", "MP00023", "MP00031"} & set(read(lake, "silver", "market_prices")["market_price_id"])


def test_mobile_conflicts_resolved_from_master(lake):
    f = read(lake, "silver", "farmers").set_index("farmer_id")
    assert f.loc["F0005", "age_years"] == "70"
    assert f.loc["F0013", "phone_number"] == "0733790237"
    assert f.loc["F0021", "district_id"] == "D001"
    assert f.loc["F0032", "farmer_name"] == "Ruth Akello"


def test_every_row_is_accounted_for(lake):
    """rows received = rows accepted + rows rejected, for every silver table."""
    s = read(lake, "quarantine", "dq_summary")
    s = s[s["table_name"] != "farmers_mobile"]
    for _, r in s.iterrows():
        assert int(r["rows_received"]) == int(r["rows_accepted"]) + int(r["rows_rejected"]), r["table_name"]


def test_silver_values_are_valid(lake):
    ref = load_reference()
    districts, crops = set(ref["districts"]["district_id"]), set(ref["crops"]["crop_id"])
    m = pd.read_csv(lake / "silver/market_prices.csv")
    assert (m["price_per_unit"] > 0).all()
    assert set(m["district_id"]) <= districts and set(m["crop_id"]) <= crops
    w = pd.read_csv(lake / "silver/weather.csv")
    assert w["temperature_c"].dropna().between(-5, 45).all()
    assert (w["rainfall_mm"].dropna() >= 0).all()
    p = pd.read_csv(lake / "silver/production.csv")
    assert (p["area_planted_ha"] > 0).all() and set(p["crop_id"]) <= crops


def test_yield_equals_quantity_divided_by_area(lake):
    p = pd.read_csv(lake / "silver/production.csv")
    calc = p["production_quantity_kg"] / p["area_planted_ha"]
    assert ((p["yield_kg_per_ha"] - calc).abs() <= 0.01 * calc + 0.1).all()


# ----------------------------------------------------------------- offline sync
def _stored_sync_records(lake):
    files = (lake / "bronze/market_prices_sync").glob("ingest_date=*/*.json")
    records = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            records += json.load(fh)["records"]
    return records


def test_sync_delivers_every_record_exactly_once(lake):
    stats = pd.read_csv(lake / "bronze/_sync_stats.csv")
    recs = _stored_sync_records(lake)
    uuids = [r["submission_uuid"] for r in recs]
    assert len(uuids) == stats["records_captured"].sum()      # nothing lost
    assert len(uuids) == len(set(uuids))                       # nothing stored twice


def test_replaying_all_uploads_stores_nothing_new(lake):
    """A phone restored from backup re-sends everything: the server must ignore it all."""
    before = len(_stored_sync_records(lake))
    result = sync_simulator.simulate(lake_dir=lake, replay=True)
    after = len(_stored_sync_records(lake))
    assert after == before
    assert result.attrs["duplicates_rejected"] >= result.attrs["total_captured"]


# ----------------------------------------------------------------- gold layer
def test_gold_star_schema_integrity(lake):
    names = ["dim_district", "dim_crop", "dim_farmer", "dim_farm", "dim_date",
             "fact_production", "fact_market_price", "fact_weather"]
    g = {n: pd.read_csv(lake / "gold" / f"{n}.csv") for n in names}
    build_gold.check_integrity(g)       # raises if any foreign key is broken


def test_no_personal_data_in_gold(lake):
    for f in (lake / "gold").glob("*.csv"):
        cols = set(pd.read_csv(f, nrows=1).columns)
        assert not {"farmer_name", "phone_number"} & cols, f.name


def test_pipeline_is_repeatable(lake, tmp_path):
    run_pipeline.run(lake_dir=tmp_path, fresh=True)
    for name in ["production", "market_prices", "weather", "farmers"]:
        a = pd.read_csv(lake / "silver" / f"{name}.csv")
        b = pd.read_csv(tmp_path / "silver" / f"{name}.csv")
        assert len(a) == len(b), name
