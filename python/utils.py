"""Shared logging, secret redaction, and RGB/MQTT payload validation utilities."""

from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from typing import Any


RGB_MIN_VALUE = 1.0
RGB_MAX_VALUE = 500000.0
IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")

EXPERIMENTAL_DISCLAIMER = "Experimental screening only — not laboratory validated."
VALIDATION_STATUS_UNVALIDATED = "NOT_LAB_VALIDATED"
OOD_PREDICTION_LABEL = "OUT OF TRAINING RANGE — CALIBRATION REQUIRED"


class SecretRedactingFilter(logging.Filter):
    """Mask configured credential strings if accidentally formatted into logs."""

    def __init__(self, secrets: list[str] | None = None):
        super().__init__()
        self._secrets = [s for s in (secrets or []) if s and len(s) >= 3 and s != "CHANGE_ME"]

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
            return True
        msg = record.getMessage()
        redacted = msg
        for secret in self._secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "***REDACTED***")
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True


def configure_logging(name: str = "spectrasafe", level: str = "INFO") -> logging.Logger:
    """Create or retrieve a structured logger with secret redaction."""
    logger = logging.getLogger(name)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)

    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    secret_candidates = [
        os.getenv("EMQX_PASSWORD", ""),
        os.getenv("WIFI_PASSWORD", ""),
    ]
    for handler in logger.handlers:
        handler.filters = [f for f in handler.filters if not isinstance(f, SecretRedactingFilter)]
        handler.addFilter(SecretRedactingFilter(secret_candidates))

    return logger


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_identifier(value: Any, field_name: str = "identifier") -> str:
    """Validate device or scan identifiers against safe length and character rules."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty")
    if not IDENTIFIER_PATTERN.match(cleaned):
        raise ValueError(
            f"{field_name} '{cleaned}' contains invalid characters or exceeds 64 chars"
        )
    return cleaned


def validate_rgb_values(
    red: Any,
    green: Any,
    blue: Any,
    min_val: float = RGB_MIN_VALUE,
    max_val: float = RGB_MAX_VALUE,
) -> tuple[float, float, float]:
    """Validate that R, G, B sensor readings are finite numbers inside physical bounds."""
    parsed: list[float] = []
    for channel_name, raw in (("red", red), ("green", green), ("blue", blue)):
        if isinstance(raw, bool) or raw is None:
            raise ValueError(f"{channel_name} must be a numeric value")
        try:
            num = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{channel_name} is not a valid number: {raw!r}") from exc
        if not math.isfinite(num):
            raise ValueError(f"{channel_name} must be finite")
        if num < min_val or num > max_val:
            raise ValueError(
                f"{channel_name}={num} is outside valid sensor bounds [{min_val}, {max_val}]"
            )
        parsed.append(num)
    return parsed[0], parsed[1], parsed[2]


def parse_scan_payload(raw_payload: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """
    Parse and validate an incoming MQTT sensor RGB payload.

    Accepts JSON string, bytes, or dict. Supports lowercase ('red', 'green', 'blue')
    as primary schema and ('R', 'G', 'B') aliases for compatibility.
    """
    if isinstance(raw_payload, bytes):
        try:
            decoded = raw_payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Payload is not valid UTF-8") from exc
    elif isinstance(raw_payload, str):
        decoded = raw_payload
    elif isinstance(raw_payload, dict):
        decoded = None
    else:
        raise ValueError(f"Unsupported payload type: {type(raw_payload).__name__}")

    if isinstance(raw_payload, dict):
        data = raw_payload
    else:
        try:
            data = json.loads(decoded)  # type: ignore[arg-type]
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON payload: {exc.msg}") from exc

    if not isinstance(data, dict):
        raise ValueError("Scan payload JSON must be an object")

    device_id = validate_identifier(
        data.get("device") or data.get("device_id"),
        field_name="device",
    )
    scan_id = validate_identifier(data.get("scan_id"), field_name="scan_id")

    raw_r = data.get("red", data.get("R"))
    raw_g = data.get("green", data.get("G"))
    raw_b = data.get("blue", data.get("B"))
    red, green, blue = validate_rgb_values(raw_r, raw_g, raw_b)

    raw_ts = data.get("timestamp_ms")
    timestamp_ms: int | None = None
    if raw_ts is not None:
        if isinstance(raw_ts, bool):
            raise ValueError("timestamp_ms must be an integer")
        try:
            timestamp_ms = int(raw_ts)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid timestamp_ms: {raw_ts!r}") from exc
        if timestamp_ms < 0:
            raise ValueError("timestamp_ms cannot be negative")

    return {
        "device": device_id,
        "scan_id": scan_id,
        "red": int(round(red)) if red.is_integer() else red,
        "green": int(round(green)) if green.is_integer() else green,
        "blue": int(round(blue)) if blue.is_integer() else blue,
        "timestamp_ms": timestamp_ms,
    }
