"""Unit tests for RGB payload parsing, validation, and secret redaction."""

from __future__ import annotations

import logging

import pytest

from python.utils import (
    SecretRedactingFilter,
    parse_scan_payload,
    validate_identifier,
    validate_rgb_values,
)


def test_parse_valid_json_bytes_payload():
    raw = b'{"device":"SpectraSafe_01","scan_id":"scan_001","red":1042,"green":795,"blue":846,"timestamp_ms":11212}'
    parsed = parse_scan_payload(raw)
    assert parsed["device"] == "SpectraSafe_01"
    assert parsed["scan_id"] == "scan_001"
    assert parsed["red"] == 1042
    assert parsed["green"] == 795
    assert parsed["blue"] == 846
    assert parsed["timestamp_ms"] == 11212


def test_parse_supports_uppercase_rgb_aliases():
    payload = {"device_id": "SpectraSafe_02", "scan_id": "scan_002", "R": 805, "G": 617, "B": 698}
    parsed = parse_scan_payload(payload)
    assert parsed["device"] == "SpectraSafe_02"
    assert parsed["red"] == 805
    assert parsed["green"] == 617
    assert parsed["blue"] == 698
    assert parsed["timestamp_ms"] is None


@pytest.mark.parametrize(
    "bad_payload",
    [
        "{bad json",
        b"\xff\xfe",
        "[]",
        '{"scan_id":"scan_1","red":100,"green":100,"blue":100}',  # missing device
        '{"device":"SpectraSafe_01","red":100,"green":100,"blue":100}',  # missing scan_id
        '{"device":"SpectraSafe_01","scan_id":"scan_1","red":-5,"green":100,"blue":100}',
        '{"device":"SpectraSafe_01","scan_id":"scan_1","red":100,"green":"abc","blue":100}',
        '{"device":"SpectraSafe_01","scan_id":"scan_1","red":100,"green":100,"blue":9999999}',
        '{"device":"SpectraSafe_01","scan_id":"scan_1","red":100,"green":100,"blue":100,"timestamp_ms":-1}',
    ],
)
def test_parse_rejects_malformed_or_invalid_payloads(bad_payload):
    with pytest.raises(ValueError):
        parse_scan_payload(bad_payload)


def test_validate_rgb_values_rejects_booleans_and_nan():
    with pytest.raises(ValueError):
        validate_rgb_values(True, 100, 100)
    with pytest.raises(ValueError):
        validate_rgb_values(float("nan"), 100, 100)
    with pytest.raises(ValueError):
        validate_rgb_values(0, 100, 100)


def test_validate_identifier_rejects_unsafe_characters():
    assert validate_identifier("scan_a1b2_b1_1") == "scan_a1b2_b1_1"
    with pytest.raises(ValueError):
        validate_identifier("   ")
    with pytest.raises(ValueError):
        validate_identifier("scan id with spaces")


def test_secret_redacting_filter_masks_passwords():
    flt = SecretRedactingFilter(["SuperSecretPass99"])
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed login using password=%s",
        args=("SuperSecretPass99",),
        exc_info=None,
    )
    assert flt.filter(record)
    assert "SuperSecretPass99" not in record.getMessage()
    assert "***REDACTED***" in record.getMessage()
