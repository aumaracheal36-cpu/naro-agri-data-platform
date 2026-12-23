"""Step 3 - Validate and clean bronze data into the SILVER zone.

Every table goes through the same pattern:
    1. read the newest bronze data as TEXT (so bad values can be reported exactly)
    2. apply rules in order; each rule has an id, a severity and a message
         reject  -> row moved to lake/quarantine/<table>_rejected.csv
         fix     -> value corrected, old and new value logged
         nullify -> impossible value set to empty (NULL), rest of the row kept
         warn    -> row kept, issue logged for analysts
    3. convert columns to proper types and write lake/silver/<table>.csv

All events go to lake/quarantine/dq_log.csv, and a per-table summary goes to
lake/quarantine/dq_summary.csv. Because rejected rows are counted, every table
satisfies:  rows received = rows accepted + rows rejected.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import DQLog, get_logger, lake_paths, load_reference  # noqa: E402
from src.ingest_bronze import latest_snapshot  # noqa: E402

log = get_logger("silver")

ALLOWED = {
    "sex": {"Male", "Female"},
    "land_tenure": {"Owned", "Customary", "Leased", "Family land"},
    "farming_system": {"Rain-fed", "Irrigated", "Mixed"},
    "soil_type": {"Clay", "Loam", "Sandy loam", "Clay loam"},
    "slope_class": {"Low", "Moderate", "High"},
}
UGANDA_BBOX = dict(lat=(-1.5, 4.3), lon=(29.5, 35.1))
PHONE_PATTERN = r"^07\d{8}$"


class Table:
    """Holds one table while rules are applied and tracks what happened to it."""

    def __init__(self, name: str, df: pd.DataFrame, id_col: str, dq: DQLog):
        self.name, self.df, self.id_col, self.dq = name, df.reset_index(drop=True), id_col, dq
        self.received = len(df)
        self.rejected: list[pd.DataFrame] = []

    def rule(self, rule_id, severity, column, mask, message, new_values=None):
        mask = pd.Series(mask, index=self.df.index).fillna(False).astype(bool)
        if not mask.any():
            return 0
        hits = self.df[mask]
        for idx, row in hits.iterrows():
            bad = row[column] if column in row else None
            new = new_values.loc[idx] if new_values is not None else None
            self.dq.add(self.name, row[self.id_col], rule_id, severity, column, bad, message, new)
        if severity == "reject":
            q = hits.copy()
            q["rule_id"], q["reason"], q["run_id"] = rule_id, message, self.dq.run_id
            self.rejected.append(q)
            self.df = self.df[~mask].reset_index(drop=True)
        elif severity == "nullify":
            self.df.loc[mask, column] = np.nan
        elif severity == "fix":
            self.df.loc[mask, column] = new_values[mask]
        return int(mask.sum())

    def quarantine(self) -> pd.DataFrame:
        return pd.concat(self.rejected, ignore_index=True) if self.rejected else pd.DataFrame()


def _num(s):
    return pd.to_numeric(s, errors="coerce")


def _date(s):
    return pd.to_datetime(s, errors="coerce", format="%Y-%m-%d")


def _strip(df):
    return df.apply(lambda c: c.str.strip() if c.dtype == object else c)


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi, dl = p2 - p1, np.radians(lon2 - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


# ================================================================== FARMERS
def farmer_rules(t: Table, districts: set, today: date, district_severity: str = "reject"):
    """Shared farmer checks. The mobile export uses district_severity='nullify' so the
    row survives and the master value can replace it during reconciliation."""
    d = t.df
    t.rule("FAR-01", "reject", "farmer_id", d["farmer_id"].duplicated(keep="last"), "duplicate farmer_id; latest kept")
    d = t.df
    t.rule("FAR-02", district_severity, "district_id", ~d["district_id"].isin(districts),
           "district_id not in reference list")
    d = t.df
    age = _num(d["age_years"])
    t.rule("FAR-03", "nullify", "age_years", (age < 18) | (age > 100) | age.isna(),
           "age missing or outside plausible range 18-100")
    d = t.df
    t.rule("FAR-04", "nullify", "phone_number", ~d["phone_number"].fillna("").str.match(PHONE_PATTERN),
           "phone missing or not in format 07XXXXXXXX")
    d = t.df
    t.rule("FAR-05", "nullify", "sex", ~d["sex"].isin(ALLOWED["sex"]), "sex not in allowed values")
    d = t.df
    reg = _date(d["registration_date"])
    t.rule("FAR-06", "nullify", "registration_date", reg.isna() | (reg.dt.date > today),
           "registration date invalid or in the future")


def build_farmers(bronze, dq, districts, today):
    master = _strip(pd.read_csv(latest_snapshot(bronze, "farmers_master"), dtype=str, keep_default_na=False))
    mobile = pd.read_csv(latest_snapshot(bronze, "farmers_mobile"), dtype=str, keep_default_na=False)

    # --- 1. check the mobile export on its own, so its problems are documented
    m = Table("farmers_mobile", mobile, "farmer_id", dq)
    clean_name = m.df["farmer_name"].str.strip().str.split().str.join(" ").str.title()
    m.rule("FAR-07", "fix", "farmer_name", clean_name != m.df["farmer_name"],
           "extra spaces / inconsistent capitals in name", clean_name)
    m.df = _strip(m.df).replace({"": np.nan})
    farmer_rules(m, districts, today, district_severity="nullify")

    # --- 2. reconcile: the master CSV is the trusted source; log every field where
    #        the mobile export disagrees, recording which value was kept
    #        (compare the ORIGINAL mobile values, with only the name formatting cleaned,
    #         so the log shows exactly what the phone sent, e.g. age 0)
    original = _strip(mobile).replace({"": np.nan})
    original["farmer_name"] = original["farmer_name"].str.split().str.join(" ").str.title()
    merged = original.merge(master, on="farmer_id", how="left", suffixes=("_mobile", ""))
    for col in ["farmer_name", "sex", "age_years", "phone_number", "district_id", "farmer_group", "registration_date"]:
        a = merged[f"{col}_mobile"].fillna("<missing>")
        b = merged[col].fillna("<missing>")
        for _, r in merged[(a != b) & merged[col].notna()].iterrows():
            dq.add("farmers_mobile", r["farmer_id"], "FAR-08", "fix", col, r[f"{col}_mobile"],
                   "mobile export disagrees with master CSV; master value used", r[col])

    # --- 3. silver = master records, validated with the same rules
    f = Table("farmers", master.replace({"": np.nan}), "farmer_id", dq)
    clean_name = f.df["farmer_name"].str.split().str.join(" ").str.title()
    f.rule("FAR-07", "fix", "farmer_name", clean_name != f.df["farmer_name"],
           "extra spaces / inconsistent capitals in name", clean_name)
    farmer_rules(f, districts, today)
    f.df["age_years"] = _num(f.df["age_years"]).astype("Int64")
    f.df["registration_date"] = _date(f.df["registration_date"]).dt.date
    return f, m


# ================================================================== FARMS + GEO
def build_farms(bronze, dq, districts, farmers):
    t = Table("farms", pd.read_csv(latest_snapshot(bronze, "farms"), dtype=str, keep_default_na=False)
              .pipe(_strip).replace({"": np.nan}), "farm_id", dq)
    t.rule("FAM-01", "reject", "farm_id", t.df["farm_id"].duplicated(keep="last"), "duplicate farm_id; latest kept")
    t.rule("FAM-02", "reject", "farmer_id", ~t.df["farmer_id"].isin(farmers["farmer_id"]), "farmer_id not found in farmers")
    t.rule("FAM-03", "reject", "district_id", ~t.df["district_id"].isin(districts), "district_id not in reference list")
    area = _num(t.df["farm_area_ha"])
    t.rule("FAM-04", "reject", "farm_area_ha", area.isna() | (area <= 0) | (area > 100),
           "farm area missing, zero/negative or above 100 ha")
    t.rule("FAM-05", "warn", "land_tenure", ~t.df["land_tenure"].isin(ALLOWED["land_tenure"]), "unknown land tenure")
    t.rule("FAM-05", "warn", "farming_system", ~t.df["farming_system"].isin(ALLOWED["farming_system"]),
           "unknown farming system")
    home = t.df["farmer_id"].map(farmers.set_index("farmer_id")["district_id"])
    t.rule("FAM-06", "warn", "district_id", home != t.df["district_id"], "farm district differs from farmer's district")
    t.df["farm_area_ha"] = _num(t.df["farm_area_ha"])
    t.df["record_created_date"] = _date(t.df["record_created_date"]).dt.date
    return t


def build_geo(bronze, dq, farms, ref_districts):
    t = Table("farm_geospatial", pd.read_csv(latest_snapshot(bronze, "geospatial"), dtype=str, keep_default_na=False)
              .pipe(_strip).replace({"": np.nan}), "farm_id", dq)
    t.rule("GEO-01", "reject", "farm_id", ~t.df["farm_id"].isin(farms["farm_id"]), "farm_id not found in farms")
    t.rule("GEO-01", "reject", "farm_id", t.df["farm_id"].duplicated(keep="last"), "duplicate farm_id; latest kept")
    lat, lon = _num(t.df["latitude"]), _num(t.df["longitude"])
    outside = lat.isna() | lon.isna() | ~lat.between(*UGANDA_BBOX["lat"]) | ~lon.between(*UGANDA_BBOX["lon"])
    t.rule("GEO-02", "reject", "latitude", outside, "coordinates missing or outside Uganda")
    lat, lon = _num(t.df["latitude"]), _num(t.df["longitude"])
    dist_id = t.df["farm_id"].map(farms.set_index("farm_id")["district_id"])
    cen = ref_districts.set_index("district_id")
    km = _haversine_km(lat, lon, dist_id.map(cen["centroid_latitude"]), dist_id.map(cen["centroid_longitude"]))
    t.rule("GEO-03", "warn", "latitude", km > 75, "farm more than 75 km from its district centre")
    elev = _num(t.df["elevation_m"])
    t.rule("GEO-04", "nullify", "elevation_m", (elev < 600) | (elev > 4500), "elevation outside 600-4500 m")
    t.rule("GEO-05", "warn", "soil_type", ~t.df["soil_type"].isin(ALLOWED["soil_type"]), "unknown soil type")
    t.rule("GEO-05", "warn", "slope_class", ~t.df["slope_class"].isin(ALLOWED["slope_class"]), "unknown slope class")
    for c in ("latitude", "longitude", "elevation_m"):
        t.df[c] = _num(t.df[c])
    t.df["km_from_district_centre"] = km.round(1)
    return t


# ================================================================== PRODUCTION
def build_production(bronze, dq, districts, crops, farms):
    t = Table("production", pd.read_csv(latest_snapshot(bronze, "production"), dtype=str, keep_default_na=False)
              .pipe(_strip).replace({"": np.nan}), "production_record_id", dq)
    d = lambda: t.df  # noqa: E731
    t.rule("PRD-01", "reject", "production_record_id", d()["production_record_id"].duplicated(keep="last"),
           "duplicate record id; latest kept")
    t.rule("PRD-02", "reject", "crop_id", ~d()["crop_id"].isin(crops), "crop_id not in reference list")
    t.rule("PRD-03", "reject", "farm_id", ~d()["farm_id"].isin(farms["farm_id"]), "farm_id not found in farms")
    t.rule("PRD-04", "reject", "district_id", ~d()["district_id"].isin(districts), "district_id not in reference list")
    area = _num(d()["area_planted_ha"])
    t.rule("PRD-05", "reject", "area_planted_ha", area.isna() | (area <= 0),
           "planted area missing or zero - yield cannot be calculated")
    qty = _num(d()["production_quantity_kg"])
    t.rule("PRD-06", "reject", "production_quantity_kg", qty.isna() | (qty < 0), "production quantity missing or negative")
    t.rule("PRD-07", "reject", "season", ~d()["season"].fillna("").str.match(r"^\d{4}[AB]$"),
           "season not in format YYYYA / YYYYB")
    fa = d()["farm_id"].map(farms.set_index("farm_id")["farm_area_ha"])
    t.rule("PRD-08", "warn", "area_planted_ha", _num(d()["area_planted_ha"]) > fa, "planted area larger than farm area")
    owner = d()["farm_id"].map(farms.set_index("farm_id")["farmer_id"])
    t.rule("PRD-09", "fix", "farmer_id", owner != d()["farmer_id"], "farmer_id does not own this farm; farm owner used", owner)
    fdist = d()["farm_id"].map(farms.set_index("farm_id")["district_id"])
    t.rule("PRD-09", "fix", "district_id", fdist != d()["district_id"], "district differs from farm's district; farm district used", fdist)
    recomputed = (_num(d()["production_quantity_kg"]) / _num(d()["area_planted_ha"])).round(1)
    supplied = _num(d()["yield_kg_per_ha"])
    t.rule("PRD-10", "fix", "yield_kg_per_ha", (supplied - recomputed).abs() > 0.01 * recomputed,
           "supplied yield does not equal quantity / area; recalculated", recomputed.astype(str))
    t.rule("PRD-11", "warn", "harvest_year", d()["harvest_year"] != d()["season"].str[:4],
           "harvest_year differs from season year; season treated as authoritative")
    # convert types
    for c in ("area_planted_ha", "production_quantity_kg", "yield_kg_per_ha"):
        t.df[c] = _num(t.df[c])
    t.df["harvest_year"] = _num(t.df["harvest_year"]).astype("Int64")
    t.df["season_year"] = t.df["season"].str[:4].astype(int)
    t.df["season_half"] = t.df["season"].str[4]
    # statistical outlier check per crop (kept, flagged)
    q1 = t.df.groupby("crop_id")["yield_kg_per_ha"].transform(lambda s: s.quantile(0.25))
    q3 = t.df.groupby("crop_id")["yield_kg_per_ha"].transform(lambda s: s.quantile(0.75))
    out = (t.df["yield_kg_per_ha"] > q3 + 3 * (q3 - q1)) | (t.df["yield_kg_per_ha"] < q1 - 3 * (q3 - q1))
    t.rule("PRD-12", "warn", "yield_kg_per_ha", out, "yield is an extreme outlier for this crop (3 x IQR)")
    t.df["is_yield_outlier"] = out.values
    return t


# ================================================================== MARKET PRICES
def build_market(bronze, dq, districts, crops, today):
    csv_df = pd.read_csv(latest_snapshot(bronze, "market_prices_csv"), dtype=str, keep_default_na=False)
    csv_df["ingestion_path"] = "csv_upload"
    recs = []
    for f in sorted((bronze / "market_prices_sync").glob("ingest_date=*/*.json")):
        with open(f, encoding="utf-8") as fh:
            recs += json.load(fh)["records"]
    sync_df = pd.DataFrame(recs, dtype=str)
    sync_df["ingestion_path"] = "mobile_sync"
    df = pd.concat([csv_df, sync_df], ignore_index=True).pipe(_strip).replace({"": np.nan})

    t = Table("market_prices", df, "market_price_id", dq)
    d = lambda: t.df  # noqa: E731
    t.rule("MKT-01", "reject", "price_date", _date(d()["price_date"]).isna(), "price_date is not a valid date")
    t.rule("MKT-02", "reject", "price_date", _date(d()["price_date"]).dt.date > today, "price_date is in the future")
    p = _num(d()["price_per_unit"])
    t.rule("MKT-03", "reject", "price_per_unit", p.isna() | (p <= 0), "price missing, zero or negative")
    t.rule("MKT-04", "reject", "district_id", ~d()["district_id"].isin(districts), "district_id not in reference list")
    t.rule("MKT-05", "reject", "crop_id", ~d()["crop_id"].isin(crops), "crop_id not in reference list")
    t.rule("MKT-06", "reject", "currency", (d()["currency"] != "UGX") | (d()["unit"] != "kg"),
           "price not in UGX per kg")
    # duplicates: same record id, or same district + crop + date -> keep the latest received
    t.df = t.df.sort_values(["received_at", "market_price_id"], na_position="first").reset_index(drop=True)
    t.rule("MKT-07", "reject", "market_price_id", d()["market_price_id"].duplicated(keep="last"),
           "same record received twice; latest kept")
    t.rule("MKT-07", "reject", "price_date", d().duplicated(["district_id", "crop_id", "price_date"], keep="last"),
           "second price for same district, crop and date; latest kept")
    # types
    t.df["price_per_unit"] = _num(t.df["price_per_unit"])
    t.df["price_date"] = _date(t.df["price_date"]).dt.date
    # robust outlier flag: more than 4 median-absolute-deviations from the crop's median
    med = t.df.groupby("crop_id")["price_per_unit"].transform("median")
    mad = t.df.groupby("crop_id")["price_per_unit"].transform(lambda s: (s - s.median()).abs().median())
    out = (t.df["price_per_unit"] - med).abs() > 4 * 1.4826 * mad
    t.rule("MKT-08", "warn", "price_per_unit", out, "price is an outlier for this crop (> 4 robust SD from median)")
    t.df["is_price_outlier"] = out.values
    t.df = t.df.sort_values("market_price_id").reset_index(drop=True)
    return t


# ================================================================== WEATHER
def build_weather(bronze, dq, districts):
    with open(latest_snapshot(bronze, "weather"), encoding="utf-8") as fh:
        payload = json.load(fh)
    df = pd.DataFrame(payload["observations"]).astype(str).replace({"None": np.nan, "nan": np.nan})
    t = Table("weather", df, "observation_id", dq)
    d = lambda: t.df  # noqa: E731
    t.rule("WTH-01", "reject", "district_id", ~d()["district_id"].isin(districts), "district_id not in reference list")
    t.rule("WTH-02", "reject", "observation_date", _date(d()["observation_date"]).isna(), "observation_date invalid")
    t.rule("WTH-03", "reject", "observation_id", d().duplicated(["district_id", "observation_date"], keep="last"),
           "two observations for same district and date; latest kept")
    limits = {"temperature_c": (-5, 45, "temperature outside -5 to 45 C"),
              "rainfall_mm": (0, 500, "rainfall negative or above 500 mm"),
              "relative_humidity_pct": (0, 100, "humidity outside 0-100 %"),
              "wind_speed_kmh": (0, 150, "wind speed outside 0-150 km/h")}
    for i, (col, (lo, hi, msg)) in enumerate(limits.items(), start=4):
        v = _num(d()[col])
        t.rule(f"WTH-0{i}", "nullify", col, (v < lo) | (v > hi), msg + "; value set to NULL")
    for col in limits:
        t.df[col] = _num(t.df[col])
    t.df["observation_date"] = _date(t.df["observation_date"]).dt.date
    return t


# ================================================================== orchestration
def transform(run_id: str, lake_dir: Path | None = None, today: date | None = None) -> pd.DataFrame:
    z = lake_paths(lake_dir)
    today = today or date.today()
    ref = load_reference()
    districts, crops = set(ref["districts"]["district_id"]), set(ref["crops"]["crop_id"])
    dq = DQLog(run_id)

    farmers, farmers_mobile = build_farmers(z["bronze"], dq, districts, today)
    farms = build_farms(z["bronze"], dq, districts, farmers.df)
    geo = build_geo(z["bronze"], dq, farms.df, ref["districts"])
    prod = build_production(z["bronze"], dq, districts, crops, farms.df)
    market = build_market(z["bronze"], dq, districts, crops, today)
    weather = build_weather(z["bronze"], dq, districts)

    tables = [farmers, farms, geo, prod, market, weather]
    log_df = dq.frame()
    summary = []
    for t in tables + [farmers_mobile]:
        if t is not farmers_mobile:
            t.df.to_csv(z["silver"] / f"{t.name}.csv", index=False)
            q = t.quarantine()
            qpath = z["quarantine"] / f"{t.name}_rejected.csv"
            if len(q):
                q.to_csv(qpath, index=False)
            elif qpath.exists():
                qpath.unlink()
        ev = log_df[log_df["table_name"] == t.name]
        summary.append(dict(run_id=run_id, table_name=t.name, rows_received=t.received,
                            rows_accepted=len(t.df) if t is not farmers_mobile else pd.NA,
                            rows_rejected=sum(len(x) for x in t.rejected),
                            values_fixed=int((ev["severity"] == "fix").sum()),
                            values_nullified=int((ev["severity"] == "nullify").sum()),
                            warnings=int((ev["severity"] == "warn").sum())))
        log.info("silver  %-16s received=%5d accepted=%5s rejected=%d fixed=%d nullified=%d warnings=%d",
                 t.name, t.received, summary[-1]["rows_accepted"], summary[-1]["rows_rejected"],
                 summary[-1]["values_fixed"], summary[-1]["values_nullified"], summary[-1]["warnings"])

    log_df.to_csv(z["quarantine"] / "dq_log.csv", index=False)
    hist = z["quarantine"] / "dq_log_history.csv"
    log_df.to_csv(hist, mode="a", header=not hist.exists(), index=False)
    s = pd.DataFrame(summary)
    s["rows_accepted"] = s["rows_accepted"].astype("Int64")
    s.to_csv(z["quarantine"] / "dq_summary.csv", index=False)
    return s


if __name__ == "__main__":
    from src.common import new_run_id
    print(transform(new_run_id()).to_string(index=False))
