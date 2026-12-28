# Homeserver monitoring dashboard

A low-overhead monitoring and navigation dashboard for a personal Linux server. It stores resource history, turns cumulative CPU energy counters into measured power and energy, and keeps administration services private.

| Layer | Implementation |
| --- | --- |
| Collection | systemd scheduling, host health probes and minute-scale Intel RAPL samples |
| Storage | SQLite transactions, raw intervals, and UTC hourly energy rollups |
| Web | FastAPI, accessible charts with range controls, and a mobile layout |
| Operations | Loopback services, bounded resources, health checks, and an encrypted restore drill |

```mermaid
flowchart LR
    A[Linux resource checks] --> D[(SQLite)]
    B[Intel CPU package counter] --> C[Interval validation and aggregation]
    C --> D
    D --> E[FastAPI dashboard]
    E --> F[Private client]
```

Energy totals sum measured counter deltas. Average power is weighted by observed duration. The charts keep gaps visible and report sample coverage. Peak and low values refer to sampled interval averages, while CPU package readings describe a narrower scope than an outlet meter.

![Synthetic dashboard showing resource cards, a one-hour CPU package power chart and the start of the resource history chart.](assets/synthetic-dashboard.png)

All readings in the screenshot are generated. CPU package energy covers the processor package. Measuring total power at the outlet requires a separate meter.

## Run the demo

Use Python 3.12 and uv in the exported directory. The seed command creates 24 hours of fictional data in a new `demo-data/` directory; it does not read hardware or live telemetry. Start with a fresh export each time, or remove that generated directory before re-seeding. All displayed values are examples.

```sh
uv sync --locked
uv run python -m demo.seed
HOMELAB_SAMPLE_MODE=synthetic HOMELAB_SNAPSHOT=demo-data/status.json HOMELAB_HISTORY=demo-data/telemetry.sqlite3 \
  uv run uvicorn homelab_app.portal:app --host 127.0.0.1 --port 8088
```

Open [the demo](http://localhost:8088/) and check the Synthetic demo label, then use the period and time-of-day selectors. Stop the server with Ctrl+C. The example service shortcuts point to local ports and may not lead to running services. Run `uv run python -m pytest -q` to verify counter wrapping, missing samples, time-bucket aggregation and API behavior.
