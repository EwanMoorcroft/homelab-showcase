from datetime import datetime, timedelta, timezone
import json

from fastapi.testclient import TestClient
import pytest

from homelab_app.api import app


@pytest.fixture
def sample(tmp_path, monkeypatch):
    path = tmp_path / "status.json"
    monkeypatch.setenv("HOMELAB_SNAPSHOT", str(path))
    sample = {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "metrics": {
            "disk_used_percent": 35,
            "disk_free_gib": 65.0,
            "inodes_used_percent": 1,
            "memory_available_percent": 90,
            "cpu_pressure_percent": 0,
            "memory_pressure_percent": 0,
            "io_pressure_percent": 0,
        },
        "alerts": {"<service>": "critical: <offline>"},
    }
    return path, sample


def test_latest_snapshot_and_dashboard(sample):
    path, payload = sample
    path.write_text(json.dumps(payload))
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        result = client.get("/api/v1/status")
        assert result.status_code == 200
        assert result.json()["metrics"]["disk_free_gib"] == 65.0
        page = client.get("/")
        assert page.status_code == 200
        assert "&lt;service&gt;" in page.text
        assert "<offline>" not in page.text


def test_unavailable_and_stale_snapshots(sample):
    path, payload = sample
    with TestClient(app) as client:
        assert client.get("/api/v1/status").status_code == 503
        payload["collected_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        path.write_text(json.dumps(payload))
        assert client.get("/").status_code == 503
        assert client.get("/healthz").status_code == 200


def test_rejects_out_of_range_metrics(sample):
    path, payload = sample
    payload["metrics"]["disk_used_percent"] = 150
    path.write_text(json.dumps(payload))
    with TestClient(app) as client:
        assert client.get("/api/v1/status").status_code == 503
