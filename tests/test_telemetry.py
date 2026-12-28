from datetime import datetime, timedelta, timezone
import csv
import io

from fastapi.testclient import TestClient
import pytest

from homelab_app.portal import app
from monitoring.telemetry import energy_summary, record_host, update_counter


COUNTER_RANGE = 262_143_328_850


def sample(db, stamp, tick, energy_uj, boot="boot-a"):
    return update_counter(db, boot, stamp, tick, energy_uj, COUNTER_RANGE)


def test_energy_rollup_splits_intervals_and_weights_by_duration(tmp_path):
    db = tmp_path / "telemetry.sqlite3"
    noon = datetime(2026, 12, 15, 12, tzinfo=timezone.utc).timestamp()
    assert sample(db, noon - 30, 100, 0) is None
    assert sample(db, noon + 30, 160, 600_000_000) == pytest.approx(10)
    assert sample(db, noon + 60, 190, 1_200_000_000) == pytest.approx(20)
    now = datetime.fromtimestamp(noon + 300, timezone.utc)

    result = energy_summary(db, "24h", "timeline", now)
    assert result["average_w"] == pytest.approx(1200 / 90)
    assert result["low_w"] == pytest.approx(10)
    assert result["peak_w"] == pytest.approx(20)
    assert result["kwh"] == pytest.approx(1200 / 3_600_000)
    observed = [bucket for bucket in result["buckets"] if bucket["observed_seconds"]]
    assert [(item["label"], item["observed_seconds"]) for item in observed] == [("11:00", 30), ("12:00", 60)]
    assert all(bucket["average_w"] is None for bucket in result["buckets"] if not bucket["observed_seconds"])

    hourly = energy_summary(db, "7d", "time-of-day", now)
    assert len(hourly["buckets"]) == 24
    assert hourly["buckets"][12]["average_w"] == pytest.approx(15)
    monthly = energy_summary(db, "12mo", "timeline", now)
    assert len(monthly["buckets"]) == 12
    assert monthly["buckets"][-1]["label"] == "Dec 2026"
    assert monthly["buckets"][-1]["kwh"] == pytest.approx(result["kwh"])
    recent = energy_summary(db, "1h", "timeline", now)
    assert len(recent["buckets"]) == 12
    assert [(b["label"], b["observed_seconds"]) for b in recent["buckets"] if b["observed_seconds"]] == [
        ("11:55", 30), ("12:00", 60),
    ]


def test_counter_wrap_and_gaps_do_not_make_false_peaks(tmp_path):
    db = tmp_path / "telemetry.sqlite3"
    first = datetime(2026, 12, 15, 12, tzinfo=timezone.utc).timestamp()
    assert sample(db, first, 1000, COUNTER_RANGE - 100_000_000) is None
    assert sample(db, first + 60, 1060, 200_000_000) == pytest.approx(5)
    assert sample(db, first + 120, 10, 50_000_000, boot="boot-b") is None
    assert sample(db, first + 600, 490, 500_000_000, boot="boot-b") is None
    assert sample(db, first + 30, 550, 600_000_000, boot="boot-b") is None
    assert sample(db, first + 50, 570, 700_000_000, boot="boot-b") is None
    now = datetime.fromtimestamp(first + 660, timezone.utc)
    summary = energy_summary(db, "24h", "timeline", now)
    assert summary["observed_seconds"] == 60
    assert summary["peak_w"] == 5


def test_portal_preserves_missing_energy_and_returns_host_history(tmp_path, monkeypatch):
    db = tmp_path / "telemetry.sqlite3"
    monkeypatch.setenv("HOMELAB_HISTORY", str(db))
    monkeypatch.setenv("HOMELAB_SNAPSHOT", str(tmp_path / "missing-snapshot"))
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record_host(db, stamp, {"disk_used_percent": 6, "memory_available_percent": 85, "cpu_pressure_percent": 0})

    with TestClient(app) as client:
        assert "Server overview" in client.get("/").text
        result = client.get("/api/overview").json()
        assert result["current"] is False
        assert result["history"][0]["disk_used"] == 6
        energy = client.get("/api/energy?period=30d&view=time-of-day").json()
        assert energy["latest_w"] is None
        assert energy["kwh"] is None
        assert energy["coverage"] == 0
        assert client.get("/api/energy?period=all").status_code == 422
        export = client.get("/api/energy.csv?period=1h")
        assert export.headers["content-disposition"] == 'attachment; filename="cpu-energy-1h-timeline.csv"'
        rows = list(csv.DictReader(io.StringIO(export.text)))
        assert len(rows) == 12
        assert rows[0]["average_w"] == ""
        assert rows[0]["observed_seconds"] == "0"


@pytest.mark.parametrize("stale_seconds", [0, -60])
def test_duplicate_or_late_counter_preserves_the_next_interval(tmp_path, stale_seconds):
    db = tmp_path / "telemetry.sqlite3"
    start = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    assert sample(db, start, 1000, 0) is None
    assert sample(db, start + 60, 1060, 600_000_000) == pytest.approx(10)
    assert sample(db, start + 60 + stale_seconds, 1060 + stale_seconds, 0) is None
    assert sample(db, start + 120, 1120, 1_200_000_000) == pytest.approx(10)


def test_invalid_counter_does_not_advance_baseline(tmp_path):
    db = tmp_path / "telemetry.sqlite3"
    start = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    assert sample(db, start, 1000, 0) is None
    with pytest.raises(ValueError):
        sample(db, start + 30, 1030, COUNTER_RANGE)
    with pytest.raises(ValueError):
        sample(db, float("inf"), 1030, 300_000_000)
    assert sample(db, start + 60, 1060, 600_000_000) == pytest.approx(10)


def test_summary_groups_days_at_utc_midnight(tmp_path):
    db = tmp_path / "telemetry.sqlite3"
    midnight = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert sample(db, midnight.timestamp() - 30, 1000, 0) is None
    assert sample(db, midnight.timestamp() + 30, 1060, 600_000_000) == pytest.approx(10)
    now = midnight + timedelta(minutes=5)
    local = now.astimezone(timezone(timedelta(hours=5, minutes=45)))
    utc_summary = energy_summary(db, "7d", "timeline", now)
    assert energy_summary(db, "7d", "timeline", local) == utc_summary
    observed = [(b["label"], b["observed_seconds"]) for b in utc_summary["buckets"] if b["observed_seconds"]]
    assert observed == [("01 Jan", 30), ("02 Jan", 30)]


def test_summary_clips_current_hour_to_the_requested_instant(tmp_path):
    db = tmp_path / "telemetry.sqlite3"
    midnight = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert sample(db, midnight.timestamp() - 30, 1000, 0) is None
    assert sample(db, midnight.timestamp() + 30, 1060, 600_000_000) == pytest.approx(10)

    now = midnight + timedelta(seconds=15)
    summary = energy_summary(db, "24h", "timeline", now)
    assert summary["observed_seconds"] == 45
    assert summary["kwh"] == pytest.approx(450 / 3_600_000)
    assert summary["buckets"][-1]["observed_seconds"] == 15
