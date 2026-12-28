"""Generate clearly synthetic metrics for the standalone public demo."""

from datetime import datetime, timedelta, timezone
from math import sin
from pathlib import Path
import json

from monitoring.telemetry import record_host, update_counter


def main():
    directory = Path("demo-data")
    directory.mkdir(mode=0o700)
    db = directory / "telemetry.sqlite3"
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = now - timedelta(hours=24)
    counter_range = 262_143_328_850
    energy_uj = 0
    for minute in range(24 * 60 + 1):
        stamp = start + timedelta(minutes=minute)
        interval_power = 6 + 2 * sin(minute / 180) + (5 if 480 < minute < 540 else 0)
        energy_uj = (energy_uj + int(interval_power * 60_000_000)) % counter_range
        update_counter(db, "synthetic-demo", stamp.timestamp(), minute * 60, energy_uj, counter_range)
        if minute % 5 == 0:
            metrics = {
                "disk_used_percent": 35.0,
                "disk_free_gib": 65.0,
                "inodes_used_percent": 1.1,
                "memory_available_percent": round(74 + 12 * sin(minute / 260), 2),
                "cpu_pressure_percent": round(max(0, 2.2 * sin(minute / 140)), 2),
                "memory_pressure_percent": 0.0,
                "io_pressure_percent": 0.0,
            }
            record_host(db, stamp.isoformat(timespec="seconds"), metrics)
    status = {"collected_at": now.isoformat(timespec="seconds"), "metrics": metrics, "alerts": {}}
    (directory / "status.json").write_text(json.dumps(status) + "\n")
    print("Synthetic demonstration data created in demo-data/.")


if __name__ == "__main__":
    main()
