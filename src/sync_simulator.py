"""Step 2 - Simulate offline capture and later synchronisation of market prices.

This reproduces, in plain Python, the design on page 3 of the diagrams:

  ON THE PHONE (KoboCollect)
    1. the officer records a price while offline
    2. the phone stamps it with a UUID and a capture time and puts it in an OUTBOX
    3. every day the phone checks for network; connectivity differs by district
    4. when online it sends the outbox in batches of at most 50 records

  ON THE SERVER (Azure Function, simulated)
    5. for every record it looks up the UUID in a REGISTER (SQLite table)
       - UUID already there  -> duplicate: acknowledge again but do not store
       - UUID is new         -> store it in bronze and add it to the register
    6. returns an acknowledgement (ack)

  THINGS THAT GO WRONG ON PURPOSE
    - network failure: the upload never arrives -> records stay pending, retried later
    - lost ack: the server stored the batch but the phone never heard back
      -> the phone sends the same records again -> the server must not store them twice

Result: every record is delivered at least once, but stored exactly once.

Outputs
    lake/bronze/market_prices_sync/ingest_date=.../batch_XXXXX.json   one file per accepted batch
    lake/bronze/_sync_register.sqlite                                  UUID register
    lake/bronze/_sync_stats.csv                                        delivery statistics by district
"""
from __future__ import annotations

import json
import random
import sqlite3
import sys
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import RAW_DIR, get_logger, lake_paths  # noqa: E402

log = get_logger("sync")

MARKET_FILE = RAW_DIR / "market_submissions/market_prices_field_officers.csv"

# Probability that a device in each district finds a usable connection on a given day.
# Assumed values reflecting rural vs. peri-urban coverage; documented as assumptions.
CONNECTIVITY = {"D001": 0.60, "D002": 0.55, "D003": 0.45, "D004": 0.30, "D005": 0.90}
DEFAULT_CONNECTIVITY = 0.50
BATCH_SIZE = 50
P_NETWORK_FAIL = 0.07      # upload lost in transit
P_ACK_LOST = 0.08          # stored on server, but acknowledgement lost


# ---------------------------------------------------------------- server side
class SyncServer:
    """Simulated sync API with an idempotency register."""

    def __init__(self, bronze: Path):
        self.bronze = bronze
        self.db = sqlite3.connect(bronze / "_sync_register.sqlite")
        self.db.execute("""CREATE TABLE IF NOT EXISTS received (
                               submission_uuid TEXT PRIMARY KEY,
                               device_id TEXT, batch_id TEXT, received_at TEXT)""")
        self.batch_no = self.db.execute("SELECT COUNT(DISTINCT batch_id) FROM received").fetchone()[0]
        self.duplicates = 0

    def receive(self, device_id: str, records: list[dict], received_at: datetime) -> int:
        """Store new records, ignore ones already received. Returns number stored."""
        new = []
        for r in records:
            seen = self.db.execute("SELECT 1 FROM received WHERE submission_uuid=?",
                                   (r["submission_uuid"],)).fetchone()
            if seen:
                self.duplicates += 1
            else:
                new.append(dict(r, received_at=received_at.isoformat(timespec="seconds")))
        if new:
            self.batch_no += 1
            batch_id = f"batch_{self.batch_no:05d}"
            folder = self.bronze / "market_prices_sync" / f"ingest_date={received_at.date().isoformat()}"
            folder.mkdir(parents=True, exist_ok=True)
            envelope = {"batch_id": batch_id, "device_id": device_id,
                        "received_at": received_at.isoformat(timespec="seconds"),
                        "record_count": len(new), "records": new}
            with open(folder / f"{batch_id}.json", "w", encoding="utf-8") as f:
                json.dump(envelope, f, indent=1)
            self.db.executemany("INSERT INTO received VALUES (?,?,?,?)",
                                [(r["submission_uuid"], device_id, batch_id, r["received_at"]) for r in new])
            self.db.commit()
        return len(new)

    def close(self):
        self.db.close()


# ---------------------------------------------------------------- device side
def capture_on_devices(rng: random.Random) -> dict[str, list[dict]]:
    """Turn mobile-form rows into records sitting in each device's outbox."""
    mp = pd.read_csv(MARKET_FILE, dtype=str, keep_default_na=False)
    mobile = mp[mp["submission_channel"] == "Mobile form"].sort_values("market_price_id")
    # capture day = price date; if the typed date is invalid, use the officer's previous record date
    day = pd.to_datetime(mobile["price_date"], errors="coerce").ffill().bfill()
    outboxes: dict[str, list[dict]] = defaultdict(list)
    for (_, row), d in zip(mobile.iterrows(), day):
        device = f"TAB-{row['district_id']}-{row['submitted_by'].split()[-1]}"
        captured = d.to_pydatetime() + timedelta(hours=rng.randint(7, 17), minutes=rng.randint(0, 59))
        rec = row.to_dict()
        rec.update(submission_uuid=str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                   device_id=device, captured_at=captured.isoformat(timespec="seconds"))
        outboxes[device].append(rec)
    return outboxes


def simulate(lake_dir: Path | None = None, seed: int = 42, replay: bool = False) -> pd.DataFrame:
    """Run the day-by-day simulation. replay=True re-sends every record (e.g. a
    phone restored from backup) to prove the server stores nothing twice."""
    z = lake_paths(lake_dir)
    rng = random.Random(seed)
    outboxes = capture_on_devices(rng)
    server = SyncServer(z["bronze"])
    stats = defaultdict(lambda: defaultdict(float))
    delays = defaultdict(list)

    pending = {d: list(recs) for d, recs in outboxes.items()}
    total = sum(len(v) for v in pending.values())
    for dev, recs in pending.items():
        stats[dev[4:8]]["captured"] += len(recs)

    day = date(2025, 1, 1)
    last_day = date(2026, 6, 30)
    while any(pending.values()) and day <= last_day:
        for dev, outbox in pending.items():
            district = dev[4:8]
            ready = [r for r in outbox if r["captured_at"][:10] <= day.isoformat()]
            if not ready:
                continue
            if rng.random() > CONNECTIVITY.get(district, DEFAULT_CONNECTIVITY):
                continue                                    # no signal today
            for i in range(0, len(ready), BATCH_SIZE):
                batch = ready[i:i + BATCH_SIZE]
                stats[district]["upload_attempts"] += 1
                when = datetime.combine(day, datetime.min.time()) + timedelta(hours=18, minutes=rng.randint(0, 59))
                if rng.random() < P_NETWORK_FAIL:
                    stats[district]["network_failures"] += 1
                    break                                   # give up until next connection
                server.receive(dev, batch, when)            # server stores what is new
                if rng.random() < P_ACK_LOST:
                    stats[district]["acks_lost"] += 1
                    continue                                # phone keeps them pending -> resent later
                ids = {r["submission_uuid"] for r in batch}
                for r in batch:
                    delays[district].append((day - date.fromisoformat(r["captured_at"][:10])).days)
                outbox[:] = [r for r in outbox if r["submission_uuid"] not in ids]
        day += timedelta(days=1)

    if replay:
        log.info("replay: re-sending all %d records from a restored phone", total)
        for dev, recs in outboxes.items():
            server.receive(dev, recs, datetime(2026, 7, 1, 9, 0))

    stored = server.db.execute("SELECT COUNT(*) FROM received").fetchone()[0]
    rows = []
    for district in sorted(stats):
        s, d = stats[district], delays[district]
        rows.append(dict(district_id=district, records_captured=int(s["captured"]),
                         upload_attempts=int(s["upload_attempts"]),
                         network_failures=int(s["network_failures"]), acks_lost=int(s["acks_lost"]),
                         avg_sync_delay_days=round(sum(d) / len(d), 2) if d else None,
                         max_sync_delay_days=max(d) if d else None))
    result = pd.DataFrame(rows)
    result.attrs.update(total_captured=total, duplicates_rejected=server.duplicates, stored=stored,
                        still_pending=sum(len(v) for v in pending.values()))
    result.to_csv(z["bronze"] / "_sync_stats.csv", index=False)
    log.info("sync    captured=%d stored=%d duplicates_rejected=%d still_pending=%d",
             total, stored, server.duplicates, result.attrs["still_pending"])
    server.close()
    return result


if __name__ == "__main__":
    replay = "--replay" in sys.argv
    print(simulate(replay=replay).to_string(index=False))
