"""Step 1 - Ingest batch sources into the BRONZE zone.

Bronze is the "keep everything exactly as received" layer: values are not
changed here, even obviously wrong ones (e.g. date 2025-13-40), so that any
later cleaning decision can be audited and re-run from the original data.

Layout written:
    lake/bronze/<source>/ingest_date=YYYY-MM-DD/<run_id>__<original file name>
    lake/bronze/_manifest.csv   (one row per file: rows, size, SHA-256 fingerprint)

Batch sources handled here (the mobile market-price channel arrives through the
offline sync simulator instead - see sync_simulator.py):

    source             simulates                         original file
    farmers_master     district CSV upload               raw/csv_uploads/farmer_registrations_master.csv
    farmers_mobile     mobile-form export                raw/mobile_forms/farmer_registrations_mobile.csv
    farms              district CSV upload               raw/csv_uploads/farms.csv
    production         district office upload            raw/district_production/district_crop_production.csv
    market_prices_csv  field officers' CSV uploads       raw/market_submissions/... (rows with channel 'CSV upload')
    weather            scheduled weather-API pull        raw/weather_api/weather_observations.json
    geospatial         monthly GIS extract               raw/geospatial/farm_geospatial_attributes.csv
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import RAW_DIR, get_logger, lake_paths, sha256_of, utc_now  # noqa: E402

log = get_logger("ingest")

BATCH_SOURCES = {
    "farmers_master": RAW_DIR / "csv_uploads/farmer_registrations_master.csv",
    "farmers_mobile": RAW_DIR / "mobile_forms/farmer_registrations_mobile.csv",
    "farms": RAW_DIR / "csv_uploads/farms.csv",
    "production": RAW_DIR / "district_production/district_crop_production.csv",
    "geospatial": RAW_DIR / "geospatial/farm_geospatial_attributes.csv",
}
MARKET_FILE = RAW_DIR / "market_submissions/market_prices_field_officers.csv"
WEATHER_FILE = RAW_DIR / "weather_api/weather_observations.json"


def _target(bronze: Path, source: str, run_id: str, filename: str) -> Path:
    folder = bronze / source / f"ingest_date={date.today().isoformat()}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{run_id}__{filename}"


def fetch_weather_api() -> dict:
    """Stand-in for the scheduled weather-API call.

    In production this function would call the provider, for example:
        import requests
        r = requests.get("https://api.open-meteo.com/v1/forecast",
                         params={"latitude": -0.3376, "longitude": 31.743,
                                 "daily": "temperature_2m_mean,precipitation_sum"},
                         timeout=30)
        r.raise_for_status()
        return r.json()
    For this project the supplied JSON file plays the role of the API response.
    """
    with open(WEATHER_FILE, encoding="utf-8") as f:
        return json.load(f)


def ingest(run_id: str, lake_dir: Path | None = None) -> pd.DataFrame:
    z = lake_paths(lake_dir)
    manifest = []

    def record(source, path, rows):
        manifest.append(dict(run_id=run_id, source=source, file=str(path.relative_to(z["root"])),
                             rows=rows, bytes=path.stat().st_size, sha256=sha256_of(path),
                             ingested_at=utc_now()))
        log.info("bronze  %-18s %5d rows -> %s", source, rows, path.name)

    # 1. Plain batch files: copied byte-for-byte.
    for source, src in BATCH_SOURCES.items():
        dst = _target(z["bronze"], source, run_id, src.name)
        shutil.copyfile(src, dst)
        with open(dst, encoding="utf-8") as fh:
            rows = sum(1 for _ in fh) - 1
        record(source, dst, rows)

    # 2. Market prices submitted by CSV upload. The supplied file mixes both channels,
    #    so the CSV-upload rows are separated here; the mobile-form rows travel through
    #    the offline sync simulator. Read as text so no value is altered.
    mp = pd.read_csv(MARKET_FILE, dtype=str, keep_default_na=False)
    csv_rows = mp[mp["submission_channel"] == "CSV upload"]
    dst = _target(z["bronze"], "market_prices_csv", run_id, "market_prices_csv_upload.csv")
    csv_rows.to_csv(dst, index=False)
    record("market_prices_csv", dst, len(csv_rows))

    # 3. Weather API response stored as raw JSON.
    payload = fetch_weather_api()
    dst = _target(z["bronze"], "weather", run_id, "weather_api_response.json")
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    record("weather", dst, len(payload["observations"]))

    m = pd.DataFrame(manifest)
    mpath = z["bronze"] / "_manifest.csv"
    m.to_csv(mpath, mode="a", header=not mpath.exists(), index=False)
    return m


def latest_snapshot(bronze: Path, source: str) -> Path:
    """Batch sources are full snapshots, so silver reads only the newest one."""
    files = sorted((bronze / source).glob("ingest_date=*/*"))
    if not files:
        raise FileNotFoundError(f"no bronze files for source '{source}' - run ingestion first")
    return files[-1]


if __name__ == "__main__":
    from src.common import new_run_id
    ingest(new_run_id())
