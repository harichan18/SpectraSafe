"""
SpectraSafe - Colour Calibration, Normalization, CIE Conversion & CIEDE2000 Engine
==================================================================================
Provides:
1. Repeated scan aggregation (median RGB, spread/IQR, CV%).
2. Per-channel dark & matte-white sensor normalization without silent clamping.
3. Regularized empirical 3x3 Colour Correction Matrix (Normalized RGB -> CIE XYZ,
   D65 Y_white=1.0) fitted strictly from measured reference colour chart swatches.
4. Standard CIE 1976 XYZ <-> CIELAB conversion and exact Sharma et al. (2005)
   CIEDE2000 (Delta E 2000) perceptual colour difference calculation.
5. Honest status reporting: marks conversion uncalibrated when reference data
   is missing/insufficient and never fabricates calibration coefficients or
   confidence percentages from distance.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from python.utils import validate_rgb_values


# CIE D65 2-degree standard illuminant white point (Y_n = 1.0)
D65_XN = 0.95047
D65_YN = 1.00000
D65_ZN = 1.08883

CIE_EPSILON = 216.0 / 24389.0  # (6/29)^3
CIE_KAPPA = 24389.0 / 27.0     # (29/3)^3
CIE_DELTA = 6.0 / 29.0

NORM_LOWER_LIMIT = -0.02
NORM_UPPER_LIMIT = 1.05
NORM_SATURATION_LIMIT = 1.25
RAW_SATURATION_LIMIT = 100000.0

# Default TCS3200 sensor baseline reference counts (automatic relative baseline)
RED_BASELINE = 1773.0
GREEN_BASELINE = 1419.0
BLUE_BASELINE = 1575.0
DEFAULT_BASELINE_TOLERANCE_PCT = 5.0
ROLLING_LOCK_TOLERANCE_PCT = 2.5
ROLLING_EMA_ALPHA = 0.1
RELATIVE_PALETTE_MAX_DISTANCE = 0.12

MIN_CHART_REFERENCES_FOR_CCM = 4
MAX_CONDITION_NUMBER = 1000.0
DEFAULT_MAX_MATCH_DELTA_E = 15.0

CALIBRATION_DISCLAIMER = (
    "Sensor baseline calibration provides relative normalization only — "
    "not laboratory colorimeter grade or absolute CIE accuracy."
)


def get_default_baseline_dict() -> dict[str, Any]:
    """Return the default TCS3200 sensor baseline configuration."""
    return {
        "red_baseline": RED_BASELINE,
        "green_baseline": GREEN_BASELINE,
        "blue_baseline": BLUE_BASELINE,
        "tolerance_percent": DEFAULT_BASELINE_TOLERANCE_PCT,
        "rolling_enabled": False,
        "is_default": True,
        "status": "COMPLETE",
        "label": "SENSOR BASELINE CALIBRATION",
    }


def compute_repeated_summary(
    readings: list[tuple[float | int, float | int, float | int]],
) -> dict[str, Any]:
    """
    Validate a list of repeated raw RGB readings and compute median, mean,
    IQR spread, and coefficient of variation per channel.
    """
    if not readings:
        raise ValueError("At least one RGB measurement is required")

    validated = [validate_rgb_values(r, g, b) for r, g, b in readings]
    arr = np.asarray(validated, dtype=float)

    medians = np.median(arr, axis=0)
    means = np.mean(arr, axis=0)
    stds = np.std(arr, axis=0, ddof=0)
    q25 = np.percentile(arr, 25, axis=0)
    q75 = np.percentile(arr, 75, axis=0)
    iqr = q75 - q25
    cv_pct = np.where(means > 0, (stds / means) * 100.0, 0.0)

    latest = validated[-1]
    return {
        "repeat_count": len(validated),
        "raw_readings": [[round(float(r), 3), round(float(g), 3), round(float(b), 3)] for r, g, b in validated],
        "raw_red": round(float(latest[0]), 3),
        "raw_green": round(float(latest[1]), 3),
        "raw_blue": round(float(latest[2]), 3),
        "median_red": round(float(medians[0]), 4),
        "median_green": round(float(medians[1]), 4),
        "median_blue": round(float(medians[2]), 4),
        "iqr": {
            "red": round(float(iqr[0]), 4),
            "green": round(float(iqr[1]), 4),
            "blue": round(float(iqr[2]), 4),
        },
        "cv_percent": {
            "red": round(float(cv_pct[0]), 3),
            "green": round(float(cv_pct[1]), 3),
            "blue": round(float(cv_pct[2]), 3),
        },
    }


def normalize_sensor_reading(
    raw_rgb: tuple[float | int, float | int, float | int],
    dark_ref: tuple[float, float, float] | None,
    white_ref: tuple[float, float, float] | None,
) -> dict[str, Any]:
    """
    Compute per-channel dark/white normalization:
        norm_c = (raw_c - dark_c) / (white_c - dark_c)
    Safely flags missing references, zero/negative denominators, saturation,
    and out-of-range values without silently clamping invalid inputs as valid.
    """
    r_val, g_val, b_val = validate_rgb_values(*raw_rgb)

    if dark_ref is None and white_ref is None:
        return {
            "valid": False,
            "status": "MISSING_REFERENCES",
            "message": "Dark and matte white calibration references are missing.",
            "raw": {"red": r_val, "green": g_val, "blue": b_val},
            "normalized": None,
            "saturated": False,
            "out_of_range": False,
        }
    if dark_ref is None:
        return {
            "valid": False,
            "status": "MISSING_REFERENCES",
            "message": "Dark calibration reference is missing.",
            "raw": {"red": r_val, "green": g_val, "blue": b_val},
            "normalized": None,
            "saturated": False,
            "out_of_range": False,
        }
    if white_ref is None:
        return {
            "valid": False,
            "status": "MISSING_REFERENCES",
            "message": "Matte white calibration reference is missing.",
            "raw": {"red": r_val, "green": g_val, "blue": b_val},
            "normalized": None,
            "saturated": False,
            "out_of_range": False,
        }

    d_r, d_g, d_b = validate_rgb_values(*dark_ref)
    w_r, w_g, w_b = validate_rgb_values(*white_ref)

    denom_r = w_r - d_r
    denom_g = w_g - d_g
    denom_b = w_b - d_b

    if denom_r <= 0.0 or denom_g <= 0.0 or denom_b <= 0.0:
        return {
            "valid": False,
            "status": "INVALID_CALIBRATION_REFERENCES",
            "message": (
                "Invalid dark/white calibration references: matte white median must "
                "exceed dark median on all channels (non-positive denominator)."
            ),
            "raw": {"red": r_val, "green": g_val, "blue": b_val},
            "normalized": None,
            "saturated": False,
            "out_of_range": False,
        }

    norm_r = (r_val - d_r) / denom_r
    norm_g = (g_val - d_g) / denom_g
    norm_b = (b_val - d_b) / denom_b

    raw_saturated = any(x >= RAW_SATURATION_LIMIT for x in (r_val, g_val, b_val))
    norm_saturated = any(x > NORM_SATURATION_LIMIT for x in (norm_r, norm_g, norm_b))
    saturated = raw_saturated or norm_saturated
    below_dark = any(x < NORM_LOWER_LIMIT for x in (norm_r, norm_g, norm_b))
    above_white = any(x > NORM_UPPER_LIMIT for x in (norm_r, norm_g, norm_b))
    out_of_range = saturated or below_dark or above_white

    if saturated:
        status = "SATURATED"
        msg = "Sensor reading exceeds calibration saturation limit."
    elif below_dark and not above_white:
        status = "OUT_OF_RANGE_BELOW_DARK"
        msg = "Sensor reading falls below dark calibration reference."
    elif above_white:
        status = "OUT_OF_RANGE"
        msg = "Sensor reading exceeds matte white calibration reference."
    else:
        status = "OK"
        msg = "Normalized within calibration bounds."

    return {
        "valid": status == "OK",
        "status": status,
        "message": msg,
        "raw": {"red": r_val, "green": g_val, "blue": b_val},
        "normalized": {
            "red": round(float(norm_r), 6),
            "green": round(float(norm_g), 6),
            "blue": round(float(norm_b), 6),
        },
        "saturated": saturated,
        "out_of_range": out_of_range,
    }


def _cie_f(t: float) -> float:
    if t > CIE_EPSILON:
        return math.cbrt(t)
    return (CIE_KAPPA * t + 16.0) / 116.0


def _cie_f_inv(ft: float) -> float:
    if ft > CIE_DELTA:
        return ft ** 3
    return (116.0 * ft - 16.0) / CIE_KAPPA


def xyz_to_lab(x: float, y: float, z: float) -> tuple[float, float, float]:
    """Convert CIE XYZ (D65, Y_n=1.0) to CIELAB (L*, a*, b*)."""
    fx = _cie_f(max(0.0, float(x)) / D65_XN)
    fy = _cie_f(max(0.0, float(y)) / D65_YN)
    fz = _cie_f(max(0.0, float(z)) / D65_ZN)

    l_star = 116.0 * fy - 16.0
    a_star = 500.0 * (fx - fy)
    b_star = 200.0 * (fy - fz)
    return float(l_star), float(a_star), float(b_star)


def lab_to_xyz(l_star: float, a_star: float, b_star: float) -> tuple[float, float, float]:
    """Convert CIELAB (L*, a*, b*) to CIE XYZ (D65, Y_n=1.0)."""
    fy = (float(l_star) + 16.0) / 116.0
    fx = (float(a_star) / 500.0) + fy
    fz = fy - (float(b_star) / 200.0)

    x = D65_XN * _cie_f_inv(fx)
    y = D65_YN * _cie_f_inv(fy)
    z = D65_ZN * _cie_f_inv(fz)
    return float(x), float(y), float(z)


def xyz_to_approx_srgb_hex(x: float, y: float, z: float) -> str:
    """
    Convert calibrated CIE XYZ (D65, Y_n=1.0) to an approximate CSS #RRGGBB string
    purely for visual display in the UI.
    """
    # Standard IEC 61966-2-1 D65 XYZ -> linear sRGB matrix
    r_lin = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    g_lin = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    b_lin = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z

    def compand(c: float) -> int:
        c_clamped = min(1.0, max(0.0, c))
        if c_clamped <= 0.0031308:
            srgb = 12.92 * c_clamped
        else:
            srgb = 1.055 * (c_clamped ** (1.0 / 2.4)) - 0.055
        return int(round(min(255.0, max(0.0, srgb * 255.0))))

    return f"#{compand(r_lin):02x}{compand(g_lin):02x}{compand(b_lin):02x}"


def delta_e_2000(
    lab1: tuple[float, float, float],
    lab2: tuple[float, float, float],
    k_l: float = 1.0,
    k_c: float = 1.0,
    k_h: float = 1.0,
) -> float:
    """
    Exact Sharma, Wu, Dalal (2005) CIEDE2000 colour difference formula.
    """
    l1, a1, b1 = float(lab1[0]), float(lab1[1]), float(lab1[2])
    l2, a2, b2 = float(lab2[0]), float(lab2[1]), float(lab2[2])

    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_bar = 0.5 * (c1 + c2)

    c_bar7 = c_bar ** 7
    pow25_7 = 25.0 ** 7
    g = 0.5 * (1.0 - math.sqrt(c_bar7 / (c_bar7 + pow25_7))) if c_bar > 0.0 else 0.5

    a1_prime = (1.0 + g) * a1
    a2_prime = (1.0 + g) * a2

    c1_prime = math.hypot(a1_prime, b1)
    c2_prime = math.hypot(a2_prime, b2)

    def _hue_angle_deg(b_val: float, a_prime: float) -> float:
        if abs(b_val) < 1e-12 and abs(a_prime) < 1e-12:
            return 0.0
        angle = math.degrees(math.atan2(b_val, a_prime))
        return angle + 360.0 if angle < 0.0 else angle

    h1_prime = _hue_angle_deg(b1, a1_prime)
    h2_prime = _hue_angle_deg(b2, a2_prime)

    delta_l_prime = l2 - l1
    delta_c_prime = c2_prime - c1_prime

    c_prod = c1_prime * c2_prime
    if c_prod < 1e-12:
        delta_h_prime = 0.0
    else:
        diff_h = h2_prime - h1_prime
        if abs(diff_h) <= 180.0:
            delta_h_prime = diff_h
        elif diff_h > 180.0:
            delta_h_prime = diff_h - 360.0
        else:
            delta_h_prime = diff_h + 360.0

    delta_big_h_prime = 2.0 * math.sqrt(c_prod) * math.sin(math.radians(delta_h_prime / 2.0))

    l_bar_prime = 0.5 * (l1 + l2)
    c_bar_prime = 0.5 * (c1_prime + c2_prime)

    if c_prod < 1e-12:
        h_bar_prime = h1_prime + h2_prime
    else:
        sum_h = h1_prime + h2_prime
        if abs(h1_prime - h2_prime) <= 180.0:
            h_bar_prime = 0.5 * sum_h
        elif sum_h < 360.0:
            h_bar_prime = 0.5 * (sum_h + 360.0)
        else:
            h_bar_prime = 0.5 * (sum_h - 360.0)

    t = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar_prime - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar_prime))
        + 0.32 * math.cos(math.radians(3.0 * h_bar_prime + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar_prime - 63.0))
    )

    delta_theta = 30.0 * math.exp(-(((h_bar_prime - 275.0) / 25.0) ** 2))
    c_bar_prime7 = c_bar_prime ** 7
    r_c = 2.0 * math.sqrt(c_bar_prime7 / (c_bar_prime7 + pow25_7)) if c_bar_prime > 0.0 else 0.0

    l_term = (l_bar_prime - 50.0) ** 2
    s_l = 1.0 + (0.015 * l_term) / math.sqrt(20.0 + l_term)
    s_c = 1.0 + 0.045 * c_bar_prime
    s_h = 1.0 + 0.015 * c_bar_prime * t
    r_t = -math.sin(math.radians(2.0 * delta_theta)) * r_c

    term_l = delta_l_prime / (k_l * s_l)
    term_c = delta_c_prime / (k_c * s_c)
    term_h = delta_big_h_prime / (k_h * s_h)

    de2 = (
        term_l ** 2
        + term_c ** 2
        + term_h ** 2
        + r_t * term_c * term_h
    )
    return float(math.sqrt(max(0.0, de2)))


def _aggregate_reference_pair(
    samples: list[dict[str, Any]],
    sample_type: str,
) -> tuple[float, float, float] | None:
    matching = [s for s in samples if s.get("sample_type") == sample_type]
    if not matching:
        return None
    r_vals = [float(s["median_red"]) for s in matching]
    g_vals = [float(s["median_green"]) for s in matching]
    b_vals = [float(s["median_blue"]) for s in matching]
    return (
        float(np.median(r_vals)),
        float(np.median(g_vals)),
        float(np.median(b_vals)),
    )


def build_session_calibration(
    samples: list[dict[str, Any]],
    ridge_alpha: float = 1e-4,
) -> dict[str, Any]:
    """
    Build the complete calibration state for a calibration session:
    - Extract dark and matte white references (median across entries if multiple).
    - Normalize every swatch sample against dark/white references.
    - Fit a regularized 3x3 Normalized RGB -> CIE XYZ matrix if >= 4 non-collinear
      chart-referenced swatches (with ref_l, ref_a, ref_b) exist.
    - Otherwise mark CIE colour conversion strictly uncalibrated.
    """
    dark_ref = _aggregate_reference_pair(samples, "dark_reference")
    white_ref = _aggregate_reference_pair(samples, "white_reference")
    swatches = [s for s in samples if s.get("sample_type") == "swatch"]

    ref_status = "OK"
    ref_message = "Dark and matte white references available."
    if dark_ref is None and white_ref is None:
        ref_status = "MISSING_REFERENCES"
        ref_message = "Dark and matte white references not captured yet."
    elif dark_ref is None:
        ref_status = "MISSING_REFERENCES"
        ref_message = "Dark reference not captured yet."
    elif white_ref is None:
        ref_status = "MISSING_REFERENCES"
        ref_message = "Matte white reference not captured yet."
    elif any(w <= d for w, d in zip(white_ref, dark_ref)):
        ref_status = "INVALID_CALIBRATION_REFERENCES"
        ref_message = "Invalid references: matte white median must exceed dark median on all channels."

    normalized_swatches: list[dict[str, Any]] = []
    chart_norm_rows: list[list[float]] = []
    chart_xyz_rows: list[list[float]] = []
    chart_lab_rows: list[tuple[float, float, float]] = []

    for sw in swatches:
        med_rgb = (
            float(sw["median_red"]),
            float(sw["median_green"]),
            float(sw["median_blue"]),
        )
        norm_res = normalize_sensor_reading(med_rgb, dark_ref, white_ref)
        has_chart_lab = (
            sw.get("ref_l") is not None
            and sw.get("ref_a") is not None
            and sw.get("ref_b") is not None
        )
        entry = {
            **sw,
            "normalization": norm_res,
            "has_chart_lab": bool(has_chart_lab),
            "lab": None,
            "lab_source": "uncalibrated",
        }
        if has_chart_lab:
            lab_tuple = (float(sw["ref_l"]), float(sw["ref_a"]), float(sw["ref_b"]))
            entry["lab"] = lab_tuple
            entry["lab_source"] = "chart_measured"
            if norm_res["valid"] and norm_res["normalized"] is not None:
                n = norm_res["normalized"]
                chart_norm_rows.append([n["red"], n["green"], n["blue"]])
                chart_xyz_rows.append(list(lab_to_xyz(*lab_tuple)))
                chart_lab_rows.append(lab_tuple)
        normalized_swatches.append(entry)

    ccm_matrix: np.ndarray | None = None
    ccm_calibrated = False
    ccm_status = ref_status if ref_status != "OK" else "INSUFFICIENT_CHART_REFERENCES"
    ccm_message = ref_message
    fit_metrics: dict[str, Any] | None = None

    if ref_status == "OK":
        if len(chart_norm_rows) < MIN_CHART_REFERENCES_FOR_CCM:
            ccm_message = (
                f"CIE XYZ/Lab colour conversion is uncalibrated: {len(chart_norm_rows)} of "
                f"{MIN_CHART_REFERENCES_FOR_CCM} required chart-referenced swatches provided."
            )
        else:
            mat_n = np.asarray(chart_norm_rows, dtype=float)
            mat_xyz = np.asarray(chart_xyz_rows, dtype=float)
            cond = float(np.linalg.cond(mat_n))
            if not math.isfinite(cond) or cond > MAX_CONDITION_NUMBER:
                ccm_status = "ILL_CONDITIONED_CHART"
                ccm_message = (
                    "Chart swatch readings are nearly collinear (high condition number); "
                    "capture more spectrally diverse reference swatches."
                )
            else:
                gram = mat_n.T @ mat_n + ridge_alpha * np.eye(3)
                ccm_matrix = np.linalg.solve(gram, mat_n.T @ mat_xyz)
                ccm_calibrated = True
                ccm_status = "CALIBRATED_CCM"
                ccm_message = (
                    f"Empirical 3x3 CIE XYZ/Lab matrix calibrated from {len(chart_norm_rows)} chart swatches."
                )

                # Compute training fit residual Delta E 2000 honestly
                pred_xyz = mat_n @ ccm_matrix
                fit_des = [
                    delta_e_2000(xyz_to_lab(*pred_xyz[i]), chart_lab_rows[i])
                    for i in range(len(chart_norm_rows))
                ]
                fit_metrics = {
                    "chart_swatch_count": len(chart_norm_rows),
                    "condition_number": round(cond, 3),
                    "mean_fit_delta_e_2000": round(float(np.mean(fit_des)), 4),
                    "max_fit_delta_e_2000": round(float(np.max(fit_des)), 4),
                }

                # Project calibrated Lab for any measured swatch that omitted manual chart Lab
                for entry in normalized_swatches:
                    if entry["lab"] is None and entry["normalization"]["valid"]:
                        n = entry["normalization"]["normalized"]
                        xyz = np.array([n["red"], n["green"], n["blue"]], dtype=float) @ ccm_matrix
                        entry["lab"] = xyz_to_lab(float(xyz[0]), float(xyz[1]), float(xyz[2]))
                        entry["lab_source"] = "ccm_projected"

    return {
        "dark_reference": (
            {"red": dark_ref[0], "green": dark_ref[1], "blue": dark_ref[2]}
            if dark_ref is not None
            else None
        ),
        "white_reference": (
            {"red": white_ref[0], "green": white_ref[1], "blue": white_ref[2]}
            if white_ref is not None
            else None
        ),
        "references_valid": ref_status == "OK",
        "reference_status": ref_status,
        "ccm_calibrated": ccm_calibrated,
        "calibration_status": ccm_status,
        "calibration_message": ccm_message,
        "ccm_matrix": ccm_matrix.tolist() if ccm_matrix is not None else None,
        "fit_metrics": fit_metrics,
        "swatch_count": len(swatches),
        "chart_reference_count": len(chart_norm_rows),
        "swatches": normalized_swatches,
        "disclaimer": CALIBRATION_DISCLAIMER,
    }


def recognize_colour(
    raw_rgb: tuple[float | int, float | int, float | int],
    session_calibration: dict[str, Any],
    max_delta_e: float = DEFAULT_MAX_MATCH_DELTA_E,
    scan_id: str | None = None,
) -> dict[str, Any]:
    """
    Normalize a raw sensor reading, convert via calibrated 3x3 CIE matrix when
    available, and match against calibrated reference swatches using CIEDE2000.
    """
    dark_d = session_calibration.get("dark_reference")
    white_d = session_calibration.get("white_reference")
    dark_tuple = (float(dark_d["red"]), float(dark_d["green"]), float(dark_d["blue"])) if dark_d else None
    white_tuple = (float(white_d["red"]), float(white_d["green"]), float(white_d["blue"])) if white_d else None

    norm_res = normalize_sensor_reading(raw_rgb, dark_tuple, white_tuple)
    raw_dict = norm_res["raw"]
    norm_dict = norm_res["normalized"]

    base_response: dict[str, Any] = {
        "scan_id": scan_id,
        "raw_rgb": raw_dict,
        "normalized_rgb": norm_dict,
        "normalization_valid": norm_res["valid"],
        "normalization_status": norm_res["status"],
        "normalization_message": norm_res["message"],
        "approx_xyz": None,
        "approx_lab": None,
        "approx_preview_hex": None,
        "colour_family": "UNKNOWN",
        "closest_shade": "INSUFFICIENT CALIBRATION",
        "matched_sample_id": None,
        "delta_e_2000": None,
        "reliability": "INSUFFICIENT_CALIBRATION",
        "calibration_status": session_calibration.get("calibration_status", "UNVALIDATED"),
        "calibration_message": session_calibration.get("calibration_message", ""),
        "references": [],
        "disclaimer": CALIBRATION_DISCLAIMER,
    }

    if not norm_res["valid"] or norm_dict is None:
        if norm_res["status"] in {"SATURATED", "OUT_OF_RANGE", "OUT_OF_RANGE_BELOW_DARK"}:
            base_response["closest_shade"] = "OUT OF CALIBRATION RANGE"
            base_response["reliability"] = "OUT_OF_RANGE"
            base_response["calibration_status"] = norm_res["status"]
        else:
            base_response["calibration_status"] = norm_res["status"]
        return base_response

    if not session_calibration.get("ccm_calibrated") or session_calibration.get("ccm_matrix") is None:
        base_response["calibration_status"] = session_calibration.get(
            "calibration_status",
            "INSUFFICIENT_CHART_REFERENCES",
        )
        base_response["closest_shade"] = "INSUFFICIENT CALIBRATION"
        base_response["reliability"] = "INSUFFICIENT_CALIBRATION"
        return base_response

    ccm = np.asarray(session_calibration["ccm_matrix"], dtype=float)
    norm_vec = np.array([norm_dict["red"], norm_dict["green"], norm_dict["blue"]], dtype=float)
    xyz = norm_vec @ ccm
    x_val, y_val, z_val = float(xyz[0]), float(xyz[1]), float(xyz[2])
    l_val, a_val, b_val = xyz_to_lab(x_val, y_val, z_val)

    base_response["approx_xyz"] = {
        "x": round(x_val, 5),
        "y": round(y_val, 5),
        "z": round(z_val, 5),
    }
    base_response["approx_lab"] = {
        "L": round(l_val, 3),
        "a": round(a_val, 3),
        "b": round(b_val, 3),
    }
    base_response["approx_preview_hex"] = xyz_to_approx_srgb_hex(x_val, y_val, z_val)
    base_response["calibration_status"] = "CALIBRATED_CCM"

    # Match against session swatches with valid Lab coordinates
    comparisons: list[dict[str, Any]] = []
    for sw in session_calibration.get("swatches", []):
        if sw.get("lab") is None:
            continue
        sw_lab = tuple(float(v) for v in sw["lab"])
        de = delta_e_2000((l_val, a_val, b_val), sw_lab)  # type: ignore[arg-type]
        comparisons.append(
            {
                "sample_id": sw["sample_id"],
                "colour_family": sw["colour_family"],
                "shade_name": sw["shade_name"],
                "lab": {
                    "L": round(sw_lab[0], 3),
                    "a": round(sw_lab[1], 3),
                    "b": round(sw_lab[2], 3),
                },
                "lab_source": sw.get("lab_source", "unknown"),
                "delta_e_2000": round(de, 4),
            }
        )

    comparisons.sort(key=lambda item: item["delta_e_2000"])
    base_response["references"] = comparisons[:6]

    if not comparisons:
        base_response["colour_family"] = "UNKNOWN"
        base_response["closest_shade"] = "INSUFFICIENT CALIBRATION"
        base_response["reliability"] = "INSUFFICIENT_CALIBRATION"
        return base_response

    best = comparisons[0]
    best_de = float(best["delta_e_2000"])
    base_response["delta_e_2000"] = best_de
    base_response["matched_sample_id"] = best["sample_id"]

    if best_de > float(max_delta_e):
        base_response["colour_family"] = "UNKNOWN"
        base_response["closest_shade"] = f"NO RELIABLE MATCH (Nearest: {best['shade_name']})"
        base_response["reliability"] = "NO_RELIABLE_MATCH"
    else:
        base_response["colour_family"] = best["colour_family"]
        base_response["closest_shade"] = best["shade_name"]
        if best_de <= 3.0:
            base_response["reliability"] = "HIGH (Experimental)"
        elif best_de <= 8.0:
            base_response["reliability"] = "MODERATE (Experimental)"
        else:
            base_response["reliability"] = "LOW (Approximate)"

    return base_response


def normalize_with_baseline(
    raw_rgb: tuple[float | int, float | int, float | int],
    baseline: dict[str, Any] | None = None,
    repeated_readings: list[tuple[float | int, float | int, float | int]] | None = None,
) -> dict[str, Any]:
    """
    Normalize a raw sensor reading automatically against the active baseline:
        normalized_c = raw_c / baseline_c
    Also computes per-channel deviation %, ±tolerance stability status, and
    optional median-filtered normalized values across recent repeated readings.
    Never modifies historical raw readings.
    """
    r_val, g_val, b_val = validate_rgb_values(*raw_rgb)
    cfg = baseline or get_default_baseline_dict()
    base_r = float(cfg.get("red_baseline", RED_BASELINE))
    base_g = float(cfg.get("green_baseline", GREEN_BASELINE))
    base_b = float(cfg.get("blue_baseline", BLUE_BASELINE))
    tol_pct = float(cfg.get("tolerance_percent", DEFAULT_BASELINE_TOLERANCE_PCT))

    if base_r <= 0 or base_g <= 0 or base_b <= 0 or not all(math.isfinite(x) for x in (base_r, base_g, base_b)):
        raise ValueError("Baseline reference values must be finite positive numbers")
    if tol_pct <= 0 or not math.isfinite(tol_pct):
        raise ValueError("Tolerance percentage must be a finite positive number")

    norm_r = r_val / base_r
    norm_g = g_val / base_g
    norm_b = b_val / base_b

    dev_r = ((r_val - base_r) / base_r) * 100.0
    dev_g = ((g_val - base_g) / base_g) * 100.0
    dev_b = ((b_val - base_b) / base_b) * 100.0

    # Median filtering over repeated readings when available
    median_raw: dict[str, float] | None = None
    median_norm: dict[str, float] | None = None
    repeatability_cv: dict[str, float] | None = None
    repeat_count = 1
    if repeated_readings and len(repeated_readings) >= 2:
        summary = compute_repeated_summary(repeated_readings)
        repeat_count = summary["repeat_count"]
        mr = float(summary["median_red"])
        mg = float(summary["median_green"])
        mb = float(summary["median_blue"])
        median_raw = {"red": mr, "green": mg, "blue": mb}
        median_norm = {
            "red": round(mr / base_r, 4),
            "green": round(mg / base_g, 4),
            "blue": round(mb / base_b, 4),
        }
        repeatability_cv = summary["cv_percent"]

    saturated = any(x >= RAW_SATURATION_LIMIT for x in (r_val, g_val, b_val))
    within_r = abs(dev_r) <= tol_pct
    within_g = abs(dev_g) <= tol_pct
    within_b = abs(dev_b) <= tol_pct
    all_within_tol = within_r and within_g and within_b

    high_jitter = bool(
        repeatability_cv is not None
        and any(float(repeatability_cv[ch]) > tol_pct for ch in ("red", "green", "blue"))
    )

    if saturated:
        stability_status = "SATURATED"
        stability_warning = "Sensor reading exceeds physical saturation threshold (>= 100000)."
    elif not all_within_tol:
        deviated = [
            f"{name} ({dev:+.2f}%)"
            for name, dev, ok in (("Red", dev_r, within_r), ("Green", dev_g, within_g), ("Blue", dev_b, within_b))
            if not ok
        ]
        stability_status = "OUTSIDE_BASELINE_TOLERANCE"
        stability_warning = (
            f"Deviation exceeds ±{tol_pct:.1f}% baseline tolerance on {', '.join(deviated)}. "
            "Object differs from baseline or sensor drift occurred."
        )
    elif high_jitter:
        stability_status = "NOISY_READINGS"
        stability_warning = (
            f"Within ±{tol_pct:.1f}% baseline, but repeated-scan variation exceeds {tol_pct:.1f}% CV."
        )
    else:
        stability_status = "STABLE"
        stability_warning = f"All channels stable within ±{tol_pct:.1f}% baseline tolerance."

    return {
        "raw": {"red": r_val, "green": g_val, "blue": b_val},
        "baseline": {"red": base_r, "green": base_g, "blue": base_b},
        "tolerance_percent": tol_pct,
        "normalized": {
            "red": round(float(norm_r), 4),
            "green": round(float(norm_g), 4),
            "blue": round(float(norm_b), 4),
        },
        "deviation_percent": {
            "red": round(float(dev_r), 2),
            "green": round(float(dev_g), 2),
            "blue": round(float(dev_b), 2),
        },
        "channel_within_tolerance": {
            "red": within_r,
            "green": within_g,
            "blue": within_b,
        },
        "all_within_baseline_tolerance": all_within_tol,
        "saturated": saturated,
        "repeat_count": repeat_count,
        "median_filtered_raw": median_raw,
        "median_filtered_normalized": median_norm,
        "repeatability_cv_percent": repeatability_cv,
        "stability_status": stability_status,
        "stability_warning": stability_warning,
    }


def maybe_update_rolling_baseline(
    raw_rgb: tuple[float | int, float | int, float | int],
    current_baseline: dict[str, Any],
    rolling_enabled: bool = False,
    repeated_readings: list[tuple[float | int, float | int, float | int]] | None = None,
    alpha: float = ROLLING_EMA_ALPHA,
) -> dict[str, Any]:
    """
    Optional rolling baseline correction.
    Strictly refuses to update from arbitrary objects: only adjusts via gentle EMA
    when rolling_enabled is True AND every channel is already within the tight
    ±2.5% baseline lock band with low jitter.
    """
    if not rolling_enabled:
        return {"updated": False, "baseline": dict(current_baseline), "reason": "Rolling baseline disabled"}

    norm = normalize_with_baseline(raw_rgb, current_baseline, repeated_readings=repeated_readings)
    if norm["saturated"]:
        return {"updated": False, "baseline": dict(current_baseline), "reason": "Rejected saturated reading"}

    devs = norm["deviation_percent"]
    if any(abs(float(devs[ch])) > ROLLING_LOCK_TOLERANCE_PCT for ch in ("red", "green", "blue")):
        return {
            "updated": False,
            "baseline": dict(current_baseline),
            "reason": f"Reading outside ±{ROLLING_LOCK_TOLERANCE_PCT:.1f}% baseline lock; arbitrary object ignored",
        }

    cv = norm.get("repeatability_cv_percent")
    if cv and any(float(cv[ch]) > ROLLING_LOCK_TOLERANCE_PCT for ch in ("red", "green", "blue")):
        return {
            "updated": False,
            "baseline": dict(current_baseline),
            "reason": "Repeated readings too noisy for rolling baseline update",
        }

    r_val, g_val, b_val = norm["raw"]["red"], norm["raw"]["green"], norm["raw"]["blue"]
    new_baseline = dict(current_baseline)
    new_baseline["red_baseline"] = round((1.0 - alpha) * float(current_baseline["red_baseline"]) + alpha * r_val, 2)
    new_baseline["green_baseline"] = round((1.0 - alpha) * float(current_baseline["green_baseline"]) + alpha * g_val, 2)
    new_baseline["blue_baseline"] = round((1.0 - alpha) * float(current_baseline["blue_baseline"]) + alpha * b_val, 2)
    new_baseline["is_default"] = False
    return {"updated": True, "baseline": new_baseline, "reason": "Updated via tight-lock baseline EMA"}


def infer_relative_colour_family(
    norm_rgb: dict[str, float],
    tolerance_percent: float = DEFAULT_BASELINE_TOLERANCE_PCT,
) -> dict[str, Any]:
    """
    Compute relative channel ratios and an approximate relative colour family
    from baseline-normalized sensor counts. Explicitly non-CIE and non-sRGB.
    """
    nr = max(0.0, float(norm_rgb["red"]))
    ng = max(0.0, float(norm_rgb["green"]))
    nb = max(0.0, float(norm_rgb["blue"]))
    total = nr + ng + nb

    if total <= 1e-9:
        return {
            "relative_ratios": {"red": 0.0, "green": 0.0, "blue": 0.0},
            "colour_family": "Dark / Low Reflectance",
            "relative_preview_hex": "#111827",
        }

    ratios = {
        "red": round(nr / total, 4),
        "green": round(ng / total, 4),
        "blue": round(nb / total, 4),
    }

    max_n = max(nr, ng, nb)
    min_n = min(nr, ng, nb)
    chroma_rel = (max_n - min_n) / max(max_n, 1e-6)
    tol_frac = tolerance_percent / 100.0

    # Display-only relative preview swatch (proportional scaling of normalized channels)
    scale = 225.0 / max(max_n, 1e-6)
    pr = int(round(min(255.0, max(0.0, nr * scale))))
    pg = int(round(min(255.0, max(0.0, ng * scale))))
    pb = int(round(min(255.0, max(0.0, nb * scale))))
    preview_hex = f"#{pr:02x}{pg:02x}{pb:02x}"

    if max_n < 0.25:
        family = "Dark / Low Reflectance"
    elif (
        abs(nr - 1.0) <= tol_frac
        and abs(ng - 1.0) <= tol_frac
        and abs(nb - 1.0) <= tol_frac
    ):
        family = "Neutral / Baseline Reference"
    elif chroma_rel <= 0.12:
        mean_n = total / 3.0
        family = "Neutral / Achromatic (Bright)" if mean_n > 1.0 else "Neutral / Achromatic (Dim)"
    elif nr >= ng and nr >= nb:
        if ng >= nb and (nr - ng) < 0.20 * (nr - nb):
            family = "Yellow (Relative)"
        elif ng > nb * 1.15 and (ng - nb) > 0.25 * (nr - nb):
            family = "Orange (Relative)"
        elif nb > ng * 1.10:
            family = "Pink / Magenta (Relative)"
        else:
            family = "Red (Relative)"
    elif ng >= nr and ng >= nb:
        if nr > nb * 1.20 and (ng - nr) < 0.20 * (ng - nb):
            family = "Yellow-Green (Relative)"
        elif nb > nr * 1.15 and (ng - nb) < 0.20 * (ng - nr):
            family = "Cyan / Blue-Green (Relative)"
        else:
            family = "Green (Relative)"
    else:
        if nr > ng * 1.15:
            family = "Violet / Magenta (Relative)"
        elif ng > nr * 1.15 and (nb - ng) < 0.20 * (nb - nr):
            family = "Cyan / Blue-Green (Relative)"
        else:
            family = "Blue (Relative)"

    return {
        "relative_ratios": ratios,
        "colour_family": family,
        "relative_preview_hex": preview_hex,
    }


def recognize_colour_with_baseline(
    raw_rgb: tuple[float | int, float | int, float | int],
    baseline_cfg: dict[str, Any] | None = None,
    session_calibration: dict[str, Any] | None = None,
    repeated_readings: list[tuple[float | int, float | int, float | int]] | None = None,
    max_delta_e: float = DEFAULT_MAX_MATCH_DELTA_E,
    scan_id: str | None = None,
) -> dict[str, Any]:
    """
    Automatic baseline-first colour analysis:
    1. Always normalizes raw_rgb by active sensor baseline (1773 / 1419 / 1575 default).
    2. Applies median filtering if repeated_readings are supplied.
    3. Computes relative ratios and approximate relative colour family.
    4. Uses CIELAB + Delta E 2000 ONLY if valid chart-calibrated CCM exists;
       otherwise checks optional baseline-normalized reference swatches, or returns
       UNKNOWN / UNCALIBRATED for shade without fabricating CIE XYZ/Lab or Delta E.
    """
    cfg = baseline_cfg or get_default_baseline_dict()
    base_norm = normalize_with_baseline(raw_rgb, cfg, repeated_readings=repeated_readings)

    # Use median-filtered normalized values for colour estimation when repeated readings exist
    analysis_norm = base_norm["median_filtered_normalized"] or base_norm["normalized"]
    rel = infer_relative_colour_family(
        analysis_norm,
        tolerance_percent=base_norm["tolerance_percent"],
    )

    result: dict[str, Any] = {
        "scan_id": scan_id,
        "raw_rgb": base_norm["raw"],
        "baseline": base_norm["baseline"],
        "normalized_rgb": base_norm["normalized"],
        "median_filtered_normalized": base_norm["median_filtered_normalized"],
        "repeat_count": base_norm["repeat_count"],
        "deviation_percent": base_norm["deviation_percent"],
        "tolerance_percent": base_norm["tolerance_percent"],
        "all_within_baseline_tolerance": base_norm["all_within_baseline_tolerance"],
        "stability_status": base_norm["stability_status"],
        "stability_warning": base_norm["stability_warning"],
        "relative_ratios": rel["relative_ratios"],
        "relative_preview_hex": rel["relative_preview_hex"],
        "normalization_valid": not base_norm["saturated"],
        "normalization_status": base_norm["stability_status"],
        "normalization_message": base_norm["stability_warning"],
        "approx_xyz": None,
        "approx_lab": None,
        "approx_preview_hex": rel["relative_preview_hex"],
        "colour_family": "UNKNOWN" if base_norm["saturated"] else rel["colour_family"],
        "closest_shade": "SATURATED" if base_norm["saturated"] else "UNKNOWN / UNCALIBRATED",
        "matched_sample_id": None,
        "delta_e_2000": None,
        "relative_palette_distance": None,
        "reliability": (
            "OUT_OF_RANGE"
            if base_norm["saturated"]
            else ("BASELINE_WITHIN_TOLERANCE" if base_norm["all_within_baseline_tolerance"] else "RELATIVE_ONLY_UNCALIBRATED")
        ),
        "calibration_status": "SENSOR_BASELINE_COMPLETE",
        "calibration_message": (
            "Sensor baseline normalization active (relative RGB only — no CIE chart matrix calibrated)."
        ),
        "cie_calibrated": False,
        "references": [],
        "disclaimer": CALIBRATION_DISCLAIMER,
    }

    if base_norm["saturated"]:
        return result

    # Upgrade to CIE Lab / Delta E 2000 ONLY when user explicitly completed full chart calibration
    if session_calibration and session_calibration.get("ccm_calibrated"):
        cie_res = recognize_colour(
            raw_rgb=raw_rgb,
            session_calibration=session_calibration,
            max_delta_e=max_delta_e,
            scan_id=scan_id,
        )
        if cie_res.get("normalization_valid") and cie_res.get("approx_lab") is not None:
            result.update(
                {
                    "approx_xyz": cie_res["approx_xyz"],
                    "approx_lab": cie_res["approx_lab"],
                    "approx_preview_hex": cie_res["approx_preview_hex"] or rel["relative_preview_hex"],
                    "colour_family": cie_res["colour_family"],
                    "closest_shade": cie_res["closest_shade"],
                    "matched_sample_id": cie_res["matched_sample_id"],
                    "delta_e_2000": cie_res["delta_e_2000"],
                    "reliability": cie_res["reliability"],
                    "calibration_status": "CALIBRATED_CCM",
                    "calibration_message": cie_res["calibration_message"],
                    "cie_calibrated": True,
                    "references": cie_res["references"],
                }
            )
            return result

    # Optional relative palette matching if user saved reference swatches in session
    swatches = (session_calibration or {}).get("swatches", [])
    if swatches:
        base_r = float(base_norm["baseline"]["red"])
        base_g = float(base_norm["baseline"]["green"])
        base_b = float(base_norm["baseline"]["blue"])
        nr, ng, nb = float(analysis_norm["red"]), float(analysis_norm["green"]), float(analysis_norm["blue"])

        palette_matches: list[dict[str, Any]] = []
        for sw in swatches:
            sw_nr = float(sw["median_red"]) / base_r
            sw_ng = float(sw["median_green"]) / base_g
            sw_nb = float(sw["median_blue"]) / base_b
            dist = math.sqrt((nr - sw_nr) ** 2 + (ng - sw_ng) ** 2 + (nb - sw_nb) ** 2)
            palette_matches.append(
                {
                    "sample_id": sw["sample_id"],
                    "colour_family": sw["colour_family"],
                    "shade_name": sw["shade_name"],
                    "norm_rgb": {
                        "red": round(sw_nr, 4),
                        "green": round(sw_ng, 4),
                        "blue": round(sw_nb, 4),
                    },
                    "lab": None,
                    "lab_source": "baseline_relative",
                    "relative_distance": round(dist, 4),
                    "delta_e_2000": None,
                }
            )
        palette_matches.sort(key=lambda x: x["relative_distance"])
        result["references"] = palette_matches[:6]
        best = palette_matches[0]
        result["relative_palette_distance"] = best["relative_distance"]
        if best["relative_distance"] <= RELATIVE_PALETTE_MAX_DISTANCE:
            result["colour_family"] = best["colour_family"]
            result["closest_shade"] = best["shade_name"]
            result["matched_sample_id"] = best["sample_id"]
            result["reliability"] = "RELATIVE_PALETTE_MATCH"
            result["calibration_status"] = "SENSOR_BASELINE_WITH_PALETTE"
            result["calibration_message"] = (
                "Matched against measured baseline-normalized swatch palette (no CIE XYZ/Lab chart)."
            )
        else:
            result["closest_shade"] = "UNKNOWN / UNCALIBRATED"
            result["reliability"] = "NO_RELIABLE_PALETTE_MATCH"

    return result
