from html import escape
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from .snapshot import Snapshot

app = FastAPI(title="Homeserver")

METRICS = (
    ("Root disk used", "disk_used_percent", "%"),
    ("Root disk free", "disk_free_gib", " GiB"),
    ("Inodes used", "inodes_used_percent", "%"),
    ("Memory available", "memory_available_percent", "%"),
    ("CPU pressure", "cpu_pressure_percent", "%"),
    ("Memory pressure", "memory_pressure_percent", "%"),
    ("I/O pressure", "io_pressure_percent", "%"),
)


def latest_snapshot():
    path = Path(os.getenv("HOMELAB_SNAPSHOT", "data/monitoring/status.json"))
    try:
        snapshot = Snapshot.read(path)
    except (OSError, ValidationError) as error:
        raise HTTPException(503, "No valid monitoring sample is available.") from error
    if not snapshot.is_current():
        raise HTTPException(503, "The monitoring sample is out of date.")
    return snapshot


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/api/v1/status", response_model=Snapshot)
def status():
    return latest_snapshot()


@app.get("/", response_class=HTMLResponse)
def dashboard():
    try:
        sample = latest_snapshot()
    except HTTPException as error:
        return page(f"<p>{escape(error.detail)}</p>", error.status_code)

    rows = "".join(
        f"<tr><th scope='row'>{title}</th><td>{getattr(sample.metrics, field):.2f}{unit}</td></tr>"
        for title, field, unit in METRICS
    )
    alerts = "".join(
        f"<li>{escape(name)} &middot; {escape(detail)}</li>"
        for name, detail in sorted(sample.alerts.items())
    )
    alerts = f"<ul>{alerts}</ul>" if alerts else "<p>No active alerts.</p>"
    stamp = sample.collected_at.strftime("%d %b %Y, %H:%M %Z")
    return page(
        f"<p>Sampled {escape(stamp)}</p>{alerts}<table><tbody>{rows}</tbody></table>"
        "<footer><a href='/api/v1/status'>Status JSON</a> &middot; <a href='/docs'>API docs</a></footer>"
    )


def page(content, status_code=200):
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Homeserver status</title>
<style>
  :root {{ font: 1rem/1.55 system-ui, sans-serif; color: #e6f0ee; background: #122022; }}
  main {{ max-width: 40rem; margin: 3rem auto; padding: 0 1.25rem; }}
  h1 {{ margin-bottom: .4rem; letter-spacing: -.035em; }}
  table {{ width: 100%; border-collapse: collapse; margin-block: 1.5rem; }}
  td, th {{ border-bottom: 1px solid #3e5555; padding: .65rem .25rem; text-align: left; }}
  td {{ text-align: right; font-variant-numeric: tabular-nums; }}
  th {{ font-weight: 500; }}
  a {{ color: #8be0cd; }}
</style>
<main><h1>Homeserver status</h1>{content}</main></html>""", status_code=status_code)
