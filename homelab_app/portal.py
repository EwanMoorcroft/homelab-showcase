"""Private navigation and monitoring dashboard."""

from datetime import datetime, timedelta, timezone
import csv
import io
import os
from pathlib import Path
import sqlite3
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from monitoring.telemetry import energy_summary, recent_host
from monitoring.health_metadata import recovery_state

from .snapshot import Snapshot, parse_timestamp, reading_status


UI = Path(__file__).with_name("portal_ui")
app = FastAPI(title="Homeserver portal")
app.mount("/assets", StaticFiles(directory=UI), name="assets")
Period = Literal["1h", "24h", "7d", "30d", "12mo"]
View = Literal["timeline", "time-of-day"]
HOST_SIGNAL_MAX_AGE = timedelta(minutes=15)
POWER_MAX_AGE = timedelta(minutes=5)
RECOVERY_MAX_AGE = {
    "last_backup_at": timedelta(hours=36),
    "last_restore_test_at": timedelta(days=8),
}


def history_path():
    return Path(os.getenv("HOMELAB_HISTORY", "data/portal/telemetry.sqlite3"))


@app.get("/", include_in_schema=False)
def portal():
    return FileResponse(UI / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/api/overview")
def overview():
    now = datetime.now(timezone.utc)
    path = Path(os.getenv("HOMELAB_SNAPSHOT", "data/monitoring/status.json"))
    try:
        snapshot = Snapshot.read(path)
    except (OSError, ValidationError):
        snapshot = None
    try:
        history = recent_host(history_path(), now)
        history_available = True
    except (OSError, sqlite3.Error):
        history = []
        history_available = False
    try:
        recovery = recovery_state(Path(os.getenv("HOMELAB_RECOVERY", "data/portal/recovery.json")))
    except (OSError, ValueError):
        recovery = None
    recovery_available = isinstance(recovery, dict)
    if not recovery_available:
        recovery = {}
    recovery_stamps = {key: parse_timestamp(recovery.get(key)) for key in RECOVERY_MAX_AGE}
    last_host_stamp = parse_timestamp(history[-1]["sampled_at"]) if history else None
    return {
        "snapshot": snapshot,
        "current": snapshot.is_current() if snapshot else False,
        "history": history,
        "history_available": history_available,
        "host_signal_status": reading_status(last_host_stamp, now, HOST_SIGNAL_MAX_AGE),
        "synthetic": os.getenv("HOMELAB_SAMPLE_MODE") == "synthetic",
        "recovery_available": recovery_available,
        "recovery": {key: stamp.isoformat() if stamp else None for key, stamp in recovery_stamps.items()},
        "recovery_status": {
            key: (
                "invalid" if stamp is None and recovery.get(key) is not None
                else reading_status(stamp, now, RECOVERY_MAX_AGE[key])
            )
            for key, stamp in recovery_stamps.items()
        },
    }


@app.get("/api/energy")
def energy(
    period: Period = "24h",
    view: View = "timeline",
):
    now = datetime.now(timezone.utc)
    summary = energy_summary(history_path(), period, view, now)
    summary["latest_status"] = reading_status(parse_timestamp(summary["sampled_at"]), now, POWER_MAX_AGE)
    return summary


@app.get("/api/energy.csv")
def energy_csv(period: Period = "24h", view: View = "timeline"):
    data = energy(period, view)
    stream = io.StringIO(newline="")
    rows = csv.DictWriter(stream, ["label", "average_w", "low_w", "peak_w", "kwh", "observed_seconds"])
    rows.writeheader()
    rows.writerows(data["buckets"])
    return Response(
        stream.getvalue(), media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="cpu-energy-{period}-{view}.csv"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/network", include_in_schema=False)
def network_page():
    if os.getenv("HOMELAB_SAMPLE_MODE") == "synthetic" or not (UI / "network.html").exists():
        raise HTTPException(status_code=404)
    return FileResponse(UI / "network.html", headers={"Cache-Control": "no-store"})


@app.get("/api/network")
def network_data():
    if os.getenv("HOMELAB_SAMPLE_MODE") == "synthetic" or not (UI / "network.html").exists():
        raise HTTPException(status_code=404)
    from monitoring.network import read
    return read(Path(os.getenv("HOMELAB_NETWORK", "data/portal/network.sqlite3")))


@app.get("/maintenance", include_in_schema=False)
@app.get("/api/maintenance", include_in_schema=False)
def maintenance(request: Request):
    page = UI / "maintenance.html"
    if os.getenv("HOMELAB_SAMPLE_MODE") == "synthetic" or not page.is_file():
        raise HTTPException(status_code=404)
    headers = {"Cache-Control": "no-store"}
    if request.url.path == "/maintenance":
        return FileResponse(page, headers=headers)
    from monitoring.maintenance import read_report
    path = Path(os.getenv("HOMELAB_MAINTENANCE", "data/portal/maintenance.json"))
    return JSONResponse(read_report(path, datetime.now(timezone.utc)), headers=headers)


# The standalone synthetic showcase excludes this private module and script.
if (UI / 'workspace.js').is_file():
    from .workspace import router as workspace_router

    app.include_router(workspace_router)
