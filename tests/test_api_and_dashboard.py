"""Integration tests for Flask backend API endpoints and live dashboard HTML."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from python.app import create_app
from python.config import load_config
from python.database import SpectraSafeDatabase
from python.ml_engine import SpectraSafeMLEngine
from python.mqtt_receiver import SpectraSafeMessageProcessor


def _create_test_client(tmp_path: Path, trained_model_path: Path):
    db_path = tmp_path / "api.db"
    cfg = load_config()
    app = create_app(db_path=db_path, model_path=trained_model_path, config=cfg)
    app.config["TESTING"] = True
    return app.test_client(), SpectraSafeDatabase(db_path), trained_model_path


def test_dashboard_and_empty_api_responses(tmp_path: Path, trained_model_path: Path):
    client, _, _ = _create_test_client(tmp_path, trained_model_path)

    home_res = client.get("/")
    assert home_res.status_code == 200
    assert "no-store" in home_res.headers.get("Cache-Control", "")
    html = home_res.get_data(as_text=True)
    assert "SpectraSafe" in html

    fav_res = client.get("/favicon.ico")
    assert fav_res.status_code in (200, 204)
    assert "Live Sensor Readings" in html
    assert 'class="disclaimer-bar"' not in html
    assert 'id="prediction-card"' not in html
    assert 'id="latest-validation-badge"' not in html
    assert 'id="api-error-banner"' in html
    assert 'id="refresh-btn"' in html
    assert 'id="auto-poll-btn"' in html
    assert 'id="clear-filters-btn"' in html
    assert 'id="last-refreshed-time"' not in html
    assert 'id="overview-latest-time"' not in html
    assert 'id="stats-heading"' not in html
    assert 'id="sys-status-heading"' not in html

    css_res = client.get("/static/css/styles.css")
    assert css_res.status_code == 200
    assert b"--amber" in css_res.data

    js_res = client.get("/static/js/dashboard.js")
    assert js_res.status_code == 200
    assert b"/api/latest-scan" in js_res.data
    assert b"POLL_INTERVAL_MS = 1000" in js_res.data
    assert b"Auto: 1s ON" in home_res.data
    assert b'cache: "no-store"' in js_res.data

    health_res = client.get("/api/health")
    assert health_res.status_code == 200
    assert health_res.get_json()["ok"] is True

    status_res = client.get("/api/status")
    assert status_res.status_code == 200
    assert "no-store" in status_res.headers.get("Cache-Control", "")
    status_data = status_res.get_json()
    assert status_data["total_scans"] == 0
    assert status_data["latest_row_id"] == 0
    assert status_data["components"]["database"]["status"] == "HEALTHY"
    assert status_data["components"]["ml_model"]["loaded"] is True
    # Ensure credentials are never exposed
    assert "password" not in json.dumps(status_data).lower()

    latest_res = client.get("/api/latest-scan")
    assert latest_res.status_code == 200
    assert "no-store" in latest_res.headers.get("Cache-Control", "")
    assert latest_res.get_json()["has_scan"] is False
    assert latest_res.get_json()["latest_row_id"] == 0


def test_status_never_shows_fake_online_when_receiver_stopped_or_stale(tmp_path: Path, trained_model_path: Path):
    client, db, _ = _create_test_client(tmp_path, trained_model_path)

    # Even if DB has a stale ONLINE row for esp32, stopped receiver must downgrade esp32 to UNKNOWN
    db.set_component_status("esp32", "ONLINE", detail="Last MQTT device status payload: ONLINE")
    db.set_component_status("mqtt_broker", "DISCONNECTED", detail="Client disconnected")
    db.set_component_status("python_receiver", "STOPPED", detail="Receiver stopped cleanly")

    status_data = client.get("/api/status").get_json()
    assert status_data["components"]["esp32"]["status"] == "UNKNOWN"
    assert status_data["components"]["mqtt_broker"]["status"] == "DISCONNECTED"
    assert status_data["components"]["python_receiver"]["status"] == "STOPPED"

    # When receiver IS running and broker IS connected, esp32 ONLINE is reported faithfully
    db.set_component_status("mqtt_broker", "CONNECTED", detail="TLS connected")
    db.set_component_status("python_receiver", "RUNNING", detail="Listening")
    live_data = client.get("/api/status").get_json()
    assert live_data["components"]["esp32"]["status"] == "ONLINE"
    assert live_data["components"]["mqtt_broker"]["status"] == "CONNECTED"
    assert live_data["components"]["python_receiver"]["status"] == "RUNNING"


def test_repeated_api_refreshes_and_wildcard_search_safety(tmp_path: Path, trained_model_path: Path):
    client, db, model_path = _create_test_client(tmp_path, trained_model_path)
    ml = SpectraSafeMLEngine(model_path=model_path)
    ml.load()
    processor = SpectraSafeMessageProcessor(db=db, ml_engine=ml)

    processor.handle_scan_message(
        json.dumps({"device": "SpectraSafe_01", "scan_id": "scan_alpha_1", "red": 1042, "green": 795, "blue": 846})
    )

    # Repeated polling must not duplicate records
    for _ in range(10):
        assert client.get("/api/status").get_json()["total_scans"] == 1
        assert client.get("/api/latest-scan").get_json()["latest_row_id"] == 1
        assert client.get("/api/statistics").get_json()["total_scans"] == 1
        assert client.get("/api/scans").get_json()["total"] == 1

    # SQL LIKE wildcard characters '%' and '_' should be escaped literally
    wildcard_res = client.get("/api/scans?search=%25").get_json()
    assert wildcard_res["total"] == 0


def test_api_after_simulated_scans_and_csv_export(tmp_path: Path, trained_model_path: Path):
    client, db, model_path = _create_test_client(tmp_path, trained_model_path)
    ml = SpectraSafeMLEngine(model_path=model_path)
    ml.load()
    processor = SpectraSafeMessageProcessor(db=db, ml_engine=ml)

    processor.handle_scan_message(
        json.dumps({"device": "SpectraSafe_01", "scan_id": "api_scan_1", "red": 1042, "green": 795, "blue": 846})
    )
    processor.handle_scan_message(
        json.dumps({"device": "SpectraSafe_01", "scan_id": "api_scan_2", "red": 1795, "green": 1429, "blue": 1582})
    )

    latest_res = client.get("/api/latest-scan")
    latest_data = latest_res.get_json()
    assert latest_data["has_scan"] is True
    assert latest_data["scan"]["scan_id"] == "api_scan_2"
    assert latest_data["previous_scan"]["scan_id"] == "api_scan_1"

    scans_res = client.get("/api/scans?in_distribution=false")
    assert scans_res.status_code == 200
    scans_data = scans_res.get_json()
    assert scans_data["total"] == 1
    assert scans_data["scans"][0]["scan_id"] == "api_scan_2"

    bad_res = client.get("/api/scans?limit=invalid")
    assert bad_res.status_code == 400

    stats_res = client.get("/api/statistics")
    assert stats_res.status_code == 200
    stats_data = stats_res.get_json()
    assert stats_data["total_scans"] == 2
    assert stats_data["out_of_range_count"] == 1
    assert len(stats_data["recent_series"]) == 2

    export_res = client.get("/api/scans/export")
    assert export_res.status_code == 200
    assert "text/csv" in export_res.content_type
    rows = list(csv.DictReader(io.StringIO(export_res.get_data(as_text=True))))
    assert len(rows) == 2
    assert rows[0]["scan_id"] == "api_scan_1"
    assert rows[1]["scan_id"] == "api_scan_2"
