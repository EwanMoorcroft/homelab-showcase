#!/usr/bin/env python3
"""Collect local host health and record alert transitions in the journal."""

import argparse
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def collect_metrics():
    disk = shutil.disk_usage("/")
    stats = os.statvfs("/")
    memory = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        name, values = line.split(":", 1)
        if name in {"MemAvailable", "MemTotal"}:
            memory[name] = int(values.split()[0])

    def pressure(resource, scope):
        for line in Path(f"/proc/pressure/{resource}").read_text().splitlines():
            name, _, average, *_ = line.split()
            if name == scope:
                return float(average.removeprefix("avg60="))
        raise ValueError(f"Missing {scope} pressure counter for {resource}")

    return {
        "disk_used_percent": round(100 * disk.used / (disk.used + disk.free), 2),
        "disk_free_gib": round(disk.free / 1024**3, 2),
        "inodes_used_percent": round(100 * (stats.f_files - stats.f_favail) / stats.f_files, 2),
        "memory_available_percent": round(100 * memory["MemAvailable"] / memory["MemTotal"], 2),
        "cpu_pressure_percent": pressure("cpu", "some"),
        "memory_pressure_percent": pressure("memory", "full"),
        "io_pressure_percent": pressure("io", "full"),
    }


def host_alerts(metrics):
    levels = {
        "disk_used_percent": (85, 95),
        "inodes_used_percent": (85, 95),
        "cpu_pressure_percent": (30, 60),
        "memory_pressure_percent": (2, 10),
        "io_pressure_percent": (5, 20),
    }
    alerts = {}
    for key, (warning, critical) in levels.items():
        if metrics[key] >= warning:
            level = "critical" if metrics[key] >= critical else "warning"
            alerts[key] = f"{level}: {metrics[key]:.2f}%"
    available = metrics["memory_available_percent"]
    if available <= 10:
        level = "critical" if available <= 5 else "warning"
        alerts["memory_available_percent"] = f"{level}: {available:.2f}% available"
    return alerts


def check_services(endpoints):
    listener = subprocess.run(
        ["ss", "-H", "-ltn", "sport", "=", ":22"],
        check=True,
        capture_output=True,
        text=True,
        timeout=3,
    )
    alerts = {} if listener.stdout.strip() else {"ssh": "critical: TCP port 22 is closed"}
    for name, endpoint in endpoints.items():
        port, path = endpoint, "/healthz"
        if isinstance(endpoint, dict):
            port = endpoint.get("port")
            path = endpoint.get("path", path)
        if type(port) is not int or not 1 <= port <= 65535:
            alerts[name] = "critical: invalid health port"
            continue
        if (
            not isinstance(path, str) or not path.startswith("/") or path.startswith("//")
            or not path.isascii() or not path.isprintable() or " " in path
        ):
            alerts[name] = "critical: invalid health path"
            continue
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("GET", path)
            status = connection.getresponse().status
            if status != 200:
                alerts[name] = f"critical: health check returned HTTP {status}"
        except (OSError, http.client.HTTPException):
            alerts[name] = "critical: loopback health check failed"
        finally:
            connection.close()
    return alerts


def write_status(path, status):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(status, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            # The local dashboard mounts this non-sensitive snapshot read-only.
            temporary.chmod(0o644)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--services", type=Path)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--track-recovery", type=Path)
    parser.add_argument("--maintenance", type=Path)
    parser.add_argument("--security-watch", type=Path)
    parser.add_argument("--energy-export", type=Path)
    args = parser.parse_args()
    if args.history is None and (args.energy_export is not None or args.track_recovery is not None):
        parser.error("--history is required for the energy export and recovery checks")

    services = {}
    metrics = collect_metrics()
    alerts = host_alerts(metrics)
    if args.services:
        try:
            config = json.loads(args.services.read_text())
            if not isinstance(config, dict):
                raise ValueError("Expected a service map")
            services = config
        except (OSError, ValueError):
            alerts["services"] = "critical: cannot read service configuration"
    alerts |= check_services(services)
    now = datetime.now(timezone.utc)
    if args.security_watch is not None:
        from monitoring.security_watch import health_alerts
        alerts |= health_alerts(args.security_watch, now)
    if args.maintenance is not None:
        from monitoring.maintenance import read_report
        alerts.update((k, v) for k, v in read_report(args.maintenance, now)["alerts"].items()
                      if k.startswith("maintenance"))
    if args.track_recovery is not None:
        from monitoring.health_metadata import freshness_alerts
        alerts |= freshness_alerts(args.history, args.track_recovery, now)
    try:
        previous = json.loads(args.status.read_text())["alerts"]
        if not isinstance(previous, dict) or not all(isinstance(v, str) for v in previous.values()):
            previous = {}
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        previous = {}
    for key, detail in alerts.items():
        level = detail.split(":", 1)[0]
        if not previous.get(key, "").startswith(f"{level}:"):
            priority = 3 if level == "critical" else 4
            print(f"<{priority}>ALERT {key}: {detail}", flush=True)
    for key in previous.keys() - alerts.keys():
        print(f"<5>RECOVERED {key}", flush=True)
    stamp = now.isoformat(timespec="seconds")
    write_status(args.status, {
        "collected_at": stamp,
        "metrics": metrics,
        "alerts": alerts,
    })
    if args.history is not None:
        from monitoring.health_metadata import host_signals
        from monitoring.telemetry import export_power_hours, record_host
        record_host(args.history, stamp, metrics, signals=host_signals())
        if args.energy_export is not None:
            write_status(args.energy_export, export_power_hours(args.history, now))


if __name__ == "__main__":
    main()
