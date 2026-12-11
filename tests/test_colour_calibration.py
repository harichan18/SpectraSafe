"""Comprehensive tests for Colour Calibration, Normalization, CIELAB/CIEDE2000, and APIs."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import numpy as np
import pytest

from python.app import create_app
from python.colour_calibration import (
    BLUE_BASELINE,
    GREEN_BASELINE,
    RED_BASELINE,
    build_session_calibration,
    compute_repeated_summary,
    delta_e_2000,
    get_default_baseline_dict,
    lab_to_xyz,
    maybe_update_rolling_baseline,
    normalize_sensor_reading,
    normalize_with_baseline,
    recognize_colour,
    recognize_colour_with_baseline,
    xyz_to_lab,
)
from python.config import load_config
from python.database import SpectraSafeDatabase


# Synthetic physical sensor sensitivity matrix used ONLY in tests to simulate
# reproducible synthetic sensor responses from known CIE XYZ swatches.
TEST_SENSOR_FROM_XYZ = np.array(
    [
        [1.15, -0.25, 0.05],
        [-0.35, 1.30, 0.10],
        [0.05, -0.15, 1.05],
    ],
    dtype=float,
)
TEST_DARK = (120.0, 95.0, 110.0)
TEST_WHITE = (2120.0, 1895.0, 2010.0)


def _simulate_sensor_counts_from_lab(lab: tuple[float, float, float]) -> tuple[float, float, float]:
    xyz = np.asarray(lab_to_xyz(*lab), dtype=float)
    norm_rgb = xyz @ TEST_SENSOR_FROM_XYZ
    raw = [
        TEST_DARK[i] + norm_rgb[i] * (TEST_WHITE[i] - TEST_DARK[i])
        for i in range(3)
    ]
    return float(raw[0]), float(raw[1]), float(raw[2])


def test_ciede2000_matches_sharma_2005_reference_pair():
    # Published Sharma, Wu, Dalal (2005) Pair 1:
    # Lab1=(50.0, 2.6772, -79.7751), Lab2=(50.0, 0.0, -82.7485) -> Delta E 2000 = 2.0425
    de = delta_e_2000((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485))
    assert abs(de - 2.0425) < 1e-4

    # Round-trip XYZ <-> Lab
    x, y, z = lab_to_xyz(62.5, 42.0, 18.0)
    l2, a2, b2 = xyz_to_lab(x, y, z)
    assert abs(l2 - 62.5) < 1e-6
    assert abs(a2 - 42.0) < 1e-6
    assert abs(b2 - 18.0) < 1e-6


def test_normalization_handles_missing_invalid_zero_denom_and_out_of_range():
    # Missing references
    res_missing = normalize_sensor_reading((1000, 900, 950), None, TEST_WHITE)
    assert res_missing["valid"] is False
    assert res_missing["status"] == "MISSING_REFERENCES"
    assert res_missing["normalized"] is None

    # Zero denominator (white == dark)
    res_zero = normalize_sensor_reading((1000, 900, 950), (100, 100, 100), (100, 1000, 1000))
    assert res_zero["valid"] is False
    assert res_zero["status"] == "INVALID_CALIBRATION_REFERENCES"

    # Negative denominator (white < dark)
    res_neg = normalize_sensor_reading((1000, 900, 950), (500, 500, 500), (400, 1500, 1500))
    assert res_neg["valid"] is False
    assert res_neg["status"] == "INVALID_CALIBRATION_REFERENCES"

    # Below dark reference (must NOT be silently clamped and marked valid)
    res_below = normalize_sensor_reading((20, 90, 100), TEST_DARK, TEST_WHITE)
    assert res_below["valid"] is False
    assert res_below["status"] == "OUT_OF_RANGE_BELOW_DARK"
    assert res_below["out_of_range"] is True
    assert res_below["normalized"]["red"] < 0

    # Above white reference
    res_above = normalize_sensor_reading((2400, 1800, 1900), TEST_DARK, TEST_WHITE)
    assert res_above["valid"] is False
    assert res_above["status"] == "OUT_OF_RANGE"
    assert res_above["out_of_range"] is True
    assert res_above["normalized"]["red"] > 1.05

    # Saturated raw sensor reading
    res_sat = normalize_sensor_reading((120000, 1500, 1600), TEST_DARK, TEST_WHITE)
    assert res_sat["valid"] is False
    assert res_sat["status"] == "SATURATED"
    assert res_sat["saturated"] is True


def test_uncalibrated_conversion_when_chart_lab_missing():
    samples = [
        {
            "sample_id": "DARK_1",
            "sample_type": "dark_reference",
            "colour_family": "Dark",
            "shade_name": "Dark",
            "median_red": 120.0,
            "median_green": 95.0,
            "median_blue": 110.0,
        },
        {
            "sample_id": "WHITE_1",
            "sample_type": "white_reference",
            "colour_family": "White",
            "shade_name": "White",
            "median_red": 2120.0,
            "median_green": 1895.0,
            "median_blue": 2010.0,
        },
        {
            "sample_id": "RED_NO_LAB",
            "sample_type": "swatch",
            "colour_family": "Red",
            "shade_name": "Red",
            "median_red": 1200.0,
            "median_green": 300.0,
            "median_blue": 320.0,
            "ref_l": None,
            "ref_a": None,
            "ref_b": None,
        },
    ]

    cal = build_session_calibration(samples)
    assert cal["references_valid"] is True
    assert cal["ccm_calibrated"] is False
    assert cal["calibration_status"] == "INSUFFICIENT_CHART_REFERENCES"

    rec = recognize_colour((1150, 310, 330), cal, scan_id="scan_uncal_1")
    assert rec["normalization_valid"] is True
    assert rec["approx_lab"] is None
    assert rec["delta_e_2000"] is None
    assert rec["colour_family"] == "UNKNOWN"
    assert rec["closest_shade"] == "INSUFFICIENT CALIBRATION"


def test_full_calibration_recognition_across_pink_shades_colors_and_unseen():
    # Reference swatches covering Red, Green, Blue, Yellow, Orange, and 3 distinct Pink shades
    swatch_specs = [
        ("RED_01", "Red", "Crimson Red", (42.0, 58.0, 35.0)),
        ("GREEN_01", "Green", "Leaf Green", (55.0, -45.0, 32.0)),
        ("BLUE_01", "Blue", "Cobalt Blue", (38.0, 12.0, -52.0)),
        ("YELLOW_01", "Yellow", "Canary Yellow", (84.0, -4.0, 72.0)),
        ("ORANGE_01", "Orange", "Tangerine Orange", (66.0, 40.0, 62.0)),
        ("PINK_ROSE", "Pink", "Rose Pink", (62.0, 44.0, 6.0)),
        ("PINK_PASTEL", "Pink", "Pastel Pink", (80.0, 22.0, 4.0)),
        ("PINK_MAGENTA", "Pink", "Magenta Pink", (52.0, 62.0, -14.0)),
    ]

    samples: list[dict] = [
        {
            "sample_id": "DARK_REF",
            "sample_type": "dark_reference",
            "colour_family": "Dark",
            "shade_name": "Dark Reference",
            **compute_repeated_summary([
                (119, 94, 111),
                (120, 95, 110),
                (121, 96, 109),
            ]),
        },
        {
            "sample_id": "WHITE_REF",
            "sample_type": "white_reference",
            "colour_family": "White",
            "shade_name": "Matte White",
            **compute_repeated_summary([
                (2118, 1894, 2009),
                (2120, 1895, 2010),
                (2122, 1896, 2011),
            ]),
        },
    ]

    for sid, family, shade, lab in swatch_specs:
        r0, g0, b0 = _simulate_sensor_counts_from_lab(lab)
        repeated = [(r0 - 2.0, g0 + 1.5, b0 - 1.0), (r0, g0, b0), (r0 + 2.0, g0 - 1.5, b0 + 1.0)]
        summary = compute_repeated_summary(repeated)
        samples.append(
            {
                "sample_id": sid,
                "sample_type": "swatch",
                "colour_family": family,
                "shade_name": shade,
                **summary,
                "ref_l": lab[0],
                "ref_a": lab[1],
                "ref_b": lab[2],
            }
        )

    cal = build_session_calibration(samples)
    assert cal["ccm_calibrated"] is True
    assert cal["calibration_status"] == "CALIBRATED_CCM"
    assert cal["fit_metrics"]["mean_fit_delta_e_2000"] < 0.2

    # Independent physical test readings (with small optical perturbation) for every color + pink shades
    for sid, expected_family, expected_shade, lab in swatch_specs:
        r_test, g_test, b_test = _simulate_sensor_counts_from_lab((lab[0] + 0.6, lab[1] - 0.8, lab[2] + 0.7))
        rec = recognize_colour((r_test, g_test, b_test), cal, scan_id=f"test_{sid}")
        assert rec["colour_family"] == expected_family
        assert rec["closest_shade"] == expected_shade
        assert rec["delta_e_2000"] < 2.5
        assert "HIGH" in rec["reliability"]

    # Unseen colour (Deep Cyan / Teal far away from all calibrated swatches) -> UNKNOWN
    unseen_raw = _simulate_sensor_counts_from_lab((65.0, -48.0, -32.0))
    unseen_rec = recognize_colour(unseen_raw, cal, max_delta_e=15.0, scan_id="test_unseen")
    assert unseen_rec["colour_family"] == "UNKNOWN"
    assert unseen_rec["reliability"] == "NO_RELIABLE_MATCH"
    assert unseen_rec["delta_e_2000"] > 15.0

    # Reading outside calibration limits (above matte white) -> OUT_OF_RANGE
    oob_rec = recognize_colour((2600, 2400, 2500), cal, scan_id="test_oob")
    assert oob_rec["colour_family"] == "UNKNOWN"
    assert oob_rec["reliability"] == "OUT_OF_RANGE"
    assert oob_rec["delta_e_2000"] is None


def test_calibration_api_end_to_end_and_turmeric_isolation(tmp_path: Path, trained_model_path: Path):
    db_path = tmp_path / "cal_api.db"
    cfg = load_config()
    app = create_app(db_path=db_path, model_path=trained_model_path, config=cfg)
    app.config["TESTING"] = True
    client = app.test_client()

    # Routes render cleanly
    assert client.get("/calibration").status_code == 200
    assert client.get("/india").status_code == 200

    # Insert one live ESP32 scan (simulating MQTT input)
    db = SpectraSafeDatabase(db_path)
    pink_raw = _simulate_sensor_counts_from_lab((62.0, 44.0, 6.0))
    db.insert_scan(
        {
            "scan_id": "esp32_pink_1",
            "device_id": "SpectraSafe_01",
            "red": pink_raw[0],
            "green": pink_raw[1],
            "blue": pink_raw[2],
            "prediction": "OUT OF TRAINING RANGE — CALIBRATION REQUIRED",
            "predicted_label": None,
            "validation_status": "NOT_LAB_VALIDATED",
            "in_distribution": False,
            "mqtt_status": "PUBLISHED",
        }
    )

    # Save Dark, White, and 4+ chart swatches via Calibration POST API
    session_id = "cal_test_01"
    assert client.post(
        "/api/calibration/samples",
        json={
            "calibration_session_id": session_id,
            "sample_id": "DARK_01",
            "sample_type": "dark_reference",
            "readings": [[119, 95, 110], [120, 95, 111], [121, 94, 109]],
        },
    ).status_code == 201

    assert client.post(
        "/api/calibration/samples",
        json={
            "calibration_session_id": session_id,
            "sample_id": "WHITE_01",
            "sample_type": "white_reference",
            "readings": [[2120, 1895, 2010], [2119, 1894, 2009], [2121, 1896, 2011]],
        },
    ).status_code == 201

    chart_swatches = [
        ("SW_RED", "Red", "Crimson Red", (42.0, 58.0, 35.0)),
        ("SW_GREEN", "Green", "Leaf Green", (55.0, -45.0, 32.0)),
        ("SW_BLUE", "Blue", "Cobalt Blue", (38.0, 12.0, -52.0)),
        ("SW_YELLOW", "Yellow", "Canary Yellow", (84.0, -4.0, 72.0)),
        ("SW_PINK", "Pink", "Rose Pink", (62.0, 44.0, 6.0)),
    ]
    for sid, fam, shade, lab in chart_swatches:
        r0, g0, b0 = _simulate_sensor_counts_from_lab(lab)
        res = client.post(
            "/api/calibration/samples",
            json={
                "calibration_session_id": session_id,
                "sample_id": sid,
                "sample_type": "swatch",
                "colour_family": fam,
                "shade_name": shade,
                "readings": [[r0, g0, b0], [r0 + 1, g0 - 1, b0 + 1]],
                "ref_l": lab[0],
                "ref_a": lab[1],
                "ref_b": lab[2],
            },
        )
        assert res.status_code == 201

    # Duplicate sample_id rejected with 409
    dup_res = client.post(
        "/api/calibration/samples",
        json={
            "calibration_session_id": session_id,
            "sample_id": "SW_PINK",
            "sample_type": "swatch",
            "colour_family": "Pink",
            "shade_name": "Rose Pink",
            "readings": [[1000, 800, 900]],
        },
    )
    assert dup_res.status_code == 409

    # Live colour recognition matches the Rose Pink scan
    rec_latest = client.get(f"/api/colour/recognize-latest?session_id={session_id}").get_json()
    assert rec_latest["has_scan"] is True
    assert rec_latest["calibration_status"] == "CALIBRATED_CCM"
    assert rec_latest["recognition"]["colour_family"] == "Pink"
    assert rec_latest["recognition"]["closest_shade"] == "Rose Pink"
    assert rec_latest["recognition"]["delta_e_2000"] < 0.5

    # Record into colour_recognition_history
    post_rec = client.post(
        "/api/colour/recognize",
        json={"calibration_session_id": session_id, "save_history": True},
    )
    assert post_rec.status_code == 200
    assert post_rec.get_json()["history_id"] is not None

    hist_data = client.get("/api/colour/history").get_json()
    assert len(hist_data["history"]) == 1
    assert hist_data["history"][0]["colour_family"] == "Pink"

    # Export calibration CSV
    export_res = client.get(f"/api/calibration/export?session_id={session_id}")
    assert export_res.status_code == 200
    csv_rows = list(csv.DictReader(io.StringIO(export_res.get_data(as_text=True))))
    assert len(csv_rows) == 7
    assert csv_rows[0]["calibration_session_id"] == session_id

    # Turmeric screening scan table & ML stats stay isolated (still only 1 turmeric scan)
    assert db.count_scans() == 1
    assert client.get("/api/statistics").get_json()["total_scans"] == 1


def test_automatic_baseline_cases_a_b_c_and_rolling_safety():
    baseline = get_default_baseline_dict()
    assert RED_BASELINE == 1773.0
    assert GREEN_BASELINE == 1315.0
    assert BLUE_BASELINE == 4090.0
    assert baseline["status"] == "COMPLETE"

    # Case A: Exact baseline R=1773, G=1315, B=4090 -> 1.000, 1.000, 1.000
    case_a = recognize_colour_with_baseline((1773, 1315, 4090), baseline_cfg=baseline, scan_id="case_a")
    assert case_a["normalized_rgb"] == {"red": 1.0, "green": 1.0, "blue": 1.0}
    assert case_a["deviation_percent"] == {"red": 0.0, "green": 0.0, "blue": 0.0}
    assert case_a["stability_status"] == "STABLE"
    assert case_a["calibration_status"] == "SENSOR_BASELINE_COMPLETE"
    assert case_a["colour_family"] == "Neutral / Baseline Reference"
    assert case_a["approx_lab"] is None
    assert case_a["delta_e_2000"] is None

    # Case B: Small variation near baseline R=1800, G=1330, B=4120
    case_b = recognize_colour_with_baseline((1800, 1330, 4120), baseline_cfg=baseline, scan_id="case_b")
    assert abs(case_b["normalized_rgb"]["red"] - (1800.0 / 1773.0)) < 1e-3
    assert abs(case_b["normalized_rgb"]["green"] - (1330.0 / 1315.0)) < 1e-3
    assert abs(case_b["normalized_rgb"]["blue"] - (4120.0 / 4090.0)) < 1e-3
    assert case_b["all_within_baseline_tolerance"] is True
    assert case_b["stability_status"] == "STABLE"

    # Case C: Reading significantly different from baseline must NOT force baseline match
    case_c = recognize_colour_with_baseline((3200, 1100, 900), baseline_cfg=baseline, scan_id="case_c")
    assert abs(case_c["normalized_rgb"]["red"] - (3200.0 / 1773.0)) < 1e-3
    assert abs(case_c["normalized_rgb"]["green"] - (1100.0 / 1315.0)) < 1e-3
    assert abs(case_c["normalized_rgb"]["blue"] - (900.0 / 4090.0)) < 1e-3
    assert case_c["all_within_baseline_tolerance"] is False
    assert case_c["stability_status"] == "OUTSIDE_BASELINE_TOLERANCE"
    assert case_c["colour_family"] != "Neutral / Baseline Reference"
    assert case_c["closest_shade"] == "UNKNOWN / UNCALIBRATED"
    assert case_c["approx_lab"] is None
    assert case_c["delta_e_2000"] is None

    # Median filtering resists a single noisy outlier in repeated scans
    med_res = normalize_with_baseline(
        (2500, 2500, 4500),
        baseline=baseline,
        repeated_readings=[(1770, 1312, 4085), (1773, 1315, 4090), (2500, 2500, 4500)],
    )
    assert med_res["median_filtered_normalized"] == {"red": 1.0, "green": 1.0, "blue": 1.0}

    # Rolling baseline must REFUSE to update from arbitrary Case C object
    roll_c = maybe_update_rolling_baseline((3200, 1100, 900), baseline, rolling_enabled=True)
    assert roll_c["updated"] is False
    assert roll_c["baseline"]["red_baseline"] == 1773.0

    # Rolling baseline updates gently only inside tight ±2.5% baseline lock
    roll_b = maybe_update_rolling_baseline((1800, 1330, 4120), baseline, rolling_enabled=True)
    assert roll_b["updated"] is True
    assert 1773.0 < roll_b["baseline"]["red_baseline"] < 1800.0


def test_baseline_api_works_on_startup_without_manual_calibration(tmp_path: Path, trained_model_path: Path):
    db_path = tmp_path / "base_api.db"
    cfg = load_config()
    app = create_app(db_path=db_path, model_path=trained_model_path, config=cfg)
    app.config["TESTING"] = True
    client = app.test_client()

    # Baseline initialized COMPLETE automatically on startup
    b_res = client.get("/api/calibration/baseline")
    assert b_res.status_code == 200
    b_data = b_res.get_json()
    assert b_data["baseline"]["status"] == "COMPLETE"
    assert b_data["baseline"]["red_baseline"] == 1773.0
    assert b_data["baseline"]["green_baseline"] == 1315.0
    assert b_data["baseline"]["blue_baseline"] == 4090.0
    assert b_data["baseline"]["tolerance_percent"] == 5.0

    # Insert raw scan (must never be overwritten by normalization)
    db = SpectraSafeDatabase(db_path)
    db.insert_scan(
        {
            "scan_id": "base_scan_1",
            "device_id": "SpectraSafe_01",
            "red": 1800,
            "green": 1330,
            "blue": 4120,
            "prediction": "OUT OF TRAINING RANGE — CALIBRATION REQUIRED",
            "predicted_label": None,
            "validation_status": "NOT_LAB_VALIDATED",
            "in_distribution": False,
            "mqtt_status": "PUBLISHED",
        }
    )

    rec = client.get("/api/colour/recognize-latest").get_json()
    assert rec["has_scan"] is True
    assert rec["calibration_status"] == "SENSOR_BASELINE_COMPLETE"
    assert rec["recognition"]["stability_status"] == "STABLE"
    assert rec["recognition"]["closest_shade"] == "UNKNOWN / UNCALIBRATED"
    assert db.get_latest_scan()["red"] == 1800.0

    # Manual baseline edit & Reset to Default
    edit_res = client.post(
        "/api/calibration/baseline",
        json={"red_baseline": 1850, "green_baseline": 1500, "blue_baseline": 1650, "tolerance_percent": 6.0},
    )
    assert edit_res.status_code == 200
    assert edit_res.get_json()["baseline"]["red_baseline"] == 1850.0
    assert edit_res.get_json()["baseline"]["is_default"] is False

    reset_res = client.post("/api/calibration/baseline/reset")
    assert reset_res.status_code == 200
    assert reset_res.get_json()["baseline"]["red_baseline"] == 1773.0
    assert reset_res.get_json()["baseline"]["green_baseline"] == 1315.0
    assert reset_res.get_json()["baseline"]["blue_baseline"] == 4090.0
    assert reset_res.get_json()["baseline"]["is_default"] is True


def test_legacy_default_migration_and_custom_baseline_preservation(tmp_path: Path):
    # Legacy untouched default (1773 / 1419 / 1575 with is_default=1) migrates cleanly to 1773 / 1315 / 4090
    legacy_db_path = tmp_path / "legacy_default.db"
    db_legacy = SpectraSafeDatabase(legacy_db_path)
    db_legacy.set_baseline_config(1773.0, 1419.0, 1575.0, tolerance_percent=5.0, is_default=True)
    reopened_legacy = SpectraSafeDatabase(legacy_db_path)
    migrated = reopened_legacy.get_baseline_config()
    assert migrated["red_baseline"] == 1773.0
    assert migrated["green_baseline"] == 1315.0
    assert migrated["blue_baseline"] == 4090.0
    assert migrated["is_default"] is True

    # User-customized baseline persists untouched across restarts
    custom_db_path = tmp_path / "custom_user.db"
    db_custom = SpectraSafeDatabase(custom_db_path)
    db_custom.set_baseline_config(1900.0, 1450.0, 3900.0, tolerance_percent=7.5, is_default=False)
    reopened_custom = SpectraSafeDatabase(custom_db_path)
    preserved = reopened_custom.get_baseline_config()
    assert preserved["red_baseline"] == 1900.0
    assert preserved["green_baseline"] == 1450.0
    assert preserved["blue_baseline"] == 3900.0
    assert preserved["tolerance_percent"] == 7.5
    assert preserved["is_default"] is False

