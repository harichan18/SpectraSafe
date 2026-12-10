"""Unit tests for controlled dataset collection and schema integrity."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from python.data_collector import CANONICAL_HEADERS, SpectraSafeDataCollector
from python.database import SpectraSafeDatabase


def test_data_collector_schema_and_duplicate_protection(tmp_path: Path):
    csv_file = tmp_path / "real" / "collected.csv"
    collector = SpectraSafeDataCollector(output_path=csv_file)

    assert collector.add_reading("SAFE_01", 1042, 795, 846, "Safe") is True
    # Identical (Sample_ID, R, G, B, Label) skipped when allow_duplicate_values=False
    assert collector.add_reading("SAFE_01", 1042, 795, 846, "Safe") is False

    # Reusing the same Sample_ID with a conflicting label must fail
    with pytest.raises(ValueError):
        collector.add_reading("SAFE_01", 805, 617, 698, "Adulterated")

    with open(csv_file, "r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == CANONICAL_HEADERS
    assert rows[1] == ["SAFE_01", "1042", "795", "846", "Safe"]


def test_data_collector_refuses_to_overwrite_baseline_datasets(tmp_path: Path):
    protected = tmp_path / "dataset" / "safe.csv"
    protected.parent.mkdir(parents=True, exist_ok=True)
    protected.write_text("R,G,B,Label\n", encoding="utf-8")
    with pytest.raises(ValueError):
        SpectraSafeDataCollector(output_path=protected)


def test_data_collector_imports_from_database(tmp_path: Path):
    db = SpectraSafeDatabase(tmp_path / "test.db")
    db.insert_scan(
        {
            "scan_id": "scan_import_1",
            "device_id": "SpectraSafe_01",
            "red": 1043,
            "green": 796,
            "blue": 847,
            "prediction": "Experimental model prediction: Safe (Demo Class)",
            "predicted_label": "Safe",
            "validation_status": "NOT_LAB_VALIDATED",
            "in_distribution": True,
            "mqtt_status": "PUBLISHED",
        }
    )

    collector = SpectraSafeDataCollector(output_path=tmp_path / "real" / "exported.csv")
    imported = collector.import_from_database(db, sample_id="SAFE_DB_01", label="Safe")
    assert imported == 1
    assert collector.summary()["total_rows"] == 1
