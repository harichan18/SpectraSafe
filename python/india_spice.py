"""India Spice Intelligence — Regional Spice RGB Reference & TCS3200 Exploratory Comparison.

Uses ``dataset/regional/india_states_spice_rgb.csv`` (imported cleanly into SQLite
``india_spice_references``) as the primary reference dataset:
- Validates all required columns (State_UT, Type, Spice, Variety_or_Basis, Source_Type, R, G, B, Hex).
- Calculates all dataset counts dynamically from the imported file (never hardcoded).
- Normalizes live TCS3200 frequency counts using default/active hardware baseline
  (RED=1773, GREEN=1315, BLUE=4090).
- Performs an explicit exploratory relative-chromaticity comparison between normalized
  TCS3200 proportions and normalized 8-bit CSV RGB proportions, clearly stating
  sensor-response assumptions and refusing comparison when outside physical sensor limits.
"""

from __future__ import annotations

import csv
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from python.colour_calibration import (
    BLUE_BASELINE,
    DEFAULT_BASELINE_TOLERANCE_PCT,
    GREEN_BASELINE,
    RED_BASELINE,
    normalize_with_baseline,
)
from python.utils import utc_now_iso

__all__ = [
    "REQUIRED_CSV_COLUMNS",
    "DEFAULT_CSV_RELATIVE_PATH",
    "DEFAULT_STALE_SCAN_SECONDS",
    "MSG_INCONCLUSIVE",
    "INDIA_SPICE_DISCLAIMER",
    "resolve_spice_csv_path",
    "load_spice_rgb_dataset",
    "get_spice_options",
    "inspect_spice_selection",
    "evaluate_spice_scan",
]

REQUIRED_CSV_COLUMNS = (
    "State_UT",
    "Type",
    "Spice",
    "Variety_or_Basis",
    "Source_Type",
    "R",
    "G",
    "B",
    "Hex",
)

DEFAULT_CSV_RELATIVE_PATH = Path("regional") / "india_states_spice_rgb.csv"
DEFAULT_STALE_SCAN_SECONDS = 45.0
MSG_INCONCLUSIVE = "INCONCLUSIVE — SENSOR CALIBRATION REQUIRED"

INDIA_SPICE_DISCLAIMER = (
    "NOT_LAB_VALIDATED — Experimental optical screening only. CSV R/G/B values are 8-bit (0-255) "
    "references whereas TCS3200 outputs frequency counts; Approximate Reference Similarity is exploratory "
    "chromaticity proximity, NOT laboratory colorimetry, ML confidence, or adulteration detection."
)

_HEX_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SPICE_ORDER = (
    "Turmeric Powder",
    "Chilli Powder",
    "Coriander Powder",
    "Cumin Powder",
    "Black Pepper",
)


def resolve_spice_csv_path(dataset_root: Path) -> Path:
    """Return the path to the regional spice RGB CSV inside the project dataset directory."""
    return Path(dataset_root) / DEFAULT_CSV_RELATIVE_PATH


def _classify_source_type(source_type: str) -> str:
    lowered = source_type.strip().casefold()
    if lowered.startswith("generic"):
        return "Generic"
    if lowered.startswith("regional") or "regional/gi" in lowered:
        return "Regional/GI"
    return "Generic"


def _channel_proportions(r: float, g: float, b: float) -> tuple[float, float, float] | None:
    total = float(r) + float(g) + float(b)
    if total <= 1e-9 or any(v < 0 or not math.isfinite(v) for v in (r, g, b)):
        return None
    return (round(r / total, 6), round(g / total, 6), round(b / total, 6))


def _proportional_preview_hex(r: float, g: float, b: float) -> str:
    max_ch = max(float(r), float(g), float(b), 1e-6)
    pr = int(round(min(255.0, max(0.0, (float(r) / max_ch) * 230.0))))
    pg = int(round(min(255.0, max(0.0, (float(g) / max_ch) * 230.0))))
    pb = int(round(min(255.0, max(0.0, (float(b) / max_ch) * 230.0))))
    return f"#{pr:02X}{pg:02X}{pb:02X}"


def load_spice_rgb_dataset(csv_path: Path) -> dict[str, Any]:
    """
    Read and validate ``india_states_spice_rgb.csv``, returning preserved rows and
    dynamically calculated counts (never hardcoded).
    """
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Regional spice RGB reference CSV not found: {path}")

    with open(path, "r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV file '{path.name}' has no header row.")

        headers = [h.strip() for h in reader.fieldnames if h is not None]
        missing_cols = [col for col in REQUIRED_CSV_COLUMNS if col not in headers]
        if missing_cols:
            raise ValueError(
                f"CSV file '{path.name}' missing required columns: {', '.join(missing_cols)}"
            )

        rows: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for line_num, raw in enumerate(reader, start=2):
            if not raw:
                continue
            state_ut = str(raw.get("State_UT") or "").strip()
            state_type = str(raw.get("Type") or "").strip()
            spice = str(raw.get("Spice") or "").strip()
            variety = str(raw.get("Variety_or_Basis") or "").strip()
            source_type = str(raw.get("Source_Type") or "").strip()
            hex_val = str(raw.get("Hex") or "").strip().upper()

            if not all((state_ut, state_type, spice, variety, source_type)):
                raise ValueError(f"CSV line {line_num} has empty required text field(s).")
            if not _HEX_PATTERN.match(hex_val):
                raise ValueError(f"CSV line {line_num} has invalid Hex colour '{hex_val}'.")

            try:
                r_val = int(round(float(str(raw.get("R") or "").strip())))
                g_val = int(round(float(str(raw.get("G") or "").strip())))
                b_val = int(round(float(str(raw.get("B") or "").strip())))
            except ValueError as exc:
                raise ValueError(f"CSV line {line_num} has non-numeric R/G/B value.") from exc

            if any(ch < 0 or ch > 255 for ch in (r_val, g_val, b_val)):
                raise ValueError(f"CSV line {line_num} RGB value out of 8-bit [0, 255] bounds.")

            key = (state_ut.casefold(), spice.casefold())
            if key in seen_keys:
                raise ValueError(f"Duplicate State_UT + Spice entry at CSV line {line_num}: {state_ut} / {spice}")
            seen_keys.add(key)

            proportions = _channel_proportions(r_val, g_val, b_val)
            rows.append(
                {
                    "state_ut": state_ut,
                    "type": state_type,
                    "spice": spice,
                    "variety_or_basis": variety,
                    "source_type": source_type,
                    "reference_category": _classify_source_type(source_type),
                    "r": r_val,
                    "g": g_val,
                    "b": b_val,
                    "hex": hex_val,
                    "proportions": proportions,
                }
            )

    if not rows:
        raise ValueError(f"CSV file '{path.name}' contains zero valid reference rows.")

    unique_states = {r["state_ut"]: r["type"] for r in rows}
    states_list = [
        {"name": name, "type": unique_states[name]}
        for name in sorted(unique_states.keys())
    ]

    unique_spices = list(dict.fromkeys(r["spice"] for r in rows))
    ordered_spices = sorted(
        unique_spices,
        key=lambda sp: (_SPICE_ORDER.index(sp) if sp in _SPICE_ORDER else len(_SPICE_ORDER), sp),
    )

    regional_gi_count = sum(1 for r in rows if r["reference_category"] == "Regional/GI")
    generic_count = sum(1 for r in rows if r["reference_category"] == "Generic")
    state_count = sum(1 for t in unique_states.values() if t.casefold() == "state")
    ut_count = sum(1 for t in unique_states.values() if t.casefold() != "state")

    summary = {
        "csv_file": str(path.name),
        "total_records": len(rows),
        "state_ut_count": len(unique_states),
        "state_count": state_count,
        "ut_count": ut_count,
        "spice_count": len(ordered_spices),
        "regional_gi_count": regional_gi_count,
        "generic_count": generic_count,
    }

    return {
        "rows": rows,
        "states": states_list,
        "spices": ordered_spices,
        "summary": summary,
    }


def _load_and_sync(dataset_root: Path, db: Any | None = None) -> dict[str, Any]:
    """Load validated CSV dataset and optionally sync into SQLite ``india_spice_references``."""
    csv_path = resolve_spice_csv_path(dataset_root)
    loaded = load_spice_rgb_dataset(csv_path)
    if db is not None and hasattr(db, "sync_spice_references"):
        db.sync_spice_references(loaded["rows"])
    return loaded


def get_spice_options(
    dataset_root: Path,
    db: Any | None = None,
) -> dict[str, Any]:
    """Return dropdown options and dynamic dataset summary calculated from the CSV."""
    baseline = (
        db.get_baseline_config()
        if db is not None and hasattr(db, "get_baseline_config")
        else {
            "red_baseline": RED_BASELINE,
            "green_baseline": GREEN_BASELINE,
            "blue_baseline": BLUE_BASELINE,
            "tolerance_percent": DEFAULT_BASELINE_TOLERANCE_PCT,
            "is_default": True,
        }
    )
    try:
        loaded = _load_and_sync(dataset_root, db=db)
    except (FileNotFoundError, ValueError, OSError) as exc:
        return {
            "dataset_available": False,
            "error": str(exc),
            "states": [],
            "spices": [],
            "summary": None,
            "baseline": baseline,
            "stale_after_seconds": DEFAULT_STALE_SCAN_SECONDS,
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    return {
        "dataset_available": True,
        "error": None,
        "states": loaded["states"],
        "spices": [{"name": sp} for sp in loaded["spices"]],
        "summary": loaded["summary"],
        "baseline": baseline,
        "stale_after_seconds": DEFAULT_STALE_SCAN_SECONDS,
        "disclaimer": INDIA_SPICE_DISCLAIMER,
    }


def inspect_spice_selection(
    state: str,
    spice: str,
    *,
    dataset_root: Path,
    db: Any | None = None,
) -> dict[str, Any]:
    """
    Retrieve the exact matching ``(State_UT, Spice)`` row from ``india_states_spice_rgb.csv``.
    Never substitutes another state's row when an exact combination is missing.
    """
    state_clean = str(state or "").strip()
    spice_clean = str(spice or "").strip()
    if not state_clean:
        raise ValueError("Please select an Indian State or Union Territory.")
    if not spice_clean:
        raise ValueError("Please select a Spice category.")

    try:
        loaded = _load_and_sync(dataset_root, db=db)
    except FileNotFoundError as exc:
        return {
            "dataset_available": False,
            "found": False,
            "state": state_clean,
            "spice": spice_clean,
            "reference": None,
            "summary": None,
            "error": str(exc),
            "explanation": f"Reference dataset file unavailable: {exc}",
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }
    except (ValueError, OSError) as exc:
        return {
            "dataset_available": False,
            "found": False,
            "state": state_clean,
            "spice": spice_clean,
            "reference": None,
            "summary": None,
            "error": str(exc),
            "explanation": f"Reference dataset validation failed: {exc}",
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    match: dict[str, Any] | None = None
    for row in loaded["rows"]:
        if (
            row["state_ut"].casefold() == state_clean.casefold()
            and row["spice"].casefold() == spice_clean.casefold()
        ):
            match = row
            break

    if match is None:
        return {
            "dataset_available": True,
            "found": False,
            "state": state_clean,
            "spice": spice_clean,
            "reference": None,
            "summary": loaded["summary"],
            "error": f"No reference row found for State_UT='{state_clean}' and Spice='{spice_clean}'.",
            "explanation": (
                f"No exact record exists for {state_clean} + {spice_clean} in {loaded['summary']['csv_file']}. "
                "Another state's reference will NOT be substituted."
            ),
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    return {
        "dataset_available": True,
        "found": True,
        "state": match["state_ut"],
        "state_type": match["type"],
        "spice": match["spice"],
        "reference": {
            "state_ut": match["state_ut"],
            "type": match["type"],
            "spice": match["spice"],
            "variety_or_basis": match["variety_or_basis"],
            "source_type": match["source_type"],
            "reference_category": match["reference_category"],
            "r": match["r"],
            "g": match["g"],
            "b": match["b"],
            "hex": match["hex"],
            "proportions": match["proportions"],
        },
        "summary": loaded["summary"],
        "error": None,
        "explanation": (
            f"Loaded {match['reference_category']} reference for {match['state_ut']} ({match['type']}) · "
            f"{match['spice']}: {match['variety_or_basis']} ({match['hex']})."
        ),
        "disclaimer": INDIA_SPICE_DISCLAIMER,
        "_all_rows": loaded["rows"],
    }


def _parse_iso_utc(raw_ts: str | None) -> datetime | None:
    if not raw_ts:
        return None
    text = str(raw_ts).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _check_calibration_limits(
    raw_rgb: tuple[float, float, float],
    norm_eval: dict[str, Any],
) -> tuple[bool, str | None]:
    """
    Determine whether live TCS3200 readings are physically reliable enough for
    exploratory chromaticity proportion comparison (vs saturated or collapsed).
    """
    if norm_eval.get("saturated"):
        return False, "TCS3200 sensor reading exceeds physical saturation limit (>= 100,000 counts)."
    if any(ch <= 15.0 or not math.isfinite(ch) for ch in raw_rgb):
        return False, "One or more TCS3200 channels are near dark/noise floor (<= 15 counts); check chamber LED and sensor connection."
    norm = norm_eval["normalized"]
    vals = (norm["red"], norm["green"], norm["blue"])
    if sum(vals) <= 1e-6:
        return False, "Normalized channel sum collapsed near zero; sensor recalibration required."
    if max(vals) > 25.0 or min(vals) < 0.01:
        return False, (
            f"Normalized TCS3200 channel ratio ({norm['red']:.3f}, {norm['green']:.3f}, {norm['blue']:.3f}) "
            "lies outside usable calibration bounds [0.01, 25.0]."
        )
    return True, None


def _classify_match_level(score_pct: float) -> dict[str, str]:
    """Map an Approximate Reference Similarity (%) into explicit tiered match levels."""
    if score_pct >= 85.0:
        return {
            "level": "Level 1 — High Match",
            "short_level": "L1 · High",
            "tier": "high",
            "color": "#22C55E",
            "range_label": "85–100%",
            "description": "Strong chromaticity proportion alignment with selected reference.",
        }
    if score_pct >= 65.0:
        return {
            "level": "Level 2 — Moderate Match",
            "short_level": "L2 · Moderate",
            "tier": "moderate",
            "color": "#F59E0B",
            "range_label": "65–84.9%",
            "description": "Moderate chromaticity alignment; check illumination and tolerance.",
        }
    if score_pct >= 40.0:
        return {
            "level": "Level 3 — Low Match",
            "short_level": "L3 · Low",
            "tier": "low",
            "color": "#EA580C",
            "range_label": "40–64.9%",
            "description": "Low chromaticity alignment with selected spice reference.",
        }
    return {
        "level": "Level 4 — Divergent",
        "short_level": "L4 · Divergent",
        "tier": "divergent",
        "color": "#EF4444",
        "range_label": "0–39.9%",
        "description": "Strong spectral proportion divergence from selected reference.",
    }


def _build_comparison_payload(
    *,
    live_props: tuple[float, float, float],
    ref_props: tuple[float, float, float],
    all_rows: list[dict[str, Any]],
    outside_tolerance: bool,
    tolerance_warning: str | None,
    is_historical_preview: bool = False,
) -> dict[str, Any]:
    """Compute exploratory chromaticity similarity, match level, and closest CSV match."""
    dist, approx_sim_pct = _compare_proportions(live_props, ref_props)
    gap_pct = round(max(0.0, 100.0 - approx_sim_pct), 1)
    level_info = _classify_match_level(approx_sim_pct)

    closest_overall: dict[str, Any] | None = None
    best_dist = float("inf")
    for cand in all_rows:
        cprops = cand.get("proportions")
        if not cprops:
            continue
        cdist, csim = _compare_proportions(live_props, tuple(cprops))
        if cdist < best_dist:
            best_dist = cdist
            closest_overall = {
                "state_ut": cand["state_ut"],
                "spice": cand["spice"],
                "variety_or_basis": cand["variety_or_basis"],
                "source_type": cand["source_type"],
                "reference_category": cand["reference_category"],
                "r": cand["r"],
                "g": cand["g"],
                "b": cand["b"],
                "hex": cand["hex"],
                "proportion_distance": cdist,
                "approximate_reference_similarity_percent": csim,
            }

    return {
        "metric_label": "Approximate Reference Similarity",
        "approximate_reference_similarity_percent": approx_sim_pct,
        "gap_percent": gap_pct,
        "match_level": level_info["level"],
        "match_short_level": level_info["short_level"],
        "match_tier": level_info["tier"],
        "match_color": level_info["color"],
        "match_range_label": level_info["range_label"],
        "match_level_description": level_info["description"],
        "is_historical_preview": is_historical_preview,
        "proportion_distance": dist,
        "live_proportions": {"red": live_props[0], "green": live_props[1], "blue": live_props[2]},
        "reference_proportions": {"red": ref_props[0], "green": ref_props[1], "blue": ref_props[2]},
        "closest_overall_reference": closest_overall,
        "outside_baseline_tolerance": outside_tolerance,
        "tolerance_warning": tolerance_warning,
        # Explicitly never claim ML confidence or lab probability from this RGB table
        "ml_confidence": None,
        "adulteration_probability": None,
        "comparison_method": "Normalized channel-proportion (chromaticity) Euclidean comparison",
        "assumptions": [
            "Live TCS3200 raw counts are divided by the active hardware baseline (default 1773 / 1315 / 4090) and converted to unit-sum RGB proportions.",
            "CSV reference values are 8-bit sRGB counts (0-255) converted to unit-sum RGB proportions.",
            "Scalar brightness differences cancel out, assuming TCS3200 photodiode curves roughly track sRGB channel balance under local illumination.",
        ],
        "limitations": [
            "TCS3200 filter spectral response is NOT guaranteed to match CIE/sRGB primaries.",
            "Not a laboratory colorimetry calibration, ML confidence score, or chemical adulteration detector.",
        ],
    }


def _compare_proportions(
    live_props: tuple[float, float, float],
    ref_props: tuple[float, float, float],
) -> tuple[float, float]:
    """Compute simplex Euclidean distance in [0, sqrt(2)] and Approximate Reference Similarity (%)."""
    dist = math.sqrt(
        (live_props[0] - ref_props[0]) ** 2
        + (live_props[1] - ref_props[1]) ** 2
        + (live_props[2] - ref_props[2]) ** 2
    )
    similarity_pct = round(100.0 * max(0.0, 1.0 - dist / math.sqrt(2.0)), 1)
    return round(dist, 4), similarity_pct


def evaluate_spice_scan(
    *,
    state: str,
    spice: str,
    latest_scan: dict[str, Any] | None,
    baseline_cfg: dict[str, Any],
    dataset_root: Path,
    db: Any | None = None,
    last_consumed_row_id: int | None = None,
    max_age_seconds: float = DEFAULT_STALE_SCAN_SECONDS,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """
    Execute:
    SELECT STATE -> SELECT SPICE -> VERIFY FRESH SCAN -> BASELINE NORMALIZE
    -> EXPLORATORY PROPORTIONAL CHROMATICITY COMPARISON -> REPORT.
    """
    selection = inspect_spice_selection(state, spice, dataset_root=dataset_root, db=db)
    all_rows = selection.pop("_all_rows", [])

    if latest_scan is None:
        return {
            "evaluated_at": utc_now_iso(),
            "state": selection["state"],
            "spice": selection["spice"],
            "scan_status": "NO_SCAN_AVAILABLE",
            "is_fresh_scan": False,
            "freshness_message": "No ESP32 scan recorded yet. Press the ESP32 push button (GPIO 32) to capture a sample.",
            "scan": None,
            "baseline_evaluation": None,
            "selection": selection,
            "comparison_status": "WAITING_FOR_FRESH_SCAN",
            "headline": "NO SENSOR READING AVAILABLE",
            "explanation": "Trigger a live scan on the ESP32 TCS3200 device before comparing.",
            "comparison": None,
            "validation_status": "NOT_LAB_VALIDATED",
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    scan_row_id = int(latest_scan.get("id") or 0)
    received_dt = _parse_iso_utc(latest_scan.get("received_at"))
    ref_now = now_utc or datetime.now(timezone.utc)
    age_seconds = (
        max(0.0, round((ref_now - received_dt).total_seconds(), 1))
        if received_dt is not None
        else None
    )

    already_used = last_consumed_row_id is not None and scan_row_id <= int(last_consumed_row_id)
    too_old = age_seconds is not None and max_age_seconds > 0 and age_seconds > max_age_seconds

    if already_used:
        scan_status = "STALE_ALREADY_EVALUATED"
        is_fresh = False
        freshness_msg = (
            f"Stale reading: scan ({latest_scan.get('scan_id')}) was already evaluated. "
            "Press the ESP32 push button (GPIO 32) for a fresh reading."
        )
    elif too_old:
        scan_status = "STALE_SCAN"
        is_fresh = False
        freshness_msg = (
            f"Stale reading: latest scan ({latest_scan.get('scan_id')}) is {age_seconds:.0f}s old "
            f"(older than {max_age_seconds:.0f}s limit). Press ESP32 push button (GPIO 32) for a new scan."
        )
    else:
        scan_status = "FRESH_SCAN"
        is_fresh = True
        freshness_msg = f"Verified fresh ESP32 scan ({latest_scan.get('scan_id')}, age {age_seconds if age_seconds is not None else 0:.0f}s)."

    raw_rgb = (float(latest_scan["red"]), float(latest_scan["green"]), float(latest_scan["blue"]))
    baseline_eval = normalize_with_baseline(raw_rgb, baseline_cfg)
    norm_vals = baseline_eval["normalized"]
    live_props = _channel_proportions(norm_vals["red"], norm_vals["green"], norm_vals["blue"])
    live_preview_hex = _proportional_preview_hex(norm_vals["red"], norm_vals["green"], norm_vals["blue"])

    outside_tolerance = not bool(baseline_eval["all_within_baseline_tolerance"])
    tolerance_warning = baseline_eval["stability_warning"] if outside_tolerance else None

    scan_payload = {
        "row_id": scan_row_id,
        "scan_id": latest_scan.get("scan_id"),
        "device_id": latest_scan.get("device_id"),
        "received_at": latest_scan.get("received_at"),
        "age_seconds": age_seconds,
        "raw_rgb": {"red": raw_rgb[0], "green": raw_rgb[1], "blue": raw_rgb[2]},
        "normalized_rgb": norm_vals,
        "channel_proportions": (
            {"red": live_props[0], "green": live_props[1], "blue": live_props[2]}
            if live_props
            else None
        ),
        "preview_hex": live_preview_hex,
        "deviation_percent": baseline_eval["deviation_percent"],
        "outside_baseline_tolerance": outside_tolerance,
        "stability_status": baseline_eval["stability_status"],
        "stability_warning": baseline_eval["stability_warning"],
    }

    limits_ok, limit_reason = _check_calibration_limits(raw_rgb, baseline_eval)
    ref = selection["reference"] if selection.get("found") else None
    ref_props = ref.get("proportions") if ref else None

    if not is_fresh:
        stored_preview: dict[str, Any] | None = None
        if selection["dataset_available"] and ref is not None and ref_props is not None and limits_ok and live_props is not None:
            stored_preview = _build_comparison_payload(
                live_props=live_props,
                ref_props=tuple(ref_props),
                all_rows=all_rows,
                outside_tolerance=outside_tolerance,
                tolerance_warning=tolerance_warning,
                is_historical_preview=True,
            )
        return {
            "evaluated_at": utc_now_iso(),
            "state": selection["state"],
            "spice": selection["spice"],
            "scan_status": scan_status,
            "is_fresh_scan": False,
            "freshness_message": freshness_msg,
            "scan": scan_payload,
            "baseline_evaluation": baseline_eval,
            "selection": selection,
            "comparison_status": "STALE_SENSOR_READING",
            "headline": (
                f"Stored Scan Match: {stored_preview['approximate_reference_similarity_percent']:.1f}% "
                f"({stored_preview['match_level']})"
                if stored_preview
                else "STALE SENSOR READING — SCAN AGAIN"
            ),
            "explanation": freshness_msg,
            "comparison": None,
            "stored_preview": stored_preview,
            "stored_preview_blocked_reason": None if limits_ok else limit_reason,
            "validation_status": "NOT_LAB_VALIDATED",
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    if not selection["dataset_available"] or not selection["found"] or ref is None:
        return {
            "evaluated_at": utc_now_iso(),
            "state": selection["state"],
            "spice": selection["spice"],
            "scan_status": scan_status,
            "is_fresh_scan": True,
            "freshness_message": freshness_msg,
            "scan": scan_payload,
            "baseline_evaluation": baseline_eval,
            "selection": selection,
            "comparison_status": "REFERENCE_ROW_MISSING",
            "headline": "REFERENCE DATASET OR COMBINATION MISSING",
            "explanation": selection["explanation"],
            "comparison": None,
            "stored_preview": None,
            "validation_status": "NOT_LAB_VALIDATED",
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    if not limits_ok or live_props is None or ref_props is None:
        return {
            "evaluated_at": utc_now_iso(),
            "state": selection["state"],
            "spice": selection["spice"],
            "scan_status": scan_status,
            "is_fresh_scan": True,
            "freshness_message": freshness_msg,
            "scan": scan_payload,
            "baseline_evaluation": baseline_eval,
            "selection": selection,
            "comparison_status": "INCONCLUSIVE",
            "headline": MSG_INCONCLUSIVE,
            "explanation": f"{MSG_INCONCLUSIVE}. {limit_reason or 'Reference RGB chromaticity could not be normalized.'}",
            "comparison": None,
            "stored_preview": None,
            "validation_status": "NOT_LAB_VALIDATED",
            "disclaimer": INDIA_SPICE_DISCLAIMER,
        }

    comparison_payload = _build_comparison_payload(
        live_props=live_props,
        ref_props=tuple(ref_props),
        all_rows=all_rows,
        outside_tolerance=outside_tolerance,
        tolerance_warning=tolerance_warning,
        is_historical_preview=False,
    )
    approx_sim_pct = comparison_payload["approximate_reference_similarity_percent"]

    return {
        "evaluated_at": utc_now_iso(),
        "state": selection["state"],
        "spice": selection["spice"],
        "scan_status": scan_status,
        "is_fresh_scan": True,
        "freshness_message": freshness_msg,
        "scan": scan_payload,
        "baseline_evaluation": baseline_eval,
        "selection": selection,
        "comparison_status": "APPROXIMATE_COMPARISON_COMPLETE",
        "headline": (
            f"Approximate Reference Similarity: {approx_sim_pct:.1f}% · "
            f"{comparison_payload['match_level']} ({ref['state_ut']} · {ref['spice']})"
        ),
        "explanation": (
            f"Compared baseline-normalized TCS3200 channel proportions against {ref['state_ut']} "
            f"{ref['spice']} ({ref['variety_or_basis']}, {ref['reference_category']}). "
            + (f"Warning: {tolerance_warning}" if tolerance_warning else "All channels within ±baseline tolerance.")
        ),
        "comparison": comparison_payload,
        "stored_preview": None,
        "validation_status": "NOT_LAB_VALIDATED",
        "disclaimer": INDIA_SPICE_DISCLAIMER,
    }
