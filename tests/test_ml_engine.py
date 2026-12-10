"""Automated tests for KNN model loading, inference, and OOD safeguards."""

from __future__ import annotations

from pathlib import Path

import pytest

from python.ml_engine import ModelNotAvailableError, SpectraSafeMLEngine
from python.utils import OOD_PREDICTION_LABEL, VALIDATION_STATUS_UNVALIDATED


def test_ml_engine_loads_saved_model(trained_model_path: Path):
    engine = SpectraSafeMLEngine(model_path=trained_model_path)
    engine.load()
    summary = engine.get_model_summary()
    assert summary["loaded"] is True
    assert summary["n_neighbors"] == 5
    assert summary["dataset_mode"] == "demo"
    assert summary["validation_status"] == VALIDATION_STATUS_UNVALIDATED


def test_ml_engine_handles_missing_or_corrupt_model(tmp_path: Path):
    missing_engine = SpectraSafeMLEngine(model_path=tmp_path / "does_not_exist.joblib")
    with pytest.raises(ModelNotAvailableError):
        missing_engine.load()

    corrupt_file = tmp_path / "corrupt.joblib"
    corrupt_file.write_text("not a pickle", encoding="utf-8")
    corrupt_engine = SpectraSafeMLEngine(model_path=corrupt_file)
    with pytest.raises(ModelNotAvailableError):
        corrupt_engine.load()


def test_ml_engine_in_distribution_predictions_preserve_scan_id(trained_model_path: Path):
    engine = SpectraSafeMLEngine(model_path=trained_model_path)
    engine.load()

    res_safe = engine.predict(1042, 795, 846, scan_id="scan_safe_test")
    assert res_safe["scan_id"] == "scan_safe_test"
    assert res_safe["in_distribution"] is True
    assert res_safe["predicted_label"] == "Safe"
    assert "Experimental model prediction" in res_safe["prediction"]
    assert res_safe["validation_status"] == VALIDATION_STATUS_UNVALIDATED
    assert res_safe["confidence"] is None  # Demo model must not claim calibrated confidence
    assert res_safe["neighbor_vote_ratio"] == 1.0

    res_demo = engine.predict(805, 617, 698, scan_id="scan_demo_test")
    assert res_demo["scan_id"] == "scan_demo_test"
    assert res_demo["in_distribution"] is True
    assert res_demo["predicted_label"] == "Adulterated"


@pytest.mark.parametrize(
    "rgb",
    [
        (1795, 1429, 1582),  # High uncalibrated illumination example
        (120, 110, 105),     # Very dark reading
        (700, 1200, 650),    # Non-turmeric green shift
        (924, 706, 772),     # Mid-gap ambiguous point between demo clusters
    ],
)
def test_ml_engine_detects_out_of_distribution_readings(trained_model_path: Path, rgb):
    engine = SpectraSafeMLEngine(model_path=trained_model_path)
    engine.load()

    res = engine.predict(*rgb, scan_id="scan_ood")
    assert res["in_distribution"] is False
    assert res["prediction"] == OOD_PREDICTION_LABEL
    assert res["predicted_label"] is None
    assert res["confidence"] is None
    assert res["validation_status"] == VALIDATION_STATUS_UNVALIDATED
    assert len(res["ood_reasons"]) >= 1
