"""Step 4 - Build the GOLD zone: a star schema ready to load into MySQL.

Dimensions (descriptive "who / what / where / when")
    dim_district   5 districts with region and centre coordinates
    dim_crop       8 crops with category
    dim_farmer     farmers WITHOUT names or phone numbers (privacy by design)
    dim_farm       farms with size class and geospatial attributes merged in
    dim_date       one row per calendar day, with week, month, quarter and season

Facts (measurable events)
    fact_production     one row per farm x crop x season  (area, quantity, yield)
    fact_market_price   one row per district x crop x price date (UGX/kg)
    fact_weather        one row per district x observation date

Every foreign key is checked before the files are written; the step fails if a
fact row points to a dimension row that does not exist.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import get_logger, lake_paths, load_reference  # noqa: E402

log = get_logger("gold")


def _read(silver: Path, name: str) -> pd.DataFrame:
    return pd.read_csv(silver / f"{name}.csv", dtype={"phone_number": str, "harvest_year": "Int64"})


def date_key(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s).dt.strftime("%Y%m%d").astype(int)


def build_dim_date(*date_series: pd.Series) -> pd.DataFrame:
    all_dates = pd.to_datetime(pd.concat(date_series, ignore_index=True).dropna())
    start = pd.Timestamp(all_dates.min().year, 1, 1)
    end = pd.Timestamp(all_dates.max().year, 12, 31)
    d = pd.DataFrame({"full_date": pd.date_range(start, end, freq="D")})
    iso = d["full_date"].dt.isocalendar()
    d.insert(0, "date_key", d["full_date"].dt.strftime("%Y%m%d").astype(int))
    d["year"] = d["full_date"].dt.year
    d["quarter"] = d["full_date"].dt.quarter
    d["month"] = d["full_date"].dt.month
    d["month_name"] = d["full_date"].dt.strftime("%b")
    d["month_label"] = d["full_date"].dt.strftime("%Y-%m")
    d["iso_week"] = iso["week"].astype(int)
    d["week_start_date"] = (d["full_date"] - pd.to_timedelta(d["full_date"].dt.weekday, unit="D")).dt.date
    d["day_of_week"] = d["full_date"].dt.day_name()
    # Illustrative season mapping used throughout the project: Jan-Jun = A, Jul-Dec = B
    d["season"] = d["year"].astype(str) + d["month"].map(lambda m: "A" if m <= 6 else "B")
    d["full_date"] = d["full_date"].dt.date
    return d


def age_band(age: pd.Series) -> pd.Series:
    return pd.cut(age, bins=[17, 24, 34, 44, 54, 64, 120],
                  labels=["18-24", "25-34", "35-44", "45-54", "55-64", "65+"]).astype(str).replace("nan", "Unknown")


def build(lake_dir: Path | None = None) -> dict[str, pd.DataFrame]:
    z = lake_paths(lake_dir)
    s = z["silver"]
    ref = load_reference()
    farmers, farms, geo = _read(s, "farmers"), _read(s, "farms"), _read(s, "farm_geospatial")
    prod, market, weather = _read(s, "production"), _read(s, "market_prices"), _read(s, "weather")

    g = {}
    g["dim_district"] = ref["districts"].copy()
    g["dim_crop"] = ref["crops"].copy()

    g["dim_farmer"] = pd.DataFrame({
        "farmer_id": farmers["farmer_id"],
        "sex": farmers["sex"].fillna("Unknown"),
        "age_years": farmers["age_years"],
        "age_band": age_band(farmers["age_years"]),
        "district_id": farmers["district_id"],
        "farmer_group": farmers["farmer_group"],
        "registration_date": farmers["registration_date"],
        "source_system": farmers["source_system"],
        "has_phone_on_file": farmers["phone_number"].notna(),   # phone itself is NOT copied to gold
    })

    farm = farms.merge(geo, on="farm_id", how="left")
    farm["farm_size_class"] = pd.cut(farm["farm_area_ha"], bins=[0, 2, 5, 1000],
                                     labels=["Small (<2 ha)", "Medium (2-5 ha)", "Large (>5 ha)"]).astype(str)
    g["dim_farm"] = farm[["farm_id", "farmer_id", "district_id", "farm_area_ha", "farm_size_class", "land_tenure",
                          "farming_system", "latitude", "longitude", "soil_type", "elevation_m", "slope_class",
                          "km_from_district_centre"]]

    g["dim_date"] = build_dim_date(market["price_date"], weather["observation_date"], farmers["registration_date"])

    g["fact_production"] = prod[["production_record_id", "farm_id", "farmer_id", "district_id", "crop_id", "season",
                                 "season_year", "season_half", "harvest_year", "area_planted_ha",
                                 "production_quantity_kg", "yield_kg_per_ha", "is_yield_outlier", "source_system"]]

    mk = market.copy()
    delay = (pd.to_datetime(mk["received_at"]) - pd.to_datetime(mk["captured_at"])).dt.total_seconds() / 86400
    g["fact_market_price"] = pd.DataFrame({
        "market_price_id": mk["market_price_id"],
        "date_key": date_key(mk["price_date"]),
        "district_id": mk["district_id"],
        "crop_id": mk["crop_id"],
        "price_ugx_per_kg": mk["price_per_unit"],
        "submitted_by": mk["submitted_by"],
        "submission_channel": mk["submission_channel"],
        "ingestion_path": mk["ingestion_path"],
        "sync_delay_days": delay.round(2),
        "is_price_outlier": mk["is_price_outlier"],
    })

    g["fact_weather"] = pd.DataFrame({
        "observation_id": weather["observation_id"],
        "date_key": date_key(weather["observation_date"]),
        "district_id": weather["district_id"],
        "temperature_c": weather["temperature_c"],
        "rainfall_mm": weather["rainfall_mm"],
        "relative_humidity_pct": weather["relative_humidity_pct"],
        "wind_speed_kmh": weather["wind_speed_kmh"],
    })

    check_integrity(g)
    for name, df in g.items():
        df.to_csv(z["gold"] / f"{name}.csv", index=False)
        log.info("gold    %-18s %5d rows", name, len(df))
    return g


FOREIGN_KEYS = [
    ("dim_farmer", "district_id", "dim_district", "district_id"),
    ("dim_farm", "farmer_id", "dim_farmer", "farmer_id"),
    ("dim_farm", "district_id", "dim_district", "district_id"),
    ("fact_production", "farm_id", "dim_farm", "farm_id"),
    ("fact_production", "farmer_id", "dim_farmer", "farmer_id"),
    ("fact_production", "district_id", "dim_district", "district_id"),
    ("fact_production", "crop_id", "dim_crop", "crop_id"),
    ("fact_market_price", "date_key", "dim_date", "date_key"),
    ("fact_market_price", "district_id", "dim_district", "district_id"),
    ("fact_market_price", "crop_id", "dim_crop", "crop_id"),
    ("fact_weather", "date_key", "dim_date", "date_key"),
    ("fact_weather", "district_id", "dim_district", "district_id"),
]


def check_integrity(g: dict[str, pd.DataFrame]) -> None:
    problems = []
    for child, col, parent, pcol in FOREIGN_KEYS:
        orphans = ~g[child][col].isin(g[parent][pcol])
        if orphans.any():
            problems.append(f"{child}.{col}: {int(orphans.sum())} values missing in {parent}.{pcol}")
    for name, key in [("dim_district", "district_id"), ("dim_crop", "crop_id"), ("dim_farmer", "farmer_id"),
                      ("dim_farm", "farm_id"), ("dim_date", "date_key"),
                      ("fact_production", "production_record_id"), ("fact_market_price", "market_price_id"),
                      ("fact_weather", "observation_id")]:
        if g[name][key].duplicated().any():
            problems.append(f"{name}.{key} is not unique")
    if problems:
        raise ValueError("Gold integrity check failed:\n  " + "\n  ".join(problems))
    log.info("gold    integrity check passed: %d foreign keys, 8 primary keys", len(FOREIGN_KEYS))


if __name__ == "__main__":
    build()
