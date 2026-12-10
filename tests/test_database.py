"""Unit tests for SQLite database storage, deduplication, and CSV export."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from python.database import SpectraSafeDatabase


def _sample_record(scan_id: str = "scan_db_001", red: float = 1042, in_dist: bool = True) -> dict:
    return {
        "scan_id": scan_id,
        "device_id": "SpectraSafe_01",
        "red": red,
        "green": 795,
        "blue": 846,
        "device_timestamp_ms": 12000,
        "prediction": "Experimental model prediction: Safe (Demo Class)" if in_dist else "OUT OF TRAINING RANGE — CALIBRATION REQUIRED",
        "predicted_label": "Safe" if in_dist else None,
        "confidence": None,
        "validation_status": "NOT_LAB_VALIDATED",
        "in_distribution": in_dist,
        "nearest_distance": 0.01 if in_dist else 8.5,
        "max_abs_z": 1.0 if in_dist else 6.2,
        "mqtt_status": "PUBLISHED",
    }


def test_database_insertion_and_duplicate_prevention(tmp_path: Path):
    db = SpectraSafeDatabase(tmp_path / "test.db")
    ok, row_id = db.insert_scan(_sample_record("scan_dup_1"))
    assert ok is True
    assert row_id is not None
    assert db.scan_exists("scan_dup_1") is True

    # Inserting same scan_id again must be blocked cleanly
    ok2, row_id2 = db.insert_scan(_sample_record("scan_dup_1"))
    assert ok2 is False
    assert row_id2 is None
    assert db.count_scans() == 1


def test_database_queries_statistics_and_csv_export(tmp_path: Path):
    db = SpectraSafeDatabase(tmp_path / "test.db")
    db.insert_scan(_sample_record("scan_1", red=1042, in_dist=True))
    db.insert_scan(_sample_record("scan_2", red=1795, in_dist=False))

    latest = db.get_latest_scan()
    assert latest is not None
    assert latest["scan_id"] == "scan_2"
    assert latest["in_distribution"] is False

    only_ood = db.get_scans(in_distribution=False)
    assert len(only_ood) == 1
    assert only_ood[0]["scan_id"] == "scan_2"

    stats = db.get_statistics()
    assert stats["total_scans"] == 2
    assert stats["in_distribution_count"] == 1
    assert stats["out_of_range_count"] == 1

    csv_path = tmp_path / "export.csv"
    csv_text = db.export_scans_csv(output_path=csv_path)
    assert csv_path.exists()
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[0]["scan_id"] == "scan_1"
    assert rows[1]["scan_id"] == "scan_2"
    assert "password" not in csv_text.lower()
