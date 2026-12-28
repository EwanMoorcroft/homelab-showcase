"""Read local hardware signals and check collection and recovery freshness."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3

from .telemetry import last_energy_interval


def host_signals(hwmon=Path("/sys/class/hwmon"), uptime=Path("/proc/uptime")):
    temperature = None
    for device in sorted(hwmon.glob("hwmon*")):
        try:
            if (device / "name").read_text().strip() != "coretemp":
                continue
            for label in device.glob("temp*_label"):
                if label.read_text().strip() == "Package id 0":
                    reading = label.with_name(label.name.replace("_label", "_input"))
                    temperature = float(reading.read_text()) / 1000
                    break
        except (OSError, ValueError):
            continue
    return {"temperature_c": temperature, "uptime_seconds": float(uptime.read_text().split()[0])}


def recovery_state(path):
    if not path.is_file():
        return {}
    state = json.loads(path.read_text())
    if not isinstance(state, dict):
        raise ValueError("Expected a recovery status object")
    return state


def recent(value, now, maximum):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return False
    if not isinstance(value, datetime) or value.tzinfo is None:
        return False
    return -timedelta(minutes=1) <= now - value <= maximum


def freshness_alerts(history, recovery_path, now):
    alerts = {}
    try:
        interval = last_energy_interval(history)
    except (OSError, sqlite3.Error, ValueError, OverflowError, TypeError):
        interval = None
    if not recent(interval, now, timedelta(minutes=5)):
        alerts["energy"] = "warning: no recent CPU package energy interval"
    try:
        recovery = recovery_state(recovery_path)
    except (OSError, ValueError):
        recovery = {}
    for name, field, maximum in (
        ("checkpoint", "last_backup_at", timedelta(hours=36)),
        ("restore-test", "last_restore_test_at", timedelta(days=8)),
    ):
        if not recent(recovery.get(field), now, maximum):
            alerts[name] = "warning: no recent successful run"
    return alerts
