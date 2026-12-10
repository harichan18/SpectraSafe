"""Optical research read models over processed external datasets.

Loads ONLY the processed CSVs produced by the ingestion scripts under
``data_external/<slug>/processed/``. This module is reference-only research
infrastructure:

* NO model training, NO imports of training/ML code, and it never feeds
  ``python/ml_engine.py``.
* NO conversion coefficients of any kind. CIE Lab, image RGB, spectral
  reflectance, FTIR and EfficientNet features are NOT TCS3200 frequency
  counts and are never treated as equivalent to them.
* Wide modalities (FTIR, EfficientNet features) are summarised by counts and
  shape by default; sample queries subset columns explicitly.
* Image datasets are served as index metadata only (no image bytes, no
  absolute paths, truncated ``sha256_12``).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "OPTICAL_DISCLAIMER",
    "DATASET_INDEX",
    "COMPATIBILITY_MATRIX",
    "processed_counts",
    "get_dataset_stats",
    "get_levels",
    "get_samples",
    "get_images",
    "multispectral_status",
    "compatibility_matrix",
]

OPTICAL_DISCLAIMER = (
    "External research datasets are NOT TCS3200 frequency counts. No conversions "
    "are applied and existing TCS3200 screening is unchanged. Reference-only."
)

# (slug, measurement_type) -> processed CSV path relative to data_external/<slug>/processed
DATASET_INDEX: dict[tuple[str, str], dict[str, Any]] = {
    ("mendeley_colourimeter", "colourimeter_lab"): {
        "rel_path": "colourimeter_lab/colourimeter_lab.csv",
        "kind": "tabular",
        "unit": "CIE L*a*b* from HunterLab colourimeter (headers L*, a*, b* as stated in source file)",
        "id_columns": ("Sample_ID", "Sample ID"),
    },
    ("mendeley_colourimeter", "spectral_reflectance_360_780"): {
        "rel_path": "spectral_reflectance_360_780/spectral_reflectance_360_780.csv",
        "kind": "tabular",
        "unit": "spectral reflectance as supplied (scale/unit not stated in file); columns headed 360-780",
        "id_columns": ("Sample_ID", "Sample ID"),
    },
    ("mendeley_colourimeter", "ftir_atr"): {
        "rel_path": "ftir_atr/ftir_spectra_wide.csv",
        "kind": "tabular",
        "unit": "wavenumber-headed columns 399.47-3996.16; unit not stated in file (presumed cm^-1, not asserted)",
        "id_columns": ("Sample ID", "Sample_ID"),
    },
    ("mendeley_colourimeter", "image_features_efficientnetb0"): {
        "rel_path": "image_features_efficientnetb0/efficientnetb0_features.csv",
        "kind": "tabular",
        "unit": "dimensionless EfficientNetB0 embedding values; no unit stated",
        "id_columns": ("Sample_ID", "Sample ID"),
    },
    ("mendeley_colourimeter", "image_rgb"): {
        "rel_path": "image_rgb/image_index.csv",
        "kind": "image_index",
        "unit": "JPEG images (index only); pixel dimensions as recorded, no photometric unit stated",
        "id_columns": ("sample_id",),
    },
    ("mendeley_multispectral", "multispectral_image"): {
        "rel_path": "multispectral_image/multispectral_index.csv",
        "kind": "image_index",
        "unit": "multispectral JPEG images (index only); band wavelengths/units not stated in source",
        "id_columns": ("filename",),
    },
}

PROVENANCE_KEYS = ("source_slug", "source_doi", "licence", "source_file")

# Per-measurement-type stance vs TCS3200 raw frequency counts. Reference-only:
# no entry claims equivalence or provides any conversion.
COMPATIBILITY_MATRIX: tuple[dict[str, Any], ...] = (
    {
        "measurement_type": "colourimeter_lab",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Within-dataset differences between the 7 adulteration levels (0%,1%,2%,3%,5%,7%,9% w/w, n=50 each) and joins to the same Sample_IDs in this source's other modalities.",
        "not_claimable": "Equality with, or conversion to, TCS3200 frequency counts. SpectraSafe calibration is relative-baseline only, not CIE colorimetry; no Lab<->count coefficients exist.",
    },
    {
        "measurement_type": "spectral_reflectance_360_780",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Band-by-band comparison within the dataset (360-780, step 10, values as supplied).",
        "not_claimable": "Mapping 43 reflectance bands to TCS3200's 3 broad frequency channels; different quantities, no reconstruction is possible.",
    },
    {
        "measurement_type": "ftir_atr",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Within-dataset level-separation research on ATR-FTIR spectra (wavenumber-headed columns; unit not stated in file).",
        "not_claimable": "Any relation to visible-band TCS3200 frequency counts.",
    },
    {
        "measurement_type": "image_features_efficientnetb0",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Counts, shape, and grouping by the source's original labels only.",
        "not_claimable": "Physical interpretation of opaque embeddings, or any TCS3200 relation.",
    },
    {
        "measurement_type": "image_rgb",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Within-dataset image statistics; labels only from the T{level}S{nn} filename format documented in the source README.",
        "not_claimable": "Equating camera pixel RGB to TCS3200 frequency counts or to CIE Lab (exposure/illuminant unstated).",
    },
    {
        "measurement_type": "multispectral_image",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Inventory and completeness only (folder_id grouping).",
        "not_claimable": "Adulteration levels, band wavelengths, or any TCS3200 equivalence - none are stated in the source metadata.",
    },
    {
        "measurement_type": "agriculture_stats",
        "reference_only": True,
        "tcs3200_equivalent": False,
        "claimable": "Production context only (area/production/yield per source-stated units), when a source has actually been imported.",
        "not_claimable": "Any relation to sample adulteration levels or sensor readings; the two Dataful sources are never merged across units.",
    },
)


def compatibility_matrix() -> list[dict[str, Any]]:
    """Compatibility entries per measurement type vs TCS3200 counts."""
    return [dict(entry) for entry in COMPATIBILITY_MATRIX]


def _dataset_path(root: Path, slug: str, measurement_type: str) -> Path:
    meta = DATASET_INDEX[(slug, measurement_type)]
    return root / slug / "processed" / meta["rel_path"]


def _header(path: Path) -> list[str]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        return next(reader, [])


def _manifest(root: Path, slug: str) -> dict[str, Any] | None:
    path = root / slug / "processed" / "manifest.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _manifest_outputs(manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Normalize both manifest shapes (list outputs / dict outputs)."""
    if not manifest:
        return []
    outputs = manifest.get("outputs")
    normalized: list[dict[str, Any]] = []
    if isinstance(outputs, list):
        for entry in outputs:
            if isinstance(entry, dict):
                normalized.append(
                    {
                        "path_in_processed": entry.get("path"),
                        "measurement_type": entry.get("measurement_type"),
                        "row_count": entry.get("row_count"),
                        "columns": entry.get("columns"),
                    }
                )
    elif isinstance(outputs, dict):
        for rel, meta in outputs.items():
            if isinstance(meta, dict):
                normalized.append(
                    {
                        "path_in_processed": rel,
                        "measurement_type": Path(rel).parent.name,
                        "row_count": meta.get("row_count"),
                        "columns": meta.get("columns"),
                    }
                )
    return normalized


def _distinct_samples(root: Path, slug: str, outputs: list[dict[str, Any]]) -> int:
    """Count distinct sample IDs in the first readable modality output.

    Modalities of a source share the same sample set (e.g. colourimeter:
    350 Sample_IDs x 5 modalities), so distinct samples are counted from
    one modality's ID column, never summed across modalities. Falls back
    to the largest single-modality row count when no ID column is found.
    """
    candidates = ("Sample_ID", "Sample ID", "sample_id", "raw_relative_path")

    def _sort_key(output: dict[str, Any]) -> tuple[int, int]:
        meta = DATASET_INDEX.get((slug, output.get("measurement_type") or ""), {})
        has_id = 0 if meta.get("id_columns") else 1
        rows = output.get("row_count")
        return (has_id, rows if isinstance(rows, int) else 10**18)

    for output in sorted(outputs, key=_sort_key):
        rel = output.get("path_in_processed")
        if not rel:
            continue
        path = root / slug / "processed" / rel
        if not path.is_file():
            continue
        meta = DATASET_INDEX.get((slug, output.get("measurement_type") or ""), {})
        id_columns = tuple(dict.fromkeys(tuple(meta.get("id_columns") or ()) + candidates))
        try:
            with path.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                fields = reader.fieldnames or []
                present = [name for name in id_columns if name in fields]
                if not present:
                    continue
                uniques: dict[str, set[str]] = {name: set() for name in present}
                for row in reader:
                    for name in present:
                        value = (row.get(name) or "").strip()
                        if value:
                            uniques[name].add(value)
                counts = [(name, len(values)) for name, values in uniques.items() if values]
                if not counts:
                    continue
                expected_rows = output.get("row_count")
                # A true ID column is unique per row (e.g. Sample_ID in
                # colourimeter modalities; raw_relative_path — not the
                # repeating filename — in the multispectral index).
                for _name, count in counts:
                    if isinstance(expected_rows, int) and count == expected_rows:
                        return count
                return max(count for _name, count in counts)
        except (OSError, csv.Error):
            continue
    row_counts = [o["row_count"] for o in outputs if isinstance(o.get("row_count"), int)]
    return max(row_counts) if row_counts else 0


def processed_counts(data_external_root: Path | str) -> dict[str, Any]:
    """Per-source processed counts derived from manifests (never hardcoded).

    ``total_records``/``distinct_samples`` count DISTINCT samples (e.g.
    colourimeter: 350, shared across its 5 modalities), while
    ``total_modality_rows`` exposes the raw summed row count (1750)
    under an explicit name so the two are never conflated.
    """
    root = Path(data_external_root)
    result: dict[str, Any] = {}
    for slug in ("mendeley_colourimeter", "mendeley_multispectral", "dataful_district", "dataful_state"):
        manifest = _manifest(root, slug)
        outputs = _manifest_outputs(manifest)
        total_modality_rows = sum(int(o["row_count"]) for o in outputs if isinstance(o.get("row_count"), int))
        distinct = _distinct_samples(root, slug, outputs) if outputs else 0
        result[slug] = {
            "processed": outputs,
            "total_records": distinct,
            "distinct_samples": distinct,
            "total_modality_rows": total_modality_rows if outputs else 0,
            "completeness": manifest.get("completeness") if manifest else None,
            "available": bool(outputs),
        }
    return result


def _label_of(row: dict[str, str]) -> str | None:
    label = (row.get("original_label") or "").strip()
    if label:
        return label
    target = (row.get("Target") or "").strip()
    return target or None


def _to_float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _round(value: float) -> float:
    return round(value, 4)


def _iter_rows(path: Path) -> Iterable[dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        yield from csv.DictReader(handle)


def _dataset_stats_for(root: Path, slug: str, measurement_type: str) -> dict[str, Any]:
    meta = DATASET_INDEX[(slug, measurement_type)]
    path = _dataset_path(root, slug, measurement_type)
    base: dict[str, Any] = {
        "source": slug,
        "measurement_type": measurement_type,
        "path_in_processed": f"{slug}/processed/{meta['rel_path']}",
        "unit": meta["unit"],
        "reference_only": True,
        "tcs3200_equivalent": False,
    }
    if not path.is_file():
        base.update({"available": False, "row_count": 0, "label_distribution": {}, "missing": {}, "reason": "processed file not found"})
        return base

    header = _header(path)
    id_col = next((c for c in meta["id_columns"] if c in header), None)
    n = 0
    labels: dict[str, int] = {}
    missing: dict[str, int] = {col: 0 for col in header}
    duplicates = 0
    widths: list[int] = []
    heights: list[int] = []
    # Channel accumulators
    lab_acc: dict[str, list[float]] = {"L*": [], "a*": [], "b*": []}
    band_cols = [c for c in header if c.isdigit() and 360 <= int(c) <= 780] if measurement_type == "spectral_reflectance_360_780" else []
    band_sums: dict[str, float] = {c: 0.0 for c in band_cols}
    band_counts: dict[str, int] = {c: 0 for c in band_cols}

    for row in _iter_rows(path):
        n += 1
        label = _label_of(row)
        if label is not None:
            labels[label] = labels.get(label, 0) + 1
        for col in header:
            if (row.get(col) or "") == "":
                missing[col] += 1
        if (row.get("is_duplicate") or "").strip().lower() == "true":
            duplicates += 1
        if measurement_type == "colourimeter_lab":
            for col in lab_acc:
                val = _to_float(row.get(col))
                if val is not None:
                    lab_acc[col].append(val)
        if band_cols:
            for col in band_cols:
                val = _to_float(row.get(col))
                if val is not None:
                    band_sums[col] += val
                    band_counts[col] += 1
        w = _to_float(row.get("width"))
        h = _to_float(row.get("height"))
        if w is not None:
            widths.append(int(w))
        if h is not None:
            heights.append(int(h))

    nonzero_missing = {k: v for k, v in missing.items() if v}
    entry = dict(base)
    entry.update(
        {
            "available": True,
            "row_count": n,
            "column_count": len(header),
            "id_column": id_col,
            "label_distribution": dict(sorted(labels.items())),
            "missing": nonzero_missing,
            "missing_total": sum(nonzero_missing.values()),
            "duplicate_rows": duplicates,
        }
    )
    if measurement_type == "colourimeter_lab":
        entry["channel_summary"] = {
            col: (
                {"mean": _round(sum(vals) / len(vals)), "min": _round(min(vals)), "max": _round(max(vals)), "n": len(vals)}
                if vals
                else None
            )
            for col, vals in lab_acc.items()
        }
    if band_cols:
        entry["wavelength_range"] = {"min": int(band_cols[0]), "max": int(band_cols[-1]), "count": len(band_cols)}
        entry["mean_spectrum"] = {
            col: _round(band_sums[col] / band_counts[col]) for col in band_cols if band_counts[col]
        }
    if measurement_type == "ftir_atr":
        numeric_heads = [c for c in header if _to_float(c) is not None and c not in ("Target",)]
        spectral = [c for c in numeric_heads if c not in (id_col or "",)]
        entry["feature_range"] = {
            "count": len(spectral),
            "first": spectral[0] if spectral else None,
            "last": spectral[-1] if spectral else None,
        }
        entry["n_columns"] = len(spectral)
    if measurement_type == "image_features_efficientnetb0":
        feats = [c for c in header if c.startswith("Feature_")]
        entry["feature_range"] = {"count": len(feats), "first": feats[0] if feats else None, "last": feats[-1] if feats else None}
        entry["n_columns"] = len(feats)
    if widths or heights:
        entry["dimensions"] = {
            "width_min": min(widths) if widths else None,
            "width_max": max(widths) if widths else None,
            "height_min": min(heights) if heights else None,
            "height_max": max(heights) if heights else None,
        }
    return entry


def get_dataset_stats(
    data_external_root: Path | str,
    source: str | None = None,
    measurement_type: str | None = None,
) -> dict[str, Any]:
    """Dataset statistics for one dataset, or all datasets when unfiltered."""
    root = Path(data_external_root)
    keys = [(s, m) for (s, m) in DATASET_INDEX if (source is None or s == source) and (measurement_type is None or m == measurement_type)]
    datasets = [_dataset_stats_for(root, slug, mt) for slug, mt in sorted(keys)]
    compat = {e["measurement_type"]: e for e in COMPATIBILITY_MATRIX}
    for ds in datasets:
        ds["compatibility"] = compat.get(ds["measurement_type"])
    return {
        "available": any(d["available"] for d in datasets),
        "datasets": datasets,
        "compatibility_matrix": compatibility_matrix(),
        "disclaimer": OPTICAL_DISCLAIMER,
    }


def _label_sort_key(label: str | None) -> tuple[int, float, str]:
    if label is None:
        return (1, 0.0, "")
    numeric = _to_float(str(label).rstrip("%"))
    return (0, numeric if numeric is not None else 0.0, str(label))


def get_levels(data_external_root: Path | str, source: str, measurement_type: str) -> dict[str, Any]:
    """Per-original-label counts and (for Lab) channel summaries."""
    root = Path(data_external_root)
    meta = DATASET_INDEX[(source, measurement_type)]
    path = _dataset_path(root, source, measurement_type)
    if not path.is_file():
        return {
            "available": False,
            "source": source,
            "measurement_type": measurement_type,
            "reason": "processed file not found",
            "levels": [],
            "disclaimer": OPTICAL_DISCLAIMER,
        }
    header = _header(path)
    groups: dict[str | None, dict[str, Any]] = {}

    def group_for(label: str | None) -> dict[str, Any]:
        if label not in groups:
            groups[label] = {
                "original_label": label,
                "n": 0,
                "duplicates": 0,
                "_lab": {"L*": [], "a*": [], "b*": []},
                "_bands": {},
                "_band_n": {},
            }
        return groups[label]

    band_cols = [c for c in header if c.isdigit() and 360 <= int(c) <= 780] if measurement_type == "spectral_reflectance_360_780" else []
    measure_cols = [c for c in header if c not in ("Sample_ID", "Sample ID", "Target", "original_label") and not c.startswith(("source_", "row_hash", "is_duplicate", "duplicate_of", "licence"))]

    for row in _iter_rows(path):
        g = group_for(_label_of(row))
        g["n"] += 1
        if (row.get("is_duplicate") or "").strip().lower() == "true":
            g["duplicates"] += 1
        if measurement_type == "colourimeter_lab":
            for col in ("L*", "a*", "b*"):
                val = _to_float(row.get(col))
                if val is not None:
                    g["_lab"][col].append(val)
        if band_cols:
            for col in band_cols:
                val = _to_float(row.get(col))
                if val is not None:
                    g["_bands"][col] = g["_bands"].get(col, 0.0) + val
                    g["_band_n"][col] = g["_band_n"].get(col, 0) + 1

    levels: list[dict[str, Any]] = []
    for label in sorted(groups, key=_label_sort_key):
        g = groups[label]
        entry: dict[str, Any] = {"original_label": label, "n": g["n"]}
        if g["duplicates"]:
            entry["duplicate_rows"] = g["duplicates"]
        if measurement_type == "colourimeter_lab":
            entry["summary"] = {
                col: (
                    {"mean": _round(sum(vals) / len(vals)), "min": _round(min(vals)), "max": _round(max(vals)), "n": len(vals)}
                    if vals
                    else None
                )
                for col, vals in g["_lab"].items()
            }
        elif measurement_type == "spectral_reflectance_360_780":
            entry["n_columns"] = len(band_cols)
            entry["wavelength_range"] = {"min": int(band_cols[0]), "max": int(band_cols[-1])} if band_cols else None
            entry["mean_spectrum"] = {
                col: _round(g["_bands"][col] / g["_band_n"][col]) for col in band_cols if g["_band_n"].get(col)
            }
        elif measurement_type in ("ftir_atr", "image_features_efficientnetb0"):
            entry["n_columns"] = len(measure_cols)
            entry["wavelength_or_feature_range"] = {
                "first": measure_cols[0] if measure_cols else None,
                "last": measure_cols[-1] if measure_cols else None,
                "count": len(measure_cols),
            }
        levels.append(entry)

    return {
        "available": True,
        "source": source,
        "measurement_type": measurement_type,
        "unit": meta["unit"],
        "levels": levels,
        "disclaimer": OPTICAL_DISCLAIMER,
    }


def get_samples(
    data_external_root: Path | str,
    source: str,
    measurement_type: str,
    level: str | None = None,
    sample_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    """Paginated sample rows with column subsetting for wide modalities."""
    root = Path(data_external_root)
    meta = DATASET_INDEX[(source, measurement_type)]
    path = _dataset_path(root, source, measurement_type)
    if not path.is_file():
        return {
            "available": False,
            "source": source,
            "measurement_type": measurement_type,
            "reason": "processed file not found",
            "total": 0,
            "limit": limit,
            "offset": offset,
            "rows": [],
            "disclaimer": OPTICAL_DISCLAIMER,
        }
    header = _header(path)
    id_col = next((c for c in meta["id_columns"] if c in header), None)
    if columns:
        unknown = [c for c in columns if c not in header]
        if unknown:
            raise ValueError(f"unknown column(s): {unknown}")
        selected = [c for c in (id_col,) if c] + [c for c in columns if c != id_col]
        for extra in ("original_label", "Target"):
            if extra in header and extra not in selected:
                selected.append(extra)
        for extra in PROVENANCE_KEYS:
            if extra in header and extra not in selected:
                selected.append(extra)
    else:
        selected = []
        for col in (id_col, "original_label", "Target", *PROVENANCE_KEYS):
            if col and col in header and col not in selected:
                selected.append(col)
        if measurement_type == "colourimeter_lab":
            for col in ("L*", "a*", "b*"):
                if col in header and col not in selected:
                    selected.append(col)

    total = 0
    rows_out: list[dict[str, Any]] = []
    for row in _iter_rows(path):
        if level is not None and _label_of(row) != level:
            continue
        if sample_id is not None and id_col and (row.get(id_col) or "") != sample_id:
            continue
        if offset <= total < offset + limit:
            out: dict[str, Any] = {}
            for col in selected:
                raw = row.get(col, "")
                numeric = _to_float(raw) if col not in (id_col, "original_label", "Target", *PROVENANCE_KEYS) and raw != "" else None
                out[col] = numeric if numeric is not None else raw
            rows_out.append(out)
        total += 1

    return {
        "available": True,
        "source": source,
        "measurement_type": measurement_type,
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": selected,
        "rows": rows_out,
        "disclaimer": OPTICAL_DISCLAIMER,
    }


def _int_or_none(value: Any) -> int | None:
    num = _to_float(value)
    return int(num) if num is not None else None


def get_images(
    data_external_root: Path | str,
    source: str,
    level: str | None = None,
    band: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Image index metadata only (no bytes, no absolute paths)."""
    root = Path(data_external_root)
    if source == "mendeley_multispectral" and level is not None:
        return {
            "available": False,
            "source": source,
            "reason": "no labels stated in source",
            "total": 0,
            "limit": limit,
            "offset": offset,
            "rows": [],
            "disclaimer": OPTICAL_DISCLAIMER,
        }
    measurement_type = "image_rgb" if source == "mendeley_colourimeter" else "multispectral_image"
    path = _dataset_path(root, source, measurement_type)
    if not path.is_file():
        return {
            "available": False,
            "source": source,
            "reason": "processed file not found",
            "total": 0,
            "limit": limit,
            "offset": offset,
            "rows": [],
            "disclaimer": OPTICAL_DISCLAIMER,
        }
    manifest = _manifest(root, source)
    completeness = manifest.get("completeness") if manifest else None
    total = 0
    rows_out: list[dict[str, Any]] = []
    for row in _iter_rows(path):
        label = _label_of(row)
        if level is not None and label != level:
            continue
        band_suffix = (row.get("band_suffix") or "").strip() or None
        if band is not None and band_suffix != band:
            continue
        if offset <= total < offset + limit:
            sha = (row.get("sha256") or "").strip()
            rows_out.append(
                {
                    "filename": row.get("filename"),
                    "folder_id": (row.get("folder_id") or None) if source == "mendeley_multispectral" else None,
                    "sample_id": (row.get("sample_id") or None) if source == "mendeley_colourimeter" else None,
                    "original_label": label if source == "mendeley_colourimeter" else None,
                    "band_suffix": band_suffix,
                    "derived_from_filename": row.get("derived_from_filename") or row.get("filename"),
                    "sha256_12": sha[:12] if sha else None,
                    "size_bytes": _int_or_none(row.get("size_bytes")),
                    "width": _int_or_none(row.get("width")),
                    "height": _int_or_none(row.get("height")),
                    "is_duplicate": (row.get("is_duplicate") or "").strip().lower() == "true",
                    "duplicate_of": (row.get("duplicate_of") or "").strip() or None,
                }
            )
        total += 1
    return {
        "available": True,
        "source": source,
        "measurement_type": measurement_type,
        "completeness": completeness,
        "total": total,
        "limit": limit,
        "offset": offset,
        "rows": rows_out,
        "disclaimer": OPTICAL_DISCLAIMER,
    }


def multispectral_status(data_external_root: Path | str) -> dict[str, Any]:
    """Live completeness status for the partial multispectral download."""
    root = Path(data_external_root)
    manifest = _manifest(root, "mendeley_multispectral")
    details = (manifest or {}).get("completeness_details") or {}
    expected_block = details.get("expected") or {}
    by_suffix = expected_block.get("by_suffix") or {}
    expected = {
        "jpg": by_suffix.get(".jpg"),
        "exe": by_suffix.get(".exe"),
        "total": expected_block.get("total"),
        "folders": expected_block.get("folders"),
    }
    # On-disk JPG count from the processed index; EXE count from manifest inputs.
    index_path = _dataset_path(root, "mendeley_multispectral", "multispectral_image")
    jpg_on_disk: int | None = None
    if index_path.is_file():
        jpg_on_disk = sum(1 for _ in _iter_rows(index_path))
    exe_on_disk: int | None = None
    inputs = ((manifest or {}).get("inputs") or {})
    files = inputs.get("files") or []
    if isinstance(files, list):
        exe_on_disk = sum(1 for f in files if isinstance(f, dict) and str(f.get("name", "")).lower().endswith(".exe"))
    on_disk_total = details.get("on_disk_total")
    complete = bool(manifest and manifest.get("completeness") == "complete")
    return {
        "source": "mendeley_multispectral",
        "expected": expected,
        "on_disk": {
            "jpg": jpg_on_disk,
            "exe": exe_on_disk,
            "total": on_disk_total,
        },
        "complete": complete,
        "completeness": (manifest or {}).get("completeness"),
        "blocker_if_partial": None
        if complete
        else "Download incomplete: on-disk files do not yet match the public API expectation; resume the download (browser UA + Referer) before marking complete.",
        "disclaimer": OPTICAL_DISCLAIMER,
    }
