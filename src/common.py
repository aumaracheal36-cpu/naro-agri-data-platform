"""Shared helpers used by every pipeline step.

Keeps paths, the run identifier, logging and the data-quality (DQ) log in one
place so each step script stays short and readable.
"""
from __future__ import annotations

import configparser
import hashlib
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------- paths
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
REF_DIR = DATA_DIR / "reference"


def lake_paths(lake_dir: Path | None = None) -> dict[str, Path]:
    """Return the four lake zones. Tests pass a temporary folder instead."""
    lake = Path(lake_dir) if lake_dir else PROJECT_ROOT / "lake"
    zones = {z: lake / z for z in ("bronze", "silver", "gold", "quarantine")}
    for p in zones.values():
        p.mkdir(parents=True, exist_ok=True)
    zones["root"] = lake
    return zones


# ---------------------------------------------------------------- run context
def new_run_id() -> str:
    """A readable unique id for one pipeline run, e.g. 20261222T091500_ab12."""
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{now}_{uuid.uuid4().hex[:4]}"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_logger(name: str) -> logging.Logger:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    return logging.getLogger(name)


def sha256_of(path: Path) -> str:
    """Fingerprint of a file, stored in the bronze manifest for audit."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_config() -> configparser.ConfigParser:
    """Read config.ini (local stand-in for Azure Key Vault)."""
    cfg = configparser.ConfigParser()
    path = PROJECT_ROOT / "config.ini"
    if not path.exists():
        raise FileNotFoundError("config.ini not found - copy config.example.ini to config.ini first")
    cfg.read(path)
    return cfg


# ---------------------------------------------------------------- reference data
def load_reference() -> dict[str, pd.DataFrame]:
    return {
        "districts": pd.read_csv(REF_DIR / "districts.csv"),
        "crops": pd.read_csv(REF_DIR / "crops.csv"),
    }


# ---------------------------------------------------------------- data-quality log
class DQLog:
    """Collects one row per data-quality event.

    severity:
      reject  - row removed from silver and written to quarantine
      fix     - value corrected automatically (old and new value recorded)
      nullify - impossible value replaced with NULL, rest of row kept
      warn    - row kept, issue recorded for analysts
    """

    COLUMNS = ["run_id", "table_name", "record_id", "rule_id", "severity",
               "column_name", "bad_value", "new_value", "message", "logged_at"]

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.rows: list[dict] = []

    def add(self, table, record_id, rule_id, severity, column, bad_value, message, new_value=None):
        self.rows.append(dict(run_id=self.run_id, table_name=table, record_id=str(record_id),
                              rule_id=rule_id, severity=severity, column_name=column,
                              bad_value=None if pd.isna(bad_value) else str(bad_value),
                              new_value=None if new_value is None or pd.isna(new_value) else str(new_value),
                              message=message, logged_at=utc_now()))

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=self.COLUMNS)
