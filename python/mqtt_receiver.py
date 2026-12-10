"""
SpectraSafe - Cloud MQTT Receiver & ML Bridge
=============================================
Connects securely to EMQX Cloud over TLS (port 8883), validates incoming
ESP32 RGB scan payloads, prevents duplicates, invokes the reusable KNN ML
engine, persists results to SQLite, and publishes experimental predictions to
`spectrasafe/scan/result`.
"""

from __future__ import annotations

import argparse
import json
import signal
import ssl
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import paho.mqtt.client as mqtt

from python.config import SpectraSafeConfig, load_config
from python.database import SpectraSafeDatabase
from python.ml_engine import ModelNotAvailableError, SpectraSafeMLEngine
from python.utils import (
    VALIDATION_STATUS_UNVALIDATED,
    configure_logging,
    parse_scan_payload,
)


logger = configure_logging("spectrasafe.mqtt")


class SpectraSafeMessageProcessor:
    """
    Pure message-processing pipeline separating validation, deduplication,
    ML inference, DB storage, and result formatting from network transport.
    """

    def __init__(
        self,
        db: SpectraSafeDatabase,
        ml_engine: SpectraSafeMLEngine,
        publish_fn: Callable[[str, str], bool] | None = None,
        result_topic: str = "spectrasafe/scan/result",
        status_topic: str = "spectrasafe/device/status",
    ):
        self.db = db
        self.ml_engine = ml_engine
        self.publish_fn = publish_fn
        self.result_topic = result_topic
        self.status_topic = status_topic

    def handle_device_status(self, raw_payload: str | bytes) -> dict[str, Any]:
        """Process retained ONLINE / OFFLINE status updates from ESP32."""
        if isinstance(raw_payload, bytes):
            status_text = raw_payload.decode("utf-8", errors="replace").strip().upper()
        else:
            status_text = str(raw_payload).strip().upper()

        normalized = status_text if status_text in {"ONLINE", "OFFLINE"} else "UNKNOWN"
        self.db.set_component_status(
            "esp32",
            normalized,
            detail=f"Last MQTT device status payload: {status_text[:64]}",
        )
        logger.info("Updated ESP32 device status: %s", normalized)
        return {"status": normalized}

    def handle_scan_message(
        self,
        raw_payload: str | bytes | dict[str, Any],
        is_simulation: bool = False,
    ) -> dict[str, Any]:
        """
        Validate, deduplicate, predict, store, and publish result for one scan.
        Never raises on malformed payloads; returns structured outcome summary.
        """
        try:
            scan = parse_scan_payload(raw_payload)
        except ValueError as exc:
            logger.warning("Rejected malformed/invalid scan payload: %s", exc)
            return {"outcome": "INVALID_PAYLOAD", "error": str(exc)}

        raw_scan_id = scan["scan_id"]
        device_id = scan["device"]
        red = scan["red"]
        green = scan["green"]
        blue = scan["blue"]
        timestamp_ms = scan["timestamp_ms"]

        # Duplicate detection & ESP32 reboot scan_id collision handling
        scan_id = raw_scan_id
        collision_note: str | None = None
        existing = self.db.get_scan_by_id(raw_scan_id)
        if existing is not None:
            same_rgb = (
                abs(float(existing["red"]) - float(red)) < 1e-6
                and abs(float(existing["green"]) - float(green)) < 1e-6
                and abs(float(existing["blue"]) - float(blue)) < 1e-6
            )
            same_device = existing["device_id"] == device_id
            timestamp_reset = (
                timestamp_ms is not None
                and existing.get("device_timestamp_ms") is not None
                and int(timestamp_ms) < int(existing["device_timestamp_ms"])
            )
            timestamp_same = (
                timestamp_ms is None
                or existing.get("device_timestamp_ms") is None
                or int(timestamp_ms) == int(existing["device_timestamp_ms"])
            )

            if same_device and same_rgb and timestamp_same and not timestamp_reset:
                logger.info("Duplicate scan_id ignored safely: %s (device=%s)", raw_scan_id, device_id)
                return {"outcome": "DUPLICATE", "scan_id": raw_scan_id, "device": device_id}

            # New physical scan whose scan_id collided after an ESP32 reboot counter reset
            suffix = int(time.time())
            candidate = f"{raw_scan_id}_r{suffix}"
            counter = 2
            while self.db.scan_exists(candidate):
                candidate = f"{raw_scan_id}_r{suffix}_{counter}"
                counter += 1
            scan_id = candidate
            collision_note = f"Disambiguated reboot scan_id collision (original={raw_scan_id})"
            logger.warning(
                "Detected scan_id collision for '%s' (device=%s); storing as '%s'. "
                "Flash updated firmware/spectrasafe_mqtt.ino for reboot-safe scan IDs.",
                raw_scan_id,
                device_id,
                scan_id,
            )

        # Run ML prediction safely
        notes: str | None = collision_note or ("Simulated scan" if is_simulation else None)
        try:
            ml_result = self.ml_engine.predict(red=red, green=green, blue=blue, scan_id=raw_scan_id)
            result_payload = {
                "device": device_id,
                "scan_id": raw_scan_id,
                "stored_scan_id": scan_id,
                "red": ml_result["red"],
                "green": ml_result["green"],
                "blue": ml_result["blue"],
                "prediction": ml_result["prediction"],
                "predicted_label": ml_result["predicted_label"],
                "confidence": ml_result["confidence"],
                "validation_status": ml_result["validation_status"],
                "in_distribution": ml_result["in_distribution"],
                "nearest_distance": ml_result["nearest_distance"],
                "max_abs_z": ml_result["max_abs_z"],
                "status": ml_result["status"],
            }
            db_record = {
                "scan_id": scan_id,
                "device_id": device_id,
                "red": red,
                "green": green,
                "blue": blue,
                "device_timestamp_ms": timestamp_ms,
                "prediction": ml_result["prediction"],
                "predicted_label": ml_result["predicted_label"],
                "confidence": ml_result["confidence"],
                "validation_status": ml_result["validation_status"],
                "in_distribution": ml_result["in_distribution"],
                "nearest_distance": ml_result["nearest_distance"],
                "max_abs_z": ml_result["max_abs_z"],
                "mqtt_status": "SIMULATED_LOCAL" if is_simulation else "RECEIVED",
                "notes": notes,
            }
        except (ModelNotAvailableError, ValueError) as exc:
            logger.error("ML inference error for scan_id=%s: %s", scan_id, exc)
            result_payload = {
                "device": device_id,
                "scan_id": raw_scan_id,
                "stored_scan_id": scan_id,
                "red": red,
                "green": green,
                "blue": blue,
                "prediction": "PREDICTION_UNAVAILABLE",
                "predicted_label": None,
                "confidence": None,
                "validation_status": VALIDATION_STATUS_UNVALIDATED,
                "in_distribution": False,
                "status": "ML_ERROR",
                "error": str(exc),
            }
            db_record = {
                "scan_id": scan_id,
                "device_id": device_id,
                "red": red,
                "green": green,
                "blue": blue,
                "device_timestamp_ms": timestamp_ms,
                "prediction": "PREDICTION_UNAVAILABLE",
                "predicted_label": None,
                "confidence": None,
                "validation_status": VALIDATION_STATUS_UNVALIDATED,
                "in_distribution": False,
                "nearest_distance": None,
                "max_abs_z": None,
                "mqtt_status": "ML_ERROR",
                "notes": str(exc),
            }

        inserted, _ = self.db.insert_scan(db_record)
        if not inserted:
            return {"outcome": "DUPLICATE", "scan_id": scan_id, "device": device_id}

        # Live scan proves ESP32 was active if status topic wasn't sent yet
        if not is_simulation:
            self.db.set_component_status(
                "esp32",
                "ONLINE",
                detail=f"Last scan received: {scan_id}",
            )

        # Publish prediction result back to MQTT cloud if transport callback is provided
        if self.publish_fn is not None:
            result_json = json.dumps(result_payload, separators=(",", ":"))
            published = self.publish_fn(self.result_topic, result_json)
            new_status = (
                "SIMULATED_PUBLISHED"
                if (is_simulation and published)
                else ("PUBLISHED" if published else "PUBLISH_FAILED")
            )
            if db_record["mqtt_status"] == "ML_ERROR":
                new_status = "ML_ERROR_PUBLISHED" if published else "ML_ERROR"
            self.db.update_mqtt_status(scan_id, new_status)
            result_payload["mqtt_status"] = new_status
        else:
            result_payload["mqtt_status"] = db_record["mqtt_status"]

        logger.info(
            "Processed scan_id=%s device=%s RGB=(%s,%s,%s) prediction=%r in_dist=%s mqtt=%s",
            scan_id,
            device_id,
            red,
            green,
            blue,
            result_payload["prediction"],
            result_payload["in_distribution"],
            result_payload["mqtt_status"],
        )
        return {"outcome": "PROCESSED", "result": result_payload}


class SpectraSafeMQTTReceiver:
    """EMQX Cloud TLS MQTT client wrapper with automatic reconnection and heartbeat."""

    def __init__(
        self,
        config: SpectraSafeConfig | None = None,
        db: SpectraSafeDatabase | None = None,
        ml_engine: SpectraSafeMLEngine | None = None,
    ):
        self.cfg = config or load_config()
        self.db = db or SpectraSafeDatabase(self.cfg.db_path)
        self.ml_engine = ml_engine or SpectraSafeMLEngine(self.cfg.model_path)
        self.connected_event = threading.Event()
        self.stop_event = threading.Event()
        self.client: mqtt.Client | None = None

        self.processor = SpectraSafeMessageProcessor(
            db=self.db,
            ml_engine=self.ml_engine,
            publish_fn=self.publish_message,
            result_topic=self.cfg.topic_result,
            status_topic=self.cfg.topic_status,
        )

    def _validate_runtime_credentials(self) -> None:
        if not self.cfg.emqx_host:
            raise RuntimeError("EMQX_HOST is empty")
        if not self.cfg.emqx_username:
            raise RuntimeError("EMQX_USERNAME is empty")
        if not self.cfg.emqx_password or self.cfg.emqx_password == "CHANGE_ME":
            raise RuntimeError(
                "EMQX_PASSWORD is missing or placeholder 'CHANGE_ME'. "
                "Set EMQX_PASSWORD in your local .env file."
            )
        if not self.cfg.emqx_ca_cert.exists():
            raise FileNotFoundError(f"CA certificate not found: {self.cfg.emqx_ca_cert}")

    def _create_client(self) -> mqtt.Client:
        # Append a short per-process suffix so restarts or secondary instances never
        # collide on EMQX Cloud with a duplicate clean-session client_id.
        client_id = f"{self.cfg.emqx_client_id}_{uuid.uuid4().hex[:6]}"
        # Support Paho MQTT v2 CallbackAPIVersion cleanly
        if hasattr(mqtt, "CallbackAPIVersion"):
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
                clean_session=True,
            )
        else:
            client = mqtt.Client(client_id=client_id, clean_session=True)

        client.username_pw_set(self.cfg.emqx_username, self.cfg.emqx_password)
        client.tls_set(
            ca_certs=str(self.cfg.emqx_ca_cert),
            cert_reqs=ssl.CERT_REQUIRED,
            tls_version=ssl.PROTOCOL_TLS_CLIENT,
        )
        client.tls_insecure_set(False)
        client.reconnect_delay_set(min_delay=2, max_delay=60)

        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        return client

    def _on_connect(self, client: mqtt.Client, userdata: Any, flags: Any, reason_code: Any, properties: Any = None) -> None:
        rc_val = getattr(reason_code, "value", reason_code)
        if rc_val == 0:
            self.connected_event.set()
            logger.info("Connected securely to EMQX Cloud (%s:%s)", self.cfg.emqx_host, self.cfg.emqx_port)
            client.subscribe(self.cfg.topic_rgb, qos=1)
            client.subscribe(self.cfg.topic_status, qos=1)
            logger.info("Subscribed (QoS 1) to %s and %s", self.cfg.topic_rgb, self.cfg.topic_status)
            self.db.set_component_status(
                "mqtt_broker",
                "CONNECTED",
                detail=f"{self.cfg.emqx_host}:{self.cfg.emqx_port} (TLS)",
            )
        else:
            self.connected_event.clear()
            logger.error("EMQX connection refused (code=%s)", reason_code)
            self.db.set_component_status(
                "mqtt_broker",
                "ERROR",
                detail=f"Connection refused (code={reason_code})",
            )

    def _on_disconnect(self, client: mqtt.Client, userdata: Any, *args: Any) -> None:
        self.connected_event.clear()
        reason_code = args[1] if len(args) >= 2 else (args[0] if args else "unknown")
        logger.warning("Disconnected from EMQX Cloud (reason=%s); auto-reconnect active", reason_code)
        self.db.set_component_status(
            "mqtt_broker",
            "DISCONNECTED",
            detail=f"Disconnected (reason={reason_code})",
        )

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            if msg.topic == self.cfg.topic_rgb:
                self.processor.handle_scan_message(msg.payload, is_simulation=False)
            elif msg.topic == self.cfg.topic_status:
                self.processor.handle_device_status(msg.payload)
            else:
                logger.debug("Ignoring message on unhandled topic: %s", msg.topic)
        except Exception as exc:
            # Keep the MQTT loop resilient against unexpected message errors
            logger.exception("Unhandled error processing MQTT message on %s: %s", msg.topic, exc)

    def publish_message(self, topic: str, payload: str) -> bool:
        """Publish JSON message at QoS 1 if MQTT client is connected."""
        if self.client is None or not self.connected_event.is_set():
            logger.warning("Cannot publish to %s: MQTT client not connected", topic)
            return False
        try:
            info = self.client.publish(topic, payload=payload, qos=1, retain=False)
            if info.rc == mqtt.MQTT_ERR_SUCCESS:
                return True
            logger.error("MQTT publish error rc=%s on topic=%s", info.rc, topic)
            return False
        except Exception as exc:
            logger.error("MQTT publish exception on topic=%s: %s", topic, exc)
            return False

    def start(self, blocking: bool = True) -> None:
        """Load ML model, connect to EMQX Cloud with TLS, and run receiver loop."""
        self._validate_runtime_credentials()
        try:
            self.ml_engine.load()
        except ModelNotAvailableError as exc:
            logger.warning("Starting receiver without loaded ML model: %s", exc)

        self.db.set_component_status("python_receiver", "RUNNING", detail="Receiver starting")
        self.db.set_component_status("mqtt_broker", "CONNECTING", detail=f"{self.cfg.emqx_host}:{self.cfg.emqx_port}")

        self.client = self._create_client()
        self.client.connect_async(self.cfg.emqx_host, self.cfg.emqx_port, keepalive=60)
        self.client.loop_start()

        if blocking:
            try:
                while not self.stop_event.is_set():
                    is_connected = bool(
                        self.connected_event.is_set()
                        and self.client is not None
                        and self.client.is_connected()
                    )
                    if not is_connected and self.connected_event.is_set():
                        self.connected_event.clear()
                        self.db.set_component_status(
                            "mqtt_broker",
                            "DISCONNECTED",
                            detail="Connection lost; reconnecting",
                        )
                    elif is_connected:
                        self.db.set_component_status(
                            "mqtt_broker",
                            "CONNECTED",
                            detail=f"{self.cfg.emqx_host}:{self.cfg.emqx_port} (TLS)",
                        )

                    state_label = "RUNNING" if is_connected else "RUNNING_RECONNECTING"
                    self.db.set_component_status(
                        "python_receiver",
                        state_label,
                        detail="Listening on EMQX Cloud TLS" if is_connected else "Waiting for MQTT broker",
                    )
                    self.stop_event.wait(timeout=10.0)
            except KeyboardInterrupt:
                logger.info("Shutdown requested via Ctrl+C")
            finally:
                self.stop()

    def stop(self) -> None:
        """Gracefully shut down MQTT loop and mark receiver stopped."""
        self.stop_event.set()
        if self.client is not None:
            try:
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:
                pass
        self.connected_event.clear()
        self.db.set_component_status("python_receiver", "STOPPED", detail="Receiver stopped cleanly")
        self.db.set_component_status("mqtt_broker", "DISCONNECTED", detail="Client disconnected")
        self.db.set_component_status("esp32", "UNKNOWN", detail="Receiver stopped; live device state unverified")
        logger.info("SpectraSafe MQTT receiver stopped.")


def run_local_simulation(
    db_path: Path | None = None,
    model_path: Path | None = None,
) -> list[dict[str, Any]]:
    """
    Simulate incoming ESP32 MQTT messages locally without requiring physical
    hardware or live EMQX Cloud connection.
    """
    cfg = load_config()
    db = SpectraSafeDatabase(db_path or cfg.db_path)
    ml_engine = SpectraSafeMLEngine(model_path or cfg.model_path)
    ml_engine.load()

    published_results: list[dict[str, Any]] = []

    def mock_publish(topic: str, payload: str) -> bool:
        published_results.append({"topic": topic, "payload": json.loads(payload)})
        return True

    processor = SpectraSafeMessageProcessor(
        db=db,
        ml_engine=ml_engine,
        publish_fn=mock_publish,
        result_topic=cfg.topic_result,
        status_topic=cfg.topic_status,
    )

    db.set_component_status("python_receiver", "SIMULATION", detail="Simulated MQTT test executed")
    processor.handle_device_status("ONLINE")

    ts = int(time.time())
    sample_payloads: list[str | bytes] = [
        json.dumps({"device": "SpectraSafe_SIM", "scan_id": f"sim_safe_{ts}", "red": 1042, "green": 795, "blue": 846, "timestamp_ms": 1100}),
        json.dumps({"device": "SpectraSafe_SIM", "scan_id": f"sim_demo_{ts}", "red": 805, "green": 617, "blue": 698, "timestamp_ms": 2200}),
        json.dumps({"device": "SpectraSafe_SIM", "scan_id": f"sim_ood_{ts}", "red": 1795, "green": 1429, "blue": 1582, "timestamp_ms": 3300}),
        # Duplicate scan_id test
        json.dumps({"device": "SpectraSafe_SIM", "scan_id": f"sim_safe_{ts}", "red": 1042, "green": 795, "blue": 846, "timestamp_ms": 1100}),
        # Malformed JSON test
        b"{not-valid-json",
    ]

    outcomes = [processor.handle_scan_message(item, is_simulation=True) for item in sample_payloads]
    logger.info("Local simulation completed: %d payloads processed, %d results published", len(outcomes), len(published_results))
    return outcomes


def publish_simulated_cloud_scan(
    red: int = 1042,
    green: int = 795,
    blue: int = 846,
    device: str = "SpectraSafe_SIM",
) -> dict[str, Any]:
    """
    Publish a single simulated RGB scan message to EMQX Cloud over TLS
    for end-to-end cloud verification without physical ESP32 hardware.
    """
    cfg = load_config()
    if not cfg.emqx_password or cfg.emqx_password == "CHANGE_ME":
        raise RuntimeError("EMQX_PASSWORD must be configured in .env for --publish-test")
    if not cfg.emqx_ca_cert.exists():
        raise FileNotFoundError(f"CA certificate not found: {cfg.emqx_ca_cert}")

    scan_id = f"sim_cloud_{int(time.time() * 1000)}"
    payload = {
        "device": device,
        "scan_id": scan_id,
        "red": red,
        "green": green,
        "blue": blue,
        "timestamp_ms": int(time.time() * 1000) % 100000000,
    }

    pub_client_id = f"{cfg.emqx_client_id}_SimPub"
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=pub_client_id,
            clean_session=True,
        )
    else:
        client = mqtt.Client(client_id=pub_client_id, clean_session=True)

    client.username_pw_set(cfg.emqx_username, cfg.emqx_password)
    client.tls_set(
        ca_certs=str(cfg.emqx_ca_cert),
        cert_reqs=ssl.CERT_REQUIRED,
        tls_version=ssl.PROTOCOL_TLS_CLIENT,
    )
    client.tls_insecure_set(False)
    client.connect(cfg.emqx_host, cfg.emqx_port, keepalive=30)
    client.loop_start()
    try:
        info = client.publish(cfg.topic_rgb, json.dumps(payload), qos=1)
        info.wait_for_publish(timeout=10.0)
        logger.info("Published simulated scan_id=%s to %s", scan_id, cfg.topic_rgb)
    finally:
        client.loop_stop()
        client.disconnect()
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="SpectraSafe Cloud MQTT Receiver")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Run local simulated MQTT scan pipeline into SQLite without live broker",
    )
    parser.add_argument(
        "--publish-test",
        action="store_true",
        help="Publish a test RGB scan payload to EMQX Cloud over TLS (requires .env)",
    )
    parser.add_argument(
        "--rgb",
        nargs=3,
        type=int,
        metavar=("R", "G", "B"),
        default=[1042, 795, 846],
        help="RGB values used with --publish-test (default: 1042 795 846)",
    )
    args = parser.parse_args()

    if args.simulate:
        outcomes = run_local_simulation()
        print(json.dumps(outcomes, indent=2))
        return

    if args.publish_test:
        try:
            sent = publish_simulated_cloud_scan(red=args.rgb[0], green=args.rgb[1], blue=args.rgb[2])
            print(json.dumps({"published": True, "payload": sent}, indent=2))
        except Exception as exc:
            logger.error("Simulated cloud publish failed: %s", exc)
            sys.exit(1)
        return

    receiver = SpectraSafeMQTTReceiver()

    def _handle_signal(signum: int, frame: Any) -> None:
        logger.info("Signal %s received; shutting down...", signum)
        receiver.stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    try:
        receiver.start(blocking=True)
    except Exception as exc:
        logger.error("Failed to start MQTT receiver: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
