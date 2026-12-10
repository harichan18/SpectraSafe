"""Centralized environment and runtime configuration for SpectraSafe."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load local .env if present (never overwrite existing explicit process env vars)
load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)


def _resolve_path(raw_path: str, default_rel: str) -> Path:
    candidate = Path(raw_path or default_rel)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    return candidate


def _parse_bool(raw_val: str | None, default: bool = False) -> bool:
    if raw_val is None:
        return default
    return raw_val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw_val: str | None, default: int) -> int:
    if raw_val is None or not raw_val.strip():
        return default
    try:
        return int(raw_val.strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class SpectraSafeConfig:
    """Immutable application settings loaded from environment variables."""

    project_root: Path
    emqx_host: str
    emqx_port: int
    emqx_username: str
    emqx_password: str
    emqx_ca_cert: Path
    emqx_client_id: str

    topic_rgb: str
    topic_status: str
    topic_result: str

    db_path: Path
    model_path: Path
    model_metadata_path: Path
    dataset_dir: Path
    real_dataset_dir: Path
    log_level: str

    flask_host: str
    flask_port: int
    flask_debug: bool

    rgb_min_value: float = 1.0
    rgb_max_value: float = 500000.0
    receiver_stale_seconds: int = 30


def load_config() -> SpectraSafeConfig:
    """Build and return current runtime configuration from environment variables."""
    model_path = _resolve_path(
        os.getenv("SPECTRASAFE_MODEL_PATH", ""),
        "models/spectrasafe_knn.joblib",
    )
    metadata_path = model_path.parent / "model_metadata.json"

    return SpectraSafeConfig(
        project_root=PROJECT_ROOT,
        emqx_host=os.getenv("EMQX_HOST", "jf115857.ala.asia-southeast1.emqxsl.com").strip(),
        emqx_port=_parse_int(os.getenv("EMQX_PORT"), 8883),
        emqx_username=os.getenv("EMQX_USERNAME", "SpectraSafe").strip(),
        emqx_password=os.getenv("EMQX_PASSWORD", ""),
        emqx_ca_cert=_resolve_path(os.getenv("EMQX_CA_CERT", ""), "certificates/emqxsl-ca.crt"),
        emqx_client_id=os.getenv("EMQX_CLIENT_ID", "SpectraSafe_Python_Receiver").strip(),
        topic_rgb=os.getenv("MQTT_TOPIC_RGB", "spectrasafe/sensor/rgb").strip(),
        topic_status=os.getenv("MQTT_TOPIC_STATUS", "spectrasafe/device/status").strip(),
        topic_result=os.getenv("MQTT_TOPIC_RESULT", "spectrasafe/scan/result").strip(),
        db_path=_resolve_path(os.getenv("SPECTRASAFE_DB_PATH", ""), "database/spectrasafe.db"),
        model_path=model_path,
        model_metadata_path=metadata_path,
        dataset_dir=PROJECT_ROOT / "dataset",
        real_dataset_dir=PROJECT_ROOT / "dataset" / "real",
        log_level=os.getenv("SPECTRASAFE_LOG_LEVEL", "INFO").strip().upper(),
        flask_host=os.getenv("FLASK_HOST", "127.0.0.1").strip(),
        flask_port=_parse_int(os.getenv("FLASK_PORT"), 5000),
        flask_debug=_parse_bool(os.getenv("FLASK_DEBUG"), False),
    )
