import json
from types import SimpleNamespace
from unittest.mock import Mock, call

from monitoring import check


def test_checks_standard_and_configured_loopback_paths(monkeypatch):
    monkeypatch.setattr(check.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="LISTEN"))
    preview = Mock()
    preview.getresponse.return_value.status = 200
    automation = Mock()
    automation.getresponse.return_value.status = 503
    connect = Mock(side_effect=[preview, automation])
    monkeypatch.setattr(check.http.client, "HTTPConnection", connect)

    alerts = check.check_services({
        "preview": 18080,
        "home-assistant": {"port": 8123, "path": "/"},
    })

    assert alerts == {"home-assistant": "critical: health check returned HTTP 503"}
    assert connect.call_args_list == [
        call("127.0.0.1", 18080, timeout=3),
        call("127.0.0.1", 8123, timeout=3),
    ]
    preview.request.assert_called_once_with("GET", "/healthz")
    automation.request.assert_called_once_with("GET", "/")
    preview.close.assert_called_once()
    automation.close.assert_called_once()


def test_missing_service_config_keeps_ssh_probe_and_records_alert(tmp_path, monkeypatch, capsys):
    services = tmp_path / "services.json"
    status = tmp_path / "status.json"
    status.write_text('{"alerts":null}')
    monkeypatch.setattr("sys.argv", ["check", "--status", str(status), "--services", str(services)])
    monkeypatch.setattr(check, "collect_metrics", lambda: {})
    monkeypatch.setattr(check, "host_alerts", lambda _: {})
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=""))
    check.main()
    assert set(json.loads(status.read_text())["alerts"]) == {"ssh", "services"}
    assert "ALERT services" in capsys.readouterr().out
    services.write_text("[]")
    check.main()
    assert "ALERT services" not in capsys.readouterr().out
    services.write_text("{}")
    check.main()
    assert set(json.loads(status.read_text())["alerts"]) == {"ssh"}
    assert "RECOVERED services" in capsys.readouterr().out


def test_bad_endpoint_does_not_stop_other_probes(monkeypatch):
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="LISTEN"))
    connection = Mock()
    connection.getresponse.return_value.status = 200
    connect = Mock(return_value=connection)
    monkeypatch.setattr(check.http.client, "HTTPConnection", connect)
    alerts = check.check_services({
        "bad-port": True, "bad-path": {"port": 80, "path": "/bad\npath"}, "ok": 8080,
    })
    assert set(alerts) == {"bad-port", "bad-path"}
    connect.assert_called_once_with("127.0.0.1", 8080, timeout=3)
