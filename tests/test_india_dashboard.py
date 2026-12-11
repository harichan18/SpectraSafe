"""Automated tests for India States Spice RGB integration with TCS3200 & India Spice Intelligence."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

from python.app import create_app
from python.config import load_config
from python.database import SpectraSafeDatabase
from python.india_spice import (
    MSG_INCONCLUSIVE,
    load_spice_rgb_dataset,
    resolve_spice_csv_path,
)


def _create_client(
    tmp_path: Path,
    trained_model_path: Path,
    custom_dataset_root: Path | None = None,
):
    cfg = load_config()
    db_path = tmp_path / "spice_rgb_test.db"
    app = create_app(db_path=db_path, model_path=trained_model_path, config=cfg)
    app.config["TESTING"] = True
    if custom_dataset_root is not None:
        app.config["SPECTRASAFE_DATASET_ROOT"] = custom_dataset_root
    return app.test_client(), SpectraSafeDatabase(db_path)


def _insert_scan(
    db: SpectraSafeDatabase,
    scan_id: str,
    r: float,
    g: float,
    b: float,
    received_at: str | None = None,
):
    if received_at is None:
        received_at = datetime.now(timezone.utc).isoformat()
    db.insert_scan(
        {
            "scan_id": scan_id,
            "device_id": "SpectraSafe_01",
            "red": r,
            "green": g,
            "blue": b,
            "received_at": received_at,
            "prediction": "Experimental model prediction: Safe (Demo model)",
            "predicted_label": "Safe",
            "confidence": None,
            "validation_status": "NOT_LAB_VALIDATED",
            "in_distribution": True,
            "nearest_distance": 0.4,
            "max_abs_z": 0.9,
            "mqtt_status": "RECEIVED",
        }
    )


def test_csv_import_validation_and_dynamic_counts(tmp_path: Path, trained_model_path: Path):
    cfg = load_config()
    csv_path = resolve_spice_csv_path(cfg.dataset_dir)
    loaded = load_spice_rgb_dataset(csv_path)
    summary = loaded["summary"]

    assert summary["total_records"] == 180
    assert summary["state_ut_count"] == 36
    assert summary["state_count"] == 28
    assert summary["ut_count"] == 8
    assert summary["spice_count"] == 5
    assert summary["regional_gi_count"] == 30
    assert summary["generic_count"] == 150

    client, _ = _create_client(tmp_path, trained_model_path)
    opt_res = client.get("/api/spice-intelligence/options")
    assert opt_res.status_code == 200
    opts = opt_res.get_json()
    assert opts["dataset_available"] is True
    assert opts["summary"]["total_records"] == 180
    assert opts["baseline"]["red_baseline"] == 1773.0
    assert opts["baseline"]["green_baseline"] == 1419.0
    assert opts["baseline"]["blue_baseline"] == 1575.0


def test_ui_contract_includes_reference_swatches_and_controls(tmp_path: Path, trained_model_path: Path):
    client, _ = _create_client(tmp_path, trained_model_path)
    html = client.get("/").get_data(as_text=True)

    for element_id in (
        "tab-india",
        "view-india",
        "india-state-select",
        "india-spice-select",
        "india-scan-btn",
        "india-restore-baseline-btn",
        "india-ds-swatch",
        "india-live-swatch",
        "india-ref-swatch",
        "india-similarity",
        "india-res-variety",
        "india-res-category",
        "india-closest-match",
        "india-cal-status",
        "india-pie-card",
        "india-score-pie-svg",
        "india-pie-percent",
        "india-match-level-label",
        "india-level-scale",
        "india-legend-match",
        "india-legend-gap",
        "tab-turmeric",
        "tab-calibration",
    ):
        assert f'id="{element_id}"' in html, f"missing id={element_id}"

    assert 'id="tab-recognition"' not in html
    assert 'id="view-recognition"' not in html
    assert 'id="cal-sample-form"' not in html
    assert 'id="cal-buffer-tbody"' not in html

    assert "Approximate Reference Similarity" in html
    assert "India Spice Intelligence" in html
    assert "Value Screening" in html


def test_exact_state_spice_and_ut_lookups(tmp_path: Path, trained_model_path: Path):
    client, _ = _create_client(tmp_path, trained_model_path)

    # Maharashtra + Turmeric Powder
    mh = client.get("/api/spice-intelligence/catalog?state=Maharashtra&spice=Turmeric+Powder").get_json()
    assert mh["found"] is True
    assert mh["reference"]["variety_or_basis"] == "Sangli/Waigaon turmeric (GI)"
    assert mh["reference"]["reference_category"] == "Regional/GI"
    assert (mh["reference"]["r"], mh["reference"]["g"], mh["reference"]["b"]) == (224, 163, 34)
    assert mh["reference"]["hex"] == "#E0A322"

    # Meghalaya + Turmeric Powder
    ml = client.get("/api/spice-intelligence/catalog?state=Meghalaya&spice=Turmeric+Powder").get_json()
    assert ml["found"] is True
    assert ml["reference"]["variety_or_basis"] == "Lakadong turmeric (GI) - high curcumin, deep orange"
    assert ml["reference"]["reference_category"] == "Regional/GI"
    assert (ml["reference"]["r"], ml["reference"]["g"], ml["reference"]["b"]) == (205, 118, 14)
    assert ml["reference"]["hex"] == "#CD760E"

    # Tamil Nadu + Chilli Powder
    tn = client.get("/api/spice-intelligence/catalog?state=Tamil+Nadu&spice=Chilli+Powder").get_json()
    assert tn["found"] is True
    assert tn["reference"]["variety_or_basis"] == "Ramnad Mundu (GI)"
    assert tn["reference"]["reference_category"] == "Regional/GI"
    assert (tn["reference"]["r"], tn["reference"]["g"], tn["reference"]["b"]) == (178, 50, 30)
    assert tn["reference"]["hex"] == "#B2321E"

    # All 5 spices for Maharashtra + Union Territory check (Delhi)
    for spice in ("Turmeric Powder", "Chilli Powder", "Coriander Powder", "Cumin Powder", "Black Pepper"):
        row = client.get(f"/api/spice-intelligence/catalog?state=Maharashtra&spice={spice.replace(' ', '+')}").get_json()
        assert row["found"] is True
        assert row["reference"]["spice"] == spice

    ut_res = client.get("/api/spice-intelligence/catalog?state=Delhi&spice=Coriander+Powder").get_json()
    assert ut_res["found"] is True
    assert ut_res["reference"]["type"] == "Union Territory"
    assert ut_res["reference"]["reference_category"] == "Generic"


def test_missing_csv_and_missing_state_spice_combination(tmp_path: Path, trained_model_path: Path):
    # 1. Missing CSV file
    empty_ds_root = tmp_path / "missing_ds"
    empty_ds_root.mkdir()
    missing_client, db_missing = _create_client(tmp_path / "m", trained_model_path, custom_dataset_root=empty_ds_root)

    opts = missing_client.get("/api/spice-intelligence/options").get_json()
    assert opts["dataset_available"] is False
    assert opts["states"] == []

    cat_missing = missing_client.get("/api/spice-intelligence/catalog?state=Maharashtra&spice=Turmeric+Powder").get_json()
    assert cat_missing["dataset_available"] is False
    assert cat_missing["found"] is False

    _insert_scan(db_missing, "scan_m1", 1773.0, 1419.0, 1575.0)
    scan_missing = missing_client.post(
        "/api/spice-intelligence/scan",
        json={"state": "Maharashtra", "spice": "Turmeric Powder"},
    ).get_json()
    assert scan_missing["comparison_status"] == "REFERENCE_ROW_MISSING"
    assert scan_missing["comparison"] is None

    # 2. Missing state/spice combination in a partial CSV (never substitutes another state)
    partial_root = tmp_path / "partial_ds"
    (partial_root / "regional").mkdir(parents=True)
    with open(partial_root / "regional" / "india_states_spice_rgb.csv", "w", newline="", encoding="utf-8") as handle:
        w = csv.writer(handle)
        w.writerow(["State_UT", "Type", "Spice", "Variety_or_Basis", "Source_Type", "R", "G", "B", "Hex"])
        w.writerow(["Maharashtra", "State", "Turmeric Powder", "Sangli/Waigaon turmeric (GI)", "Regional/GI variety", "224", "163", "34", "#E0A322"])

    p_client, _ = _create_client(tmp_path / "p", trained_model_path, custom_dataset_root=partial_root)
    miss_combo = p_client.get("/api/spice-intelligence/catalog?state=Meghalaya&spice=Turmeric+Powder").get_json()
    assert miss_combo["dataset_available"] is True
    assert miss_combo["found"] is False
    assert miss_combo["reference"] is None


def test_fresh_scan_stale_scan_outside_tolerance_and_inconclusive_limits(
    tmp_path: Path, trained_model_path: Path
):
    client, db = _create_client(tmp_path, trained_model_path)

    # 1. Stale scan (> 45s) keeps comparison=None (strict guard) and provides stored_preview with level
    old_ts = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
    _insert_scan(db, "scan_old_rgb", 2100.0, 1400.0, 400.0, received_at=old_ts)
    stale = client.post(
        "/api/spice-intelligence/scan",
        json={"state": "Maharashtra", "spice": "Turmeric Powder", "max_age_seconds": 45},
    ).get_json()
    assert stale["is_fresh_scan"] is False
    assert stale["scan_status"] == "STALE_SCAN"
    assert stale["comparison"] is None
    assert stale["stored_preview"] is not None
    assert stale["stored_preview"]["is_historical_preview"] is True
    assert stale["stored_preview"]["match_level"].startswith("Level ")
    assert round(
        stale["stored_preview"]["approximate_reference_similarity_percent"]
        + stale["stored_preview"]["gap_percent"],
        1,
    ) == 100.0

    # 2. Fresh scan within baseline tolerance (near default baseline 1773/1419/1575)
    _insert_scan(db, "scan_within_tol", 1780.0, 1425.0, 1580.0)
    within = client.post(
        "/api/spice-intelligence/scan",
        json={"state": "Delhi", "spice": "Turmeric Powder"},
    ).get_json()
    assert within["is_fresh_scan"] is True
    assert within["comparison_status"] == "APPROXIMATE_COMPARISON_COMPLETE"
    assert within["comparison"]["outside_baseline_tolerance"] is False
    assert within["comparison"]["ml_confidence"] is None
    assert 0.0 <= within["comparison"]["approximate_reference_similarity_percent"] <= 100.0
    assert within["comparison"]["match_level"].startswith("Level ")
    assert round(
        within["comparison"]["approximate_reference_similarity_percent"]
        + within["comparison"]["gap_percent"],
        1,
    ) == 100.0

    # 3. Fresh scan outside baseline tolerance (±5%), e.g. vivid orange-yellow turmeric powder sample
    _insert_scan(db, "scan_outside_tol", 3200.0, 1950.0, 320.0)
    outside = client.post(
        "/api/spice-intelligence/scan",
        json={"state": "Maharashtra", "spice": "Turmeric Powder"},
    ).get_json()
    assert outside["is_fresh_scan"] is True
    assert outside["comparison_status"] == "APPROXIMATE_COMPARISON_COMPLETE"
    assert outside["comparison"]["outside_baseline_tolerance"] is True
    assert outside["comparison"]["tolerance_warning"] is not None
    assert outside["comparison"]["ml_confidence"] is None

    # 4. Sensor reading exceeding calibration limits (dark floor <= 15 or saturated >= 100000) -> INCONCLUSIVE
    _insert_scan(db, "scan_dark_fail", 8.0, 1419.0, 1575.0)
    inc = client.post(
        "/api/spice-intelligence/scan",
        json={"state": "Meghalaya", "spice": "Turmeric Powder"},
    ).get_json()
    assert inc["is_fresh_scan"] is True
    assert inc["comparison_status"] == "INCONCLUSIVE"
    assert inc["headline"] == MSG_INCONCLUSIVE
    assert inc["comparison"] is None
