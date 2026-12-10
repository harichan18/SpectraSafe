"""Mocked MQTT integration tests (message handling, result publishing, reconnect)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from python.config import SpectraSafeConfig
from python.database import SpectraSafeDatabase
from python.ml_engine import SpectraSafeMLEngine
from python.mqtt_receiver import (
    SpectraSafeMQTTReceiver,
    SpectraSafeMessageProcessor,
    run_local_simulation,
)


def test_mocked_mqtt_message_processing_and_result_publish(tmp_path: Path, trained_model_path: Path):
    db = SpectraSafeDatabase(tmp_path / "mqtt.db")
    ml = SpectraSafeMLEngine(model_path=trained_model_path)
    ml.load()

    published: list[tuple[str, str]] = []

    def fake_publish(topic: str, payload: str) -> bool:
        published.append((topic, payload))
        return True

    processor = SpectraSafeMessageProcessor(db=db, ml_engine=ml, publish_fn=fake_publish)

    # 1. Valid in-distribution message
    out1 = processor.handle_scan_message(
        json.dumps(
            {
                "device": "SpectraSafe_01",
                "scan_id": "scan_mock_001",
                "red": 1042,
                "green": 795,
                "blue": 846,
                "timestamp_ms": 11212,
            }
        )
    )
    assert out1["outcome"] == "PROCESSED"
    assert len(published) == 1
    topic, payload_str = published[0]
    assert topic == "spectrasafe/scan/result"
    result_obj = json.loads(payload_str)
    assert result_obj["scan_id"] == "scan_mock_001"
    assert result_obj["validation_status"] == "NOT_LAB_VALIDATED"
    assert result_obj["in_distribution"] is True
    assert result_obj["confidence"] is None

    # 2. True duplicate scan_id (identical RGB & timestamp) must be ignored safely
    out_dup = processor.handle_scan_message(
        json.dumps(
            {
                "device": "SpectraSafe_01",
                "scan_id": "scan_mock_001",
                "red": 1042,
                "green": 795,
                "blue": 846,
                "timestamp_ms": 11212,
            }
        )
    )
    assert out_dup["outcome"] == "DUPLICATE"
    assert len(published) == 1
    assert db.count_scans() == 1

    # 2b. ESP32 reboot reusing scan_id with new RGB / reset timestamp must NOT be dropped
    out_reboot = processor.handle_scan_message(
        json.dumps(
            {
                "device": "SpectraSafe_01",
                "scan_id": "scan_mock_001",
                "red": 1719,
                "green": 1302,
                "blue": 1474,
                "timestamp_ms": 4200,
            }
        )
    )
    assert out_reboot["outcome"] == "PROCESSED"
    assert out_reboot["result"]["scan_id"] == "scan_mock_001"
    assert out_reboot["result"]["stored_scan_id"].startswith("scan_mock_001_r")
    assert db.count_scans() == 2
    assert db.get_latest_scan()["red"] == 1719

    # 3. Malformed JSON must not crash receiver
    out_bad = processor.handle_scan_message("{corrupt-json")
    assert out_bad["outcome"] == "INVALID_PAYLOAD"
    assert db.count_scans() == 2

    # 4. Out-of-range reading publishes OOD warning
    out_ood = processor.handle_scan_message(
        json.dumps(
            {
                "device": "SpectraSafe_01",
                "scan_id": "scan_mock_002",
                "red": 1795,
                "green": 1429,
                "blue": 1582,
            }
        )
    )
    assert out_ood["outcome"] == "PROCESSED"
    ood_result = json.loads(published[2][1])
    assert ood_result["in_distribution"] is False
    assert "OUT OF TRAINING RANGE" in ood_result["prediction"]
    assert db.count_scans() == 3


def test_receiver_handles_missing_model_without_crashing(tmp_path: Path):
    db = SpectraSafeDatabase(tmp_path / "nomodel.db")
    ml = SpectraSafeMLEngine(model_path=tmp_path / "missing.joblib")
    published: list[tuple[str, str]] = []

    processor = SpectraSafeMessageProcessor(
        db=db,
        ml_engine=ml,
        publish_fn=lambda t, p: published.append((t, p)) or True,
    )

    res = processor.handle_scan_message(
        json.dumps(
            {
                "device": "SpectraSafe_01",
                "scan_id": "scan_nomodel_1",
                "red": 1042,
                "green": 795,
                "blue": 846,
            }
        )
    )
    assert res["outcome"] == "PROCESSED"
    assert res["result"]["status"] == "ML_ERROR"
    assert res["result"]["prediction"] == "PREDICTION_UNAVAILABLE"
    assert len(published) == 1


def test_mqtt_receiver_connect_subscribe_and_reconnect_state(tmp_path: Path, trained_model_path: Path):
    cert_path = Path(__file__).resolve().parent.parent / "certificates" / "emqxsl-ca.crt"
    cfg = SpectraSafeConfig(
        project_root=tmp_path,
        emqx_host="jf115857.ala.asia-southeast1.emqxsl.com",
        emqx_port=8883,
        emqx_username="SpectraSafe",
        emqx_password="test_password_only",
        emqx_ca_cert=cert_path,
        emqx_client_id="SpectraSafe_Test_Client",
        topic_rgb="spectrasafe/sensor/rgb",
        topic_status="spectrasafe/device/status",
        topic_result="spectrasafe/scan/result",
        db_path=tmp_path / "rx.db",
        model_path=trained_model_path,
        model_metadata_path=trained_model_path.parent / "model_metadata.json",
        dataset_dir=tmp_path / "dataset",
        real_dataset_dir=tmp_path / "dataset" / "real",
        log_level="INFO",
        flask_host="127.0.0.1",
        flask_port=5000,
        flask_debug=False,
    )
    db = SpectraSafeDatabase(cfg.db_path)
    ml = SpectraSafeMLEngine(cfg.model_path)
    ml.load()

    receiver = SpectraSafeMQTTReceiver(config=cfg, db=db, ml_engine=ml)
    client = receiver._create_client()
    assert client is not None

    mock_client = MagicMock()
    receiver._on_connect(mock_client, None, None, 0)
    assert receiver.connected_event.is_set()
    mock_client.subscribe.assert_any_call("spectrasafe/sensor/rgb", qos=1)
    mock_client.subscribe.assert_any_call("spectrasafe/device/status", qos=1)
    assert db.get_all_component_statuses()["mqtt_broker"]["status"] == "CONNECTED"

    # Simulate incoming mocked MQTT messages on subscribed topics
    receiver._on_message(mock_client, None, SimpleNamespace(topic="spectrasafe/device/status", payload=b"ONLINE"))
    assert db.get_all_component_statuses()["esp32"]["status"] == "ONLINE"

    receiver._on_message(
        mock_client,
        None,
        SimpleNamespace(
            topic="spectrasafe/sensor/rgb",
            payload=b'{"device":"SpectraSafe_01","scan_id":"scan_rx_01","red":1042,"green":795,"blue":846}',
        ),
    )
    assert db.scan_exists("scan_rx_01")

    # Simulate disconnect (triggers auto-reconnect state update)
    receiver._on_disconnect(mock_client, None, None, 7)
    assert not receiver.connected_event.is_set()
    assert db.get_all_component_statuses()["mqtt_broker"]["status"] == "DISCONNECTED"

    # Graceful stop resets receiver, broker, and esp32 live state safely
    receiver.stop()
    statuses = db.get_all_component_statuses()
    assert statuses["python_receiver"]["status"] == "STOPPED"
    assert statuses["mqtt_broker"]["status"] == "DISCONNECTED"
    assert statuses["esp32"]["status"] == "UNKNOWN"


def test_local_simulation_mode_end_to_end(tmp_path: Path, trained_model_path: Path):
    db_file = tmp_path / "sim.db"
    outcomes = run_local_simulation(db_path=db_file, model_path=trained_model_path)
    assert len(outcomes) == 5
    assert outcomes[0]["outcome"] == "PROCESSED"
    assert outcomes[1]["outcome"] == "PROCESSED"
    assert outcomes[2]["outcome"] == "PROCESSED"
    assert outcomes[3]["outcome"] == "DUPLICATE"
    assert outcomes[4]["outcome"] == "INVALID_PAYLOAD"

    db = SpectraSafeDatabase(db_file)
    assert db.count_scans() == 3
