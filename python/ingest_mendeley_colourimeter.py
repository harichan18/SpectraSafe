"""Ingestion for the mendeley_colourimeter public dataset.

Reads the immutable raw download under
``data_external/mendeley_colourimeter/raw`` and writes separated,
regenerable processed CSVs under
``data_external/mendeley_colourimeter/processed/<measurement_type>/``.

Design rules implemented here (see data_external/.../SOURCE.md):

* Idempotent: ``processed/manifest.json`` records the full SHA-256 and
  size of every input file and every output file plus row counts.  A
  re-run with unchanged inputs and hash-matching outputs is a verified
  no-op (zero writes).  Changed inputs regenerate whole files to a
  temporary sibling and then ``os.replace`` them atomically; rows are
  never appended to or patched.
* Provenance on every row: ``source_slug``, ``source_url``,
  ``source_doi``, ``licence``, ``source_file``, ``original_label`` plus
  ``row_hash``, ``is_duplicate`` and ``duplicate_of``.  Original columns
  (including ``Target`` and the exact ``Sample ID``/``Sample_ID`` header
  spelling) and values are preserved verbatim -- no float coercion, no
  imputation, missing values stay empty.
* Dedup: exact duplicate tabular rows (same natural key and same
  measurement values) are dropped and counted in the manifest; rows with
  a repeated natural key but *different* values are a hard quarantine
  error for that measurement type (no partial CSV published).
  Content-identical rows/images under different natural keys are retained
  and flagged via ``is_duplicate``/``duplicate_of`` so per-level counts
  stay reconcilable with the source.  ``row_hash`` includes the natural
  key, so retained rows always have distinct row hashes.
* Measurement types are kept separate and are NOT TCS3200 frequency
  counts.  No conversions between CIE Lab, reflectance, FTIR, image
  features / RGB and TCS3200 counts are made anywhere in this module.

Only the Python standard library is required.  Excel (.xlsx) support is
optional via ``openpyxl``; if Excel files are present and openpyxl is
missing, an install into the current venv is attempted and reported.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import importlib.util
import json
import re
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "SOURCE_SLUG",
    "SOURCE_URL",
    "SOURCE_DOI",
    "LICENCE",
    "GENERATOR_VERSION",
    "PROVENANCE_COLUMNS",
    "NaturalKeyConflictError",
    "sha256_file",
    "normalize_value",
    "canonical_row_hash",
    "compute_row_hash",
    "missing_counts",
    "non_numeric_counts",
    "validate_schema",
    "deduplicate_rows",
    "split_hunter_rows",
    "derive_image_label",
    "parse_image_dimensions",
    "read_table",
    "ensure_openpyxl",
    "run_ingestion",
    "main",
]

SOURCE_SLUG = "mendeley_colourimeter"
SOURCE_URL = "https://data.mendeley.com/datasets/cb5kbt7bgv/1"
# Files in raw/ are version 2 per the Mendeley public API (the landing
# page /1 shows DOI 10.17632/cb5kbt7bgv.1; see SOURCE.md).
SOURCE_DOI = "10.17632/cb5kbt7bgv.2"
LICENCE = "CC BY 4.0"
GENERATOR_VERSION = "1.0.0"

PROVENANCE_COLUMNS = [
    "source_slug",
    "source_url",
    "source_doi",
    "licence",
    "source_file",
    "original_label",
]

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_DIR = _PROJECT_ROOT / "data_external" / SOURCE_SLUG / "raw"
DEFAULT_PROCESSED_DIR = _PROJECT_ROOT / "data_external" / SOURCE_SLUG / "processed"

HUNTER_FILENAME = "hunter_lab_colorimeter.csv"
FTIR_FILENAME = "ftir_data.csv"
EFFICIENTNET_FILENAME = "efficientnetb0_image_features.csv"

LAB_COLUMNS = ["L*", "a*", "b*"]
REFLECTANCE_COLUMNS = [str(w) for w in range(360, 781, 10)]
ID_COLUMNS = ("Sample_ID", "Sample ID")
LABEL_COLUMNS = ("Target", "target", "label", "Label")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
TABULAR_EXTENSIONS = {".csv", ".xlsx", ".xls"}

_IMAGE_LABEL_RE = re.compile(r"^T(\d+)S(\d+)$", re.IGNORECASE)


class NaturalKeyConflictError(ValueError):
    """Same natural key with different measurement values (quarantine)."""


# --------------------------------------------------------------------------
# Hashing / normalisation (pure)
# --------------------------------------------------------------------------


def sha256_file(path: Path | str) -> str:
    """Full SHA-256 hex digest of a file, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_value(value: Any) -> str:
    """Canonical string form used only for hashing/counting (never output)."""
    if value is None:
        return ""
    return str(value).strip()


def canonical_row_hash(values: Sequence[Any]) -> str:
    """SHA-256 over the normalized values joined with a unit separator."""
    joined = "\x1f".join(normalize_value(v) for v in values)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def compute_row_hash(
    measurement_type: str,
    natural_key: str,
    original_label: str,
    values: Sequence[Any],
) -> str:
    """Row hash including measurement type, natural key, label and values.

    Including the natural key means two retained rows (e.g. duplicate
    image files T0S09.JPG / T0S10.JPG) never share a row hash, while the
    separate ``is_duplicate`` flag still records the content duplication.
    """
    return canonical_row_hash(
        [measurement_type, natural_key, original_label, *list(values)]
    )


# --------------------------------------------------------------------------
# Missing / type tallies and schema validation (pure)
# --------------------------------------------------------------------------


def _row_value(row: Any, header: Sequence[str], index: int) -> str:
    if isinstance(row, dict):
        return normalize_value(row.get(header[index], ""))
    if index < len(row):
        return normalize_value(row[index])
    return ""


def missing_counts(header: Sequence[str], rows: Sequence[Any]) -> Dict[str, int]:
    """Per-column count of empty values. Empty stays empty; nothing imputed."""
    counts = {name: 0 for name in header}
    for row in rows:
        for idx, name in enumerate(header):
            if _row_value(row, header, idx) == "":
                counts[name] += 1
    return counts


def non_numeric_counts(
    rows: Sequence[Dict[str, Any]], columns: Sequence[str]
) -> Dict[str, int]:
    """Count non-empty values that do not parse as floats, per column.

    Unparseable values are preserved as strings in the output; they are
    only counted/reported here.
    """
    counts: Dict[str, int] = {}
    for col in columns:
        bad = 0
        for row in rows:
            value = normalize_value(row.get(col, "") if isinstance(row, dict) else "")
            if value == "":
                continue
            try:
                float(value)
            except ValueError:
                bad += 1
        if bad:
            counts[col] = bad
    return counts


def validate_schema(
    header: Sequence[str],
    required_columns: Sequence[str] = (),
    expected_columns: Sequence[str] = (),
) -> List[str]:
    """Return human-readable schema errors (empty list == valid).

    Validation never drops rows: callers record these errors in the
    manifest and still publish the rows that were read.
    """
    errors: List[str] = []
    seen: set = set()
    duplicates: List[str] = []
    for name in header:
        if name in seen and name not in duplicates:
            duplicates.append(name)
        seen.add(name)
    if duplicates:
        errors.append(f"duplicate column names: {duplicates}")
    present = set(header)
    for col in required_columns:
        if col not in present:
            errors.append(f"missing required column: {col!r}")
    missing_expected = [c for c in expected_columns if c not in present]
    if missing_expected:
        errors.append(
            "missing expected columns: "
            f"{missing_expected} ({len(missing_expected)} of "
            f"{len(expected_columns)} expected)"
        )
    return errors


# --------------------------------------------------------------------------
# Dedup (pure)
# --------------------------------------------------------------------------


def deduplicate_rows(
    rows: Sequence[Dict[str, Any]],
    key_columns: Sequence[str],
    value_columns: Sequence[str],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Deduplicate tabular rows by natural key + measurement values.

    Returns ``(kept_rows, report)`` where kept rows are copies in input
    order.  Behaviour:

    * Same natural key and same values -> exact duplicate: dropped,
      recorded in ``report["dropped_exact_duplicates"]``.
    * Same natural key but different values -> ``NaturalKeyConflictError``.
    * Different natural keys but identical values -> retained; recorded
      in ``report["duplicate_content_groups"]`` so callers can flag
      ``is_duplicate``/``duplicate_of`` without deleting source rows.
    """
    kept: List[Dict[str, Any]] = []
    seen_by_key: Dict[Tuple[str, ...], str] = {}
    first_key_for_content: Dict[str, Tuple[str, ...]] = {}
    dropped: List[Dict[str, Any]] = []
    content_groups: Dict[str, List[str]] = {}

    for row in rows:
        key = tuple(normalize_value(row.get(c, "")) for c in key_columns)
        value_hash = canonical_row_hash([row.get(c, "") for c in value_columns])
        if key in seen_by_key:
            if seen_by_key[key] == value_hash:
                dropped.append(
                    {
                        "natural_key": "\x1f".join(key),
                        "value_sha256": value_hash,
                        "reason": "exact_duplicate",
                    }
                )
                continue
            raise NaturalKeyConflictError(
                f"natural key {key!r} appears with conflicting values "
                f"(value_sha256 {seen_by_key[key][:12]}... vs {value_hash[:12]}...)"
            )
        seen_by_key[key] = value_hash
        kept.append(dict(row))
        if value_hash in first_key_for_content:
            group = content_groups.setdefault(
                value_hash,
                ["\x1f".join(first_key_for_content[value_hash])],
            )
            group.append("\x1f".join(key))
        else:
            first_key_for_content[value_hash] = key

    report = {
        "dropped_exact_duplicates": dropped,
        "duplicate_content_groups": [
            {"value_sha256": h, "natural_keys": keys}
            for h, keys in sorted(content_groups.items())
        ],
    }
    return kept, report


# --------------------------------------------------------------------------
# Hunter-Lab split / image label derivation (pure)
# --------------------------------------------------------------------------


def _first_present(header: Sequence[str], candidates: Sequence[str]) -> Optional[str]:
    for cand in candidates:
        if cand in header:
            return cand
    return None


def split_hunter_rows(
    rows: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split Hunter_Lab rows into (colourimeter_lab, spectral_reflectance).

    No values are altered; columns absent from a row dict are simply not
    present in that row (schema validation is reported by the caller).
    """
    lab_rows: List[Dict[str, Any]] = []
    spectral_rows: List[Dict[str, Any]] = []
    for row in rows:
        lab: Dict[str, Any] = {}
        spectral: Dict[str, Any] = {}
        id_col = _first_present(row.keys(), ID_COLUMNS)
        label_col = _first_present(row.keys(), LABEL_COLUMNS)
        if id_col:
            lab[id_col] = row.get(id_col, "")
            spectral[id_col] = row.get(id_col, "")
        for col in LAB_COLUMNS:
            if col in row:
                lab[col] = row[col]
        for col in REFLECTANCE_COLUMNS:
            if col in row:
                spectral[col] = row[col]
        if label_col:
            lab[label_col] = row.get(label_col, "")
            spectral[label_col] = row.get(label_col, "")
        lab_rows.append(lab)
        spectral_rows.append(spectral)
    return lab_rows, spectral_rows


def derive_image_label(filename: str) -> Dict[str, str]:
    """Derive the image label mechanically from a ``T{level}S{nn}`` filename.

    README-documented format: ``T`` + adulteration level digit(s) + ``S``
    + sample number.  The verbatim filename token (e.g. ``T0``) is kept
    in ``filename_level_token``; ``original_label`` appends ``%`` per the
    README level semantics (``0%``, ``1%``, ... ``9%`` w/w).  Filenames
    that do not match yield empty label fields rather than a guess.
    """
    stem = Path(filename).stem
    match = _IMAGE_LABEL_RE.match(stem)
    if not match:
        return {
            "sample_id": stem,
            "filename_level_token": "",
            "original_label": "",
        }
    level = match.group(1)
    return {
        "sample_id": stem,
        "filename_level_token": f"T{level}",
        "original_label": f"{level}%",
    }


# --------------------------------------------------------------------------
# Image dimensions (stdlib parsing; no PIL required)
# --------------------------------------------------------------------------


def _jpeg_dimensions(path: Path) -> Optional[Tuple[int, int]]:
    with open(path, "rb") as handle:
        data = handle.read(2 * 1024 * 1024)
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                   0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    idx = 2
    size = len(data)
    while idx + 9 < size:
        if data[idx] != 0xFF:
            idx += 1
            continue
        marker = data[idx + 1]
        if marker in sof_markers:
            height = struct.unpack(">H", data[idx + 5:idx + 7])[0]
            width = struct.unpack(">H", data[idx + 7:idx + 9])[0]
            return (width, height)
        if marker == 0xD9 or marker == 0xDA:  # EOI / SOS: no SOF found
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            idx += 2
            continue
        if idx + 4 > size:
            return None
        seg_len = struct.unpack(">H", data[idx + 2:idx + 4])[0]
        if seg_len < 2:
            return None
        idx += 2 + seg_len
    return None


def _png_dimensions(path: Path) -> Optional[Tuple[int, int]]:
    with open(path, "rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    if header[12:16] != b"IHDR":
        return None
    width = struct.unpack(">I", header[16:20])[0]
    height = struct.unpack(">I", header[20:24])[0]
    return (width, height)


def parse_image_dimensions(path: Path | str) -> Optional[Tuple[int, int]]:
    """Return ``(width, height)`` parsed with the stdlib, or ``None``."""
    p = Path(path)
    suffix = p.suffix.lower()
    try:
        if suffix in (".jpg", ".jpeg"):
            return _jpeg_dimensions(p)
        if suffix == ".png":
            return _png_dimensions(p)
    except (OSError, struct.error):
        return None
    return None


# --------------------------------------------------------------------------
# Tabular reading (CSV always; Excel via optional openpyxl)
# --------------------------------------------------------------------------


def _excel_cell_string(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def read_table(path: Path | str) -> Tuple[List[str], List[List[str]], List[str]]:
    """Read a CSV/Excel file into ``(header, rows, width_errors)``.

    Rows are lists of strings padded/truncated to the header width;
    width anomalies are returned as error strings, never hidden.
    """
    p = Path(path)
    suffix = p.suffix.lower()
    raw_rows: List[List[str]] = []
    if suffix == ".csv":
        with open(p, newline="", encoding="utf-8-sig") as handle:
            reader = csv.reader(handle)
            for row in reader:
                raw_rows.append(["" if c is None else str(c) for c in row])
    elif suffix in (".xlsx", ".xls"):
        # Lazy import: openpyxl is optional (see ensure_openpyxl).
        openpyxl = importlib.import_module("openpyxl")
        workbook = openpyxl.load_workbook(p, read_only=True, data_only=True)
        try:
            sheet = workbook.active
            for row in sheet.iter_rows(values_only=True):
                values = [_excel_cell_string(c) for c in row]
                if all(v.strip() == "" for v in values):
                    continue
                raw_rows.append(values)
        finally:
            workbook.close()
    else:
        raise ValueError(f"unsupported tabular kind for {p.name!r}")

    if not raw_rows:
        return [], [], []
    header = raw_rows[0]
    width_errors: List[str] = []
    rows: List[List[str]] = []
    short = 0
    long = 0
    for row in raw_rows[1:]:
        if len(row) < len(header):
            short += 1
            row = row + [""] * (len(header) - len(row))
        elif len(row) > len(header):
            long += 1
            row = row[: len(header)]
        rows.append(row)
    if short:
        width_errors.append(f"{short} row(s) shorter than header; padded with empty")
    if long:
        width_errors.append(f"{long} row(s) longer than header; extra cells dropped")
    return header, rows, width_errors


def ensure_openpyxl(attempt_install: bool = True) -> Tuple[bool, str]:
    """Report (and optionally attempt) openpyxl availability.

    When Excel files exist and openpyxl is missing, try installing it
    into the current venv and report the outcome.  Never raises.
    """
    if importlib.util.find_spec("openpyxl") is not None:
        return True, "openpyxl available"
    if not attempt_install:
        return False, "openpyxl missing and install not attempted"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "openpyxl"],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return False, f"openpyxl install failed: {exc}"
    importlib.invalidate_caches()
    if importlib.util.find_spec("openpyxl") is not None:
        return True, "openpyxl installed into current venv"
    tail = (proc.stderr or proc.stdout or "").strip().splitlines()
    detail = tail[-1] if tail else f"pip exited {proc.returncode}"
    return False, f"openpyxl install failed: {detail}"


def _rows_as_dicts(
    header: Sequence[str], rows: Sequence[Sequence[str]]
) -> List[Dict[str, str]]:
    dicts: List[Dict[str, str]] = []
    for row in rows:
        record: Dict[str, str] = {}
        for idx, col in enumerate(header):
            if col not in record:  # first occurrence wins; dupes reported
                record[col] = row[idx] if idx < len(row) else ""
        dicts.append(record)
    return dicts


# --------------------------------------------------------------------------
# Manifest helpers
# --------------------------------------------------------------------------


def _inventory_raw(raw_dir: Path) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    for path in sorted(raw_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(raw_dir).as_posix()
        suffix = path.suffix.lower()
        if suffix == ".csv":
            kind = "csv"
        elif suffix in (".xlsx", ".xls"):
            kind = "excel"
        elif suffix in IMAGE_EXTENSIONS:
            kind = "image"
        else:
            kind = suffix.lstrip(".") or "other"
        entries.append(
            {
                "name": rel,
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
                "kind": kind,
            }
        )
    return entries


def _inputs_equal(a: Sequence[Dict[str, Any]], b: Sequence[Dict[str, Any]]) -> bool:
    def key(entries: Sequence[Dict[str, Any]]) -> Dict[str, Tuple[Any, Any]]:
        out = {}
        for e in entries:
            out[e.get("name")] = (e.get("size_bytes", e.get("size")), e.get("sha256"))
        return out

    return key(a) == key(b)


def _outputs_match(
    processed_dir: Path, outputs: Sequence[Dict[str, Any]]
) -> bool:
    if not outputs:
        return False
    for out in outputs:
        path = processed_dir / out.get("path", "")
        if not path.is_file():
            return False
        if path.stat().st_size != out.get("size_bytes"):
            return False
        if sha256_file(path) != out.get("sha256"):
            return False
    return True


def _write_csv_atomic(
    path: Path, fieldnames: Sequence[str], rows: Sequence[Dict[str, Any]]
) -> Dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=list(fieldnames), extrasaction="ignore"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})
    os_replace = _atomic_replace(tmp, path)
    return {
        "path": path.relative_to(_processed_root_hint(path)).as_posix()
        if False
        else path.name,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "_replaced": os_replace,
    }


# The helper above needs the processed root to compute relative paths;
# run_ingestion uses _write_output instead.  Kept for internal reuse.
_processed_marker = None


def _processed_root_hint(path: Path) -> Path:  # pragma: no cover - placeholder
    return path.parent


def _atomic_replace(tmp: Path, dest: Path) -> bool:
    import os

    os.replace(tmp, dest)
    return True


def _write_output(
    processed_dir: Path,
    measurement_type: str,
    filename: str,
    fieldnames: Sequence[str],
    rows: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    dest = processed_dir / measurement_type / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=list(fieldnames), extrasaction="ignore"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})
    _atomic_replace(tmp, dest)
    return {
        "path": (Path(measurement_type) / filename).as_posix(),
        "size_bytes": dest.stat().st_size,
        "sha256": sha256_file(dest),
        "row_count": len(rows),
    }


def _write_manifest_atomic(processed_dir: Path, manifest: Dict[str, Any]) -> Path:
    dest = processed_dir / "manifest.json"
    tmp = dest.with_name(dest.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=False)
        handle.write("\n")
    _atomic_replace(tmp, dest)
    return dest


def _load_manifest(processed_dir: Path) -> Optional[Dict[str, Any]]:
    path = processed_dir / "manifest.json"
    if not path.is_file():
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# Per-measurement processing
# --------------------------------------------------------------------------


def _provenance(source_file: str, original_label: str) -> Dict[str, str]:
    return {
        "source_slug": SOURCE_SLUG,
        "source_url": SOURCE_URL,
        "source_doi": SOURCE_DOI,
        "licence": LICENCE,
        "source_file": source_file,
        "original_label": original_label,
    }


def _sanitize_stem(stem: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z]+", "_", stem).strip("_").lower()
    return cleaned or "tabular"


def _process_tabular_split(
    *,
    source_file: str,
    header: List[str],
    dict_rows: List[Dict[str, str]],
    splits: Sequence[Tuple[str, str, List[str], List[str], List[str]]],
    missing_nonzero: Dict[str, int],
    dropped_columns: List[Dict[str, Any]],
    width_errors: List[str],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Build output rows for one or more splits of a tabular source.

    ``splits`` items are (measurement_type, filename, id_columns,
    measurement_columns, required_columns).  Returns (output_infos,
    per_source_info_without_row_counts).  Raises NaturalKeyConflictError
    only via the caller-visible quarantine path: conflicts are caught
    per split by the caller.
    """
    raise NotImplementedError  # replaced by run_ingestion inline logic


# --------------------------------------------------------------------------
# Main ingestion
# --------------------------------------------------------------------------


def run_ingestion(
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    processed_dir: Path | str = DEFAULT_PROCESSED_DIR,
    *,
    force: bool = False,
    attempt_install_openpyxl: bool = True,
) -> Dict[str, Any]:
    """Run ingestion and return a report dict.

    On an unchanged re-run the report status is ``"unchanged"`` and no
    file is written.  Otherwise outputs are regenerated and the report
    status is ``"generated"``.
    """
    raw = Path(raw_dir)
    processed = Path(processed_dir)
    if not raw.is_dir():
        raise FileNotFoundError(f"raw directory not found: {raw}")

    input_files = _inventory_raw(raw)
    by_name = {e["name"]: e for e in input_files}

    excel_names = [e["name"] for e in input_files if e["kind"] == "excel"]
    openpyxl_status: Optional[Dict[str, Any]] = None
    if excel_names:
        available, message = ensure_openpyxl(attempt_install_openpyxl)
        openpyxl_status = {
            "available": available,
            "message": message,
            "excel_files": excel_names,
        }
    elif importlib.util.find_spec("openpyxl") is not None:
        openpyxl_status = {"available": True, "message": "openpyxl available"}

    existing = _load_manifest(processed)
    if (
        not force
        and existing is not None
        and existing.get("generator_version") == GENERATOR_VERSION
        and _inputs_equal(existing.get("input_files", []), input_files)
        and _outputs_match(processed, existing.get("outputs", []))
    ):
        return {
            "status": "unchanged",
            "source_slug": SOURCE_SLUG,
            "raw_dir": str(raw),
            "processed_dir": str(processed),
            "manifest_path": str(processed / "manifest.json"),
            "input_file_count": len(input_files),
            "row_counts": existing.get("row_counts", {}),
            "outputs": existing.get("outputs", []),
            "quarantine": existing.get("quarantine", []),
            "openpyxl": openpyxl_status,
        }

    processed.mkdir(parents=True, exist_ok=True)
    outputs: List[Dict[str, Any]] = []
    per_source: Dict[str, Dict[str, Any]] = {}
    skipped: List[Dict[str, Any]] = []
    quarantine: List[Dict[str, Any]] = []
    row_counts: Dict[str, int] = {}
    # Attach row counts to input_files entries as we go.
    inventory_by_name = {e["name"]: dict(e) for e in input_files}

    # --- tabular files -----------------------------------------------------
    tabular_entries = [e for e in input_files if e["kind"] in ("csv", "excel")]
    for entry in tabular_entries:
        rel = entry["name"]
        path = raw / rel
        base = Path(rel).name.lower()
        info: Dict[str, Any] = {
            "row_count": 0,
            "column_count": 0,
            "missing_by_column": {},
            "missing_total": 0,
            "schema_errors": [],
            "dropped_columns": [],
            "dropped_exact_duplicates": [],
            "duplicate_content_groups": [],
            "non_numeric_in_numeric_columns": {},
            "outputs": [],
        }
        per_source[rel] = info

        if entry["kind"] == "excel" and not (
            openpyxl_status and openpyxl_status.get("available")
        ):
            msg = "Excel file present but openpyxl unavailable; file skipped"
            info["schema_errors"].append(msg)
            quarantine.append({"source_file": rel, "error": msg})
            skipped.append({"name": rel, "reason": msg})
            continue

        try:
            header, raw_rows_lists, width_errors = read_table(path)
        except Exception as exc:  # noqa: BLE001 - recorded, rows=n/a
            msg = f"failed to read tabular file: {exc}"
            info["schema_errors"].append(msg)
            quarantine.append({"source_file": rel, "error": msg})
            continue

        info["column_count"] = len(header)
        info["schema_errors"].extend(width_errors)
        info["row_count"] = len(raw_rows_lists)
        inventory_by_name[rel]["row_count"] = len(raw_rows_lists)

        # Missing counts over the ORIGINAL header (incl. dropped cols).
        miss = missing_counts(header, raw_rows_lists)
        info["missing_by_column"] = {k: v for k, v in miss.items() if v}
        info["missing_total"] = sum(miss.values())

        # Drop empty-named columns (e.g. FTIR trailing column), recorded.
        empty_idx = [i for i, h in enumerate(header) if h.strip() == ""]
        for idx in empty_idx:
            info["dropped_columns"].append(
                {
                    "column": "",
                    "index": idx,
                    "missing_count": miss.get(header[idx], 0),
                    "reason": "empty-named column dropped",
                }
            )
            if miss.get(header[idx], 0) != len(raw_rows_lists) and raw_rows_lists:
                info["schema_errors"].append(
                    f"empty-named column at index {idx} was not fully empty; dropped anyway"
                )
        keep_header = [h for i, h in enumerate(header) if i not in set(empty_idx)]
        dict_rows_all = _rows_as_dicts(header, raw_rows_lists)
        dict_rows = [
            {k: v for k, v in row.items() if k.strip() != ""} for row in dict_rows_all
        ]

        id_col = _first_present(keep_header, ID_COLUMNS)
        label_col = _first_present(keep_header, LABEL_COLUMNS)

        # Decide splits for this source.
        splits: List[Dict[str, Any]] = []
        if base == HUNTER_FILENAME:
            splits = [
                {
                    "measurement_type": "colourimeter_lab",
                    "filename": "colourimeter_lab.csv",
                    "measurement_columns": [c for c in LAB_COLUMNS if c in keep_header],
                    "required": ["Sample_ID", "L*", "a*", "b*", "Target"],
                    "expected": [],
                    "numeric_columns": [c for c in LAB_COLUMNS if c in keep_header],
                    "rows": split_hunter_rows(dict_rows)[0],
                },
                {
                    "measurement_type": "spectral_reflectance_360_780",
                    "filename": "spectral_reflectance_360_780.csv",
                    "measurement_columns": [
                        c for c in REFLECTANCE_COLUMNS if c in keep_header
                    ],
                    "required": ["Sample_ID", "Target"],
                    "expected": REFLECTANCE_COLUMNS,
                    "numeric_columns": [
                        c for c in REFLECTANCE_COLUMNS if c in keep_header
                    ],
                    "rows": split_hunter_rows(dict_rows)[1],
                },
            ]
        elif base == FTIR_FILENAME:
            numeric_cols = [
                h
                for h in keep_header
                if h not in (id_col, label_col) and h != ""
            ]
            splits = [
                {
                    "measurement_type": "ftir_atr",
                    "filename": "ftir_spectra_wide.csv",
                    "measurement_columns": numeric_cols,
                    "required": ["Sample ID", "Target"],
                    "expected": [],
                    "numeric_columns": numeric_cols,
                    "rows": dict_rows,
                }
            ]
        elif base == EFFICIENTNET_FILENAME:
            feature_cols = [h for h in keep_header if h.startswith("Feature_")]
            splits = [
                {
                    "measurement_type": "image_features_efficientnetb0",
                    "filename": "efficientnetb0_features.csv",
                    "measurement_columns": feature_cols,
                    "required": ["Sample_ID", "Target"],
                    "expected": [f"Feature_{i}" for i in range(1, 1281)],
                    "numeric_columns": feature_cols,
                    "rows": dict_rows,
                }
            ]
        else:
            stem = _sanitize_stem(Path(rel).stem)
            measurement_cols = [
                h for h in keep_header if h not in (id_col, label_col) and h != ""
            ]
            splits = [
                {
                    "measurement_type": stem,
                    "filename": f"{stem}.csv",
                    "measurement_columns": measurement_cols,
                    "required": [],
                    "expected": [],
                    "numeric_columns": measurement_cols,
                    "rows": dict_rows,
                }
            ]

        split_errors: List[str] = []
        for split in splits:
            split["schema_errors"] = validate_schema(
                keep_header,
                required_columns=split["required"],
                expected_columns=split["expected"],
            )
            if id_col is None:
                split["schema_errors"].append(
                    "no Sample_ID / 'Sample ID' column found; natural key unavailable"
                )
            split_errors.extend(
                f"{split['measurement_type']}: {e}" for e in split["schema_errors"]
            )
            # Non-numeric tallies for expected-numeric columns.
            bad = non_numeric_counts(split["rows"], split["numeric_columns"])
            if bad:
                info["non_numeric_in_numeric_columns"].update(bad)
        info["schema_errors"].extend(split_errors)

        for split in splits:
            mt = split["measurement_type"]
            measure_cols: List[str] = split["measurement_columns"]
            value_cols = list(measure_cols)
            if label_col and label_col not in value_cols:
                value_cols.append(label_col)
            try:
                if id_col:
                    kept, dedup_report = deduplicate_rows(
                        split["rows"], (id_col,), tuple(value_cols)
                    )
                else:
                    kept, dedup_report = list(split["rows"]), {
                        "dropped_exact_duplicates": [],
                        "duplicate_content_groups": [],
                    }
            except NaturalKeyConflictError as exc:
                quarantine.append(
                    {
                        "source_file": rel,
                        "measurement_type": mt,
                        "error": str(exc),
                        "reason": "natural-key conflict; no partial CSV published",
                    }
                )
                continue

            info["dropped_exact_duplicates"].extend(
                {"measurement_type": mt, **d}
                for d in dedup_report["dropped_exact_duplicates"]
            )
            info["duplicate_content_groups"].extend(
                {"measurement_type": mt, **g}
                for g in dedup_report["duplicate_content_groups"]
            )
            dup_content_of: Dict[str, str] = {}
            for group in dedup_report["duplicate_content_groups"]:
                keys = group["natural_keys"]
                for dup_key in keys[1:]:
                    dup_content_of[dup_key] = keys[0]

            out_rows: List[Dict[str, Any]] = []
            for row in kept:
                natural_key = normalize_value(row.get(id_col, "")) if id_col else ""
                original_label = (
                    normalize_value(row.get(label_col, "")) if label_col else ""
                )
                is_dup = "true" if natural_key in dup_content_of else "false"
                duplicate_of = dup_content_of.get(natural_key, "")
                out: Dict[str, Any] = {}
                if id_col:
                    out[id_col] = row.get(id_col, "")
                for col in measure_cols:
                    out[col] = row.get(col, "")
                if label_col:
                    out[label_col] = row.get(label_col, "")
                out.update(_provenance(rel, original_label))
                out["row_hash"] = compute_row_hash(
                    mt,
                    natural_key,
                    original_label,
                    [row.get(c, "") for c in measure_cols],
                )
                out["is_duplicate"] = is_dup
                out["duplicate_of"] = duplicate_of
                out_rows.append(out)

            fieldnames: List[str] = []
            if id_col:
                fieldnames.append(id_col)
            fieldnames.extend(measure_cols)
            if label_col:
                fieldnames.append(label_col)
            fieldnames.extend(
                PROVENANCE_COLUMNS + ["row_hash", "is_duplicate", "duplicate_of"]
            )
            # original_label already in PROVENANCE_COLUMNS; ensure order unique
            fieldnames = list(dict.fromkeys(fieldnames))

            written = _write_output(
                processed, mt, split["filename"], fieldnames, out_rows
            )
            written.update(
                {
                    "measurement_type": mt,
                    "source_file": rel,
                    "columns": fieldnames,
                }
            )
            outputs.append(written)
            info["outputs"].append(written["path"])
            row_counts[mt] = written["row_count"]

    # --- images (index only; bytes stay in raw/) ---------------------------
    image_entries = [e for e in input_files if e["kind"] == "image"]
    if image_entries:
        first_by_sha: Dict[str, str] = {}
        img_rows: List[Dict[str, Any]] = []
        img_errors: List[str] = []
        for entry in image_entries:
            rel = entry["name"]
            path = raw / rel
            derived = derive_image_label(Path(rel).name)
            dims = parse_image_dimensions(path)
            if dims is None:
                img_errors.append(f"{rel}: image dimensions could not be parsed")
                width_str, height_str = "", ""
            else:
                width_str, height_str = str(dims[0]), str(dims[1])
            sha = entry["sha256"]
            is_dup = "true" if sha in first_by_sha else "false"
            duplicate_of = first_by_sha.get(sha, "")
            if sha not in first_by_sha:
                first_by_sha[sha] = rel
            row: Dict[str, Any] = {
                "filename": Path(rel).name,
                "sample_id": derived["sample_id"],
                "filename_level_token": derived["filename_level_token"],
                "derived_from_filename": Path(rel).name,
                "sha256": sha,
                "size_bytes": str(entry["size_bytes"]),
                "width": width_str,
                "height": height_str,
                "raw_relative_path": rel,
            }
            row.update(_provenance(rel, derived["original_label"]))
            row["row_hash"] = compute_row_hash(
                "image_rgb",
                rel,
                derived["original_label"],
                [sha, str(entry["size_bytes"]), width_str, height_str],
            )
            row["is_duplicate"] = is_dup
            row["duplicate_of"] = duplicate_of
            img_rows.append(row)
            inventory_by_name[rel]["row_count"] = 1
            dup_group = (
                [{"sha256": sha, "filenames": [duplicate_of, rel]}]
                if is_dup == "true"
                else []
            )
            per_source[rel] = {
                "row_count": 1,
                "column_count": 0,
                "missing_by_column": {},
                "missing_total": 0,
                "schema_errors": [e for e in img_errors if e.startswith(rel)],
                "dropped_columns": [],
                "dropped_exact_duplicates": [],
                "duplicate_content_groups": dup_group,
                "non_numeric_in_numeric_columns": {},
                "outputs": ["image_rgb/image_index.csv"],
            }

        img_fieldnames = [
            "filename",
            "sample_id",
            "filename_level_token",
            "derived_from_filename",
            "sha256",
            "size_bytes",
            "width",
            "height",
            "raw_relative_path",
        ] + PROVENANCE_COLUMNS + ["row_hash", "is_duplicate", "duplicate_of"]
        img_fieldnames = list(dict.fromkeys(img_fieldnames))
        written = _write_output(
            processed, "image_rgb", "image_index.csv", img_fieldnames, img_rows
        )
        written.update(
            {
                "measurement_type": "image_rgb",
                "source_file": None,
                "columns": img_fieldnames,
                "dimension_parse_errors": img_errors,
            }
        )
        outputs.append(written)
        row_counts["image_rgb"] = written["row_count"]

    # --- everything else: inventory only -----------------------------------
    handled_kinds = {"csv", "excel", "image"}
    for entry in input_files:
        if entry["kind"] not in handled_kinds:
            reason = (
                f"inventory-only ({entry['kind']}): no tabular/image "
                "output produced for this kind"
            )
            skipped.append({"name": entry["name"], "reason": reason})
            inventory_by_name[entry["name"]]["row_count"] = 0
            per_source.setdefault(
                entry["name"],
                {
                    "row_count": 0,
                    "column_count": 0,
                    "missing_by_column": {},
                    "missing_total": 0,
                    "schema_errors": [],
                    "dropped_columns": [],
                    "dropped_exact_duplicates": [],
                    "duplicate_content_groups": [],
                    "non_numeric_in_numeric_columns": {},
                    "outputs": [],
                },
            )

    # input_files entries gain row_count for tabular/image/docx files.
    ordered_inputs = [inventory_by_name[e["name"]] for e in input_files]
    for e in ordered_inputs:
        e.setdefault("row_count", 1 if e["kind"] == "image" else 0)

    outputs_sorted = sorted(outputs, key=lambda o: o["path"])
    manifest: Dict[str, Any] = {
        "generator": "python.ingest_mendeley_colourimeter",
        "generator_version": GENERATOR_VERSION,
        "source_slug": SOURCE_SLUG,
        "source_url": SOURCE_URL,
        "source_doi": SOURCE_DOI,
        "licence": LICENCE,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "completeness": "partial" if quarantine else "complete",
        "input_files": ordered_inputs,
        "outputs": outputs_sorted,
        "per_source_file": per_source,
        "row_counts": row_counts,
        "skipped_files": skipped,
        "quarantine": quarantine,
        "openpyxl": openpyxl_status,
        "notes": [
            "raw/ is never written by ingestion; processed/ is fully regenerable from raw/.",
            "Missing values stay empty (never imputed); schema errors are reported in per_source_file and rows are preserved unless quarantined by a natural-key conflict.",
            "image original_label is derived mechanically from the T{level}S{nn} filename (README format); filename_level_token preserves the verbatim token.",
            "No modality is converted to, or treated as equivalent to, TCS3200 frequency counts.",
        ],
    }
    manifest_path = _write_manifest_atomic(processed, manifest)

    return {
        "status": "generated",
        "source_slug": SOURCE_SLUG,
        "raw_dir": str(raw),
        "processed_dir": str(processed),
        "manifest_path": str(manifest_path),
        "input_file_count": len(input_files),
        "row_counts": row_counts,
        "outputs": outputs_sorted,
        "per_source_file": per_source,
        "skipped_files": skipped,
        "quarantine": quarantine,
        "openpyxl": openpyxl_status,
        "manifest": manifest,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Ingest the mendeley_colourimeter raw download into "
            "separated processed CSVs (idempotent)."
        )
    )
    parser.add_argument(
        "--raw-dir",
        default=str(DEFAULT_RAW_DIR),
        help=f"raw input directory (default: {DEFAULT_RAW_DIR})",
    )
    parser.add_argument(
        "--processed-dir",
        default=str(DEFAULT_PROCESSED_DIR),
        help=f"processed output directory (default: {DEFAULT_PROCESSED_DIR})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="regenerate even if inputs/outputs are unchanged",
    )
    parser.add_argument(
        "--no-install-openpyxl",
        action="store_true",
        help="do not attempt to pip-install openpyxl when Excel files exist",
    )
    args = parser.parse_args(argv)

    try:
        report = run_ingestion(
            Path(args.raw_dir),
            Path(args.processed_dir),
            force=args.force,
            attempt_install_openpyxl=not args.no_install_openpyxl,
        )
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"status: {report['status']}")
    print(f"manifest: {report['manifest_path']}")
    print(f"input files: {report['input_file_count']}")
    for out in report["outputs"]:
        print(
            f"  {out['path']}: {out['row_count']} rows "
            f"sha256={out['sha256'][:12]}"
        )
    print(f"row_counts: {json.dumps(report['row_counts'], sort_keys=True)}")
    if report.get("openpyxl"):
        print(f"openpyxl: {report['openpyxl']}")
    for item in report.get("quarantine", []):
        print(f"quarantine: {item}", file=sys.stderr)
    for item in report.get("skipped_files", []):
        print(f"skipped: {item['name']} ({item['reason']})")
    return 1 if report.get("quarantine") else 0


if __name__ == "__main__":
    raise SystemExit(main())
