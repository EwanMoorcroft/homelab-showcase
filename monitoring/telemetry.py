"""Persist resource snapshots and measured energy intervals in SQLite."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS host_samples (
    sampled_at TEXT PRIMARY KEY,
    disk_used REAL NOT NULL,
    memory_available REAL NOT NULL,
    cpu_pressure REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS host_signals (
    sampled_at TEXT PRIMARY KEY,
    temperature_c REAL,
    uptime_seconds REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS power_counter (
    source TEXT PRIMARY KEY,
    boot_id TEXT NOT NULL,
    sampled_at REAL NOT NULL,
    monotonic REAL NOT NULL,
    energy_uj INTEGER NOT NULL,
    range_uj INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS power_intervals (
    source TEXT NOT NULL,
    ended_at REAL NOT NULL,
    started_at REAL NOT NULL,
    joules REAL NOT NULL,
    watts REAL NOT NULL,
    PRIMARY KEY (source, ended_at)
);
CREATE TABLE IF NOT EXISTS power_hours (
    source TEXT NOT NULL,
    hour INTEGER NOT NULL,
    joules REAL NOT NULL,
    seconds REAL NOT NULL,
    low_w REAL NOT NULL,
    peak_w REAL NOT NULL,
    PRIMARY KEY (source, hour)
);
"""

SOURCE = "cpu-package"


@contextmanager
def writer(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        with conn:
            yield conn


def reader(path):
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def record_host(path, stamp, metrics, *, signals=None):
    with writer(path) as conn:
        conn.execute(
            "INSERT INTO host_samples VALUES (?, ?, ?, ?) ON CONFLICT(sampled_at) DO NOTHING",
            (stamp, metrics["disk_used_percent"], metrics["memory_available_percent"], metrics["cpu_pressure_percent"]),
        )
        if signals is not None:
            conn.execute(
                "INSERT INTO host_signals VALUES (?, ?, ?) ON CONFLICT(sampled_at) DO NOTHING",
                (stamp, signals["temperature_c"], signals["uptime_seconds"]),
            )


def recent_host(path, now):
    if not path.is_file():
        return []
    cutoff = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    with reader(path) as conn:
        has_signals = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'host_signals'").fetchone()
        if has_signals:
            return [dict(row) for row in conn.execute(
                """SELECT host_samples.*, host_signals.temperature_c, host_signals.uptime_seconds
                   FROM host_samples LEFT JOIN host_signals USING(sampled_at)
                   WHERE sampled_at >= ? ORDER BY sampled_at""", (cutoff,),
            )]
        return [dict(row) for row in conn.execute(
            "SELECT * FROM host_samples WHERE sampled_at >= ? ORDER BY sampled_at", (cutoff,),
        )]


def last_energy_interval(path):
    if not path.is_file():
        return None
    with reader(path) as conn:
        observed = conn.execute(
            "SELECT max(ended_at) FROM power_intervals WHERE source = ?", (SOURCE,),
        ).fetchone()[0]
    return datetime.fromtimestamp(observed, timezone.utc) if observed is not None else None


def export_power_hours(path, now, *, days=30):
    cutoff = int((now - timedelta(days=days)).timestamp() // 3600) * 3600
    with reader(path) as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT * FROM power_hours WHERE hour >= ? ORDER BY hour, source", (cutoff,),
        )]
    return {"version": 1, "rows": rows}


def split_interval(start, stop, width):
    while start < stop:
        bucket = int(start // width) * width
        boundary = min(stop, bucket + width)
        yield bucket, boundary - start
        start = boundary


def update_counter(path, boot_id, timestamp, monotonic, energy_uj, range_uj):
    """Store one CPU package counter reading and return the interval's watts, if valid."""
    if not (isfinite(timestamp) and isfinite(monotonic)):
        raise ValueError("CPU package counter timestamps must be finite")
    if not 0 <= energy_uj < range_uj:
        raise ValueError("CPU package counter is outside its advertised range")
    with writer(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            """SELECT boot_id, sampled_at, monotonic, energy_uj, range_uj
               FROM power_counter WHERE source = ?""", (SOURCE,),
        ).fetchone()
        if previous is not None and boot_id == previous[0] and monotonic <= previous[2]:
            # Replayed or out-of-order readings must leave the baseline alone.
            return None
        conn.execute(
            """INSERT INTO power_counter VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(source) DO UPDATE SET boot_id=excluded.boot_id,
               sampled_at=excluded.sampled_at, monotonic=excluded.monotonic,
               energy_uj=excluded.energy_uj, range_uj=excluded.range_uj""",
            (SOURCE, boot_id, timestamp, monotonic, energy_uj, range_uj),
        )
        if previous is None:
            return None
        old_boot, started, old_monotonic, old_energy, old_range = previous
        elapsed = monotonic - old_monotonic
        seconds = timestamp - started
        if (
            boot_id != old_boot or range_uj != old_range or not 0 < elapsed <= 150
            or seconds <= 0 or abs(seconds - elapsed) > 2
        ):
            return None
        joules = ((energy_uj - old_energy) % range_uj) / 1_000_000
        if joules / elapsed > 250:
            # A reset or discontinuity can resemble a counter wrap.
            return None
        last_end = conn.execute(
            "SELECT max(ended_at) FROM power_intervals WHERE source = ?", (SOURCE,),
        ).fetchone()[0]
        if last_end is not None and started < last_end:
            # A backward wall-clock adjustment must not count previously covered time twice.
            return None
        watts = joules / seconds
        inserted = conn.execute(
            """INSERT INTO power_intervals VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(source, ended_at) DO NOTHING""",
            (SOURCE, timestamp, started, joules, watts),
        )
        if not inserted.rowcount:
            return None
        # A sample crossing an hour boundary contributes proportionally to both hours.
        for hour, duration in split_interval(started, timestamp, 3600):
            conn.execute(
                """INSERT INTO power_hours VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, hour) DO UPDATE SET
                     joules=joules+excluded.joules, seconds=seconds+excluded.seconds,
                     low_w=min(low_w, excluded.low_w), peak_w=max(peak_w, excluded.peak_w)""",
                (SOURCE, hour, watts * duration, duration, watts, watts),
            )
        return watts


def range_start(period, now):
    if period == "1h":
        return now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0) - timedelta(minutes=55)
    if period == "24h":
        return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
    if period in {"7d", "30d"}:
        return now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=int(period[:-1]) - 1)
    month = now.year * 12 + now.month - 12
    return datetime(month // 12, month % 12 + 1, 1, tzinfo=timezone.utc)


def bucket_name(period, view, hour):
    if view == "time-of-day" or period == "24h":
        return hour.strftime("%H:00")
    if period == "1h":
        return hour.strftime("%H:%M")
    if period == "12mo":
        return hour.strftime("%b %Y")
    return hour.strftime("%d %b")


def aggregate(rows):
    joules = sum(row["joules"] for row in rows)
    seconds = sum(row["seconds"] for row in rows)
    return {
        "average_w": joules / seconds if seconds else None,
        "low_w": min((row["low_w"] for row in rows), default=None),
        "peak_w": max((row["peak_w"] for row in rows), default=None),
        "kwh": joules / 3_600_000 if seconds else None,
        "observed_seconds": seconds,
    }


def interval_buckets(conn, start, stop, width):
    for row in conn.execute(
        "SELECT * FROM power_intervals WHERE source=? AND ended_at>? AND started_at<? ORDER BY ended_at",
        (SOURCE, start, stop),
    ):
        begin = max(start, row["started_at"])
        end = min(stop, row["ended_at"])
        watts = row["watts"]
        for timestamp, seconds in split_interval(begin, end, width):
            yield {"hour": timestamp, "joules": watts * seconds, "seconds": seconds, "low_w": watts, "peak_w": watts}


def energy_summary(path: Path, period, view, now):
    if now.utcoffset() is None:
        raise ValueError("Energy summary requires a timezone-aware timestamp")
    now = now.astimezone(timezone.utc)
    start = range_start(period, now)
    rows = []
    latest = None
    counter_sample = None
    if path.is_file():
        with reader(path) as conn:
            conn.execute("BEGIN")
            if period == "1h":
                rows = list(interval_buckets(conn, start.timestamp(), now.timestamp(), 300))
            else:
                # Use raw intervals to clip the current hour at the requested time.
                hour = now.replace(minute=0, second=0, microsecond=0).timestamp()
                rows = conn.execute(
                    "SELECT * FROM power_hours WHERE source = ? AND hour >= ? AND hour < ? ORDER BY hour",
                    (SOURCE, start.timestamp(), hour),
                ).fetchall()
                rows.extend(interval_buckets(conn, hour, now.timestamp(), 3600))
            latest = conn.execute(
                "SELECT ended_at, watts FROM power_intervals WHERE source = ? ORDER BY ended_at DESC LIMIT 1",
                (SOURCE,),
            ).fetchone()
            counter_sample = conn.execute(
                "SELECT sampled_at FROM power_counter WHERE source = ?", (SOURCE,),
            ).fetchone()

    groups = {}
    if view == "time-of-day":
        groups = {f"{hour:02d}:00": [] for hour in range(24)}
    else:
        cursor = start
        while cursor <= now:
            groups.setdefault(bucket_name(period, view, cursor), [])
            cursor += timedelta(minutes=5) if period == "1h" else timedelta(hours=1)
    for row in rows:
        key = bucket_name(period, view, datetime.fromtimestamp(row["hour"], timezone.utc))
        groups[key].append(row)

    summary = aggregate(rows)
    span = (now - start).total_seconds()
    return {
        "source": SOURCE,
        "sampled_at": datetime.fromtimestamp(latest["ended_at"], timezone.utc).isoformat() if latest else None,
        "latest_w": latest["watts"] if latest else None,
        "last_counter_at": datetime.fromtimestamp(counter_sample["sampled_at"], timezone.utc).isoformat() if counter_sample else None,
        "coverage": min(1, summary["observed_seconds"] / span) if span > 0 else 0,
        **summary,
        "buckets": [{"label": label, **aggregate(bucket)} for label, bucket in groups.items()],
    }
