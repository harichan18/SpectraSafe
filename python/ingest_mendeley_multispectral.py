"""Ingestion for the mendeley_multispectral public dataset (DOI 10.17632/b7cwddkcjm.3).

Actual schema (verified from ``public_api.json`` and the on-disk tree):
image files only -- ``MSI_0.jpg`` .. ``MSI_9.jpg`` JPEGs (1280x1024 sampled)
arranged under 124 ``folder_id`` UUID directories, plus 32 identical copies of
``Acquisition_v141.exe``.  There are NO tabular (CSV/Excel) files in the real
download, NO adulteration-level labels, and NO wavelength/band definitions or
units stated anywhere in the API metadata or filenames.  Nothing here invents
them: ``original_label`` is empty for every multispectral row, and the filename
stem (e.g. ``MSI_0``) is preserved verbatim in ``band_suffix``.

Outputs (fully regenerable from ``raw/``; ``raw/`` is never written):
  processed/multispectral_image/multispectral_index.csv
      One row per image file.  JPGs are indexed only, never copied.
      ``Acquisition_v141.exe`` copies are inventory-only (recorded in the
      manifest, never executed, never present in processed rows).
  processed/tabular/<stem>.csv   (only if CSV/Excel files ever appear in raw/)
  processed/manifest.json        (ingestion manifest; see below)

Idempotency: the manifest records the full sha256 and size of every input
file and every output file plus per-output row counts.  A re-run whose inputs
(hash/size), public-API expectation fingerprint, and existing outputs all
match the manifest is a verified no-op: nothing is rewritten.  Changed inputs
regenerate whole output files via a temp sibling + atomic ``os.replace``;
rows are never appended to or patched, so re-runs cannot duplicate rows.

Deduplication is by flag, never by deletion: ``row_hash`` is the sha256 of
the canonical measurement content (image file sha256, or the normalized
tabular row) plus ``original_label`` (provenance columns excluded).  Exact
content duplicates stay in the output with ``is_duplicate=true`` and
``duplicate_of`` naming the first occurrence.  Natural-key collisions
(``(folder_id, filename)`` for images) with differing content are reported
as schema-validation errors in the manifest; rows are preserved.

Missing values stay empty and are counted in the manifest -- never imputed,
zero-filled, or fabricated.  Schema-validation problems (unparseable image
dimensions, unexpected filenames, size/sha mismatches against the public
API expectation, ragged CSV rows, duplicate headers, ...) are recorded in
the manifest's ``validation_errors`` and the affected rows are preserved.

Completeness gate: ``completeness`` is ``"complete"`` only when a public-API
expectation was supplied/found AND every expected file is present on disk
with matching size and sha256 AND no unexpected files are present.  Until
then it is ``"partial"`` with live counts (the real download is partial).

CLI (from the project root D:\\SpectraSafe):
    .venv\\Scripts\\python.exe -m python.ingest_mendeley_multispectral
    [--raw DIR] [--processed DIR] [--public-api PATH]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

# --------------------------------------------------------------------------
# Source identity (verbatim from discovery / public_api.json)
# --------------------------------------------------------------------------

SOURCE_SLUG = "mendeley_multispectral"
SOURCE_URL = "https://data.mendeley.com/datasets/b7cwddkcjm/3"
SOURCE_DOI = "10.17632/b7cwddkcjm.3"
LICENCE = "CC0 1.0"
LICENCE_FULL_NAME = "Public Domain Dedication"
LICENCE_TEXT = (
    "You can copy, modify, distribute and perform the work, even for "
    "commercial purposes, all without asking permission."
)
LICENCE_URL = "http://creativecommons.org/publicdomain/zero/1.0/"

MEASUREMENT_TYPE = "multispectral_image"
INDEX_FILENAME = "multispectral_index.csv"
GENERATOR = "python.ingest_mendeley_multispectral"
GENERATOR_VERSION = "1.0.0"

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RAW_DIR = _PROJECT_ROOT / "data_external" / SOURCE_SLUG / "raw"
DEFAULT_PROCESSED_DIR = _PROJECT_ROOT / "data_external" / SOURCE_SLUG / "processed"

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
TABULAR_SUFFIXES = {".csv", ".xlsx", ".xls"}
INVENTORY_ONLY_SUFFIXES = {".exe"}  # Acquisition_v141.exe: never executed, never in processed rows

_BAND_RE = re.compile(r"^MSI_\d+$")

INDEX_COLUMNS = [
    "source_slug",
    "source_url",
    "source_doi",
    "licence",
    "source_file",
    "original_label",
    "folder_id",
    "filename",
    "band_suffix",
    "raw_relative_path",
    "sha256",
    "size_bytes",
    "width",
    "height",
    "format",
    "is_duplicate",
    "duplicate_of",
    "row_hash",
]

PROVENANCE_COLUMNS = ["source_slug", "source_url", "source_doi", "licence", "source_file", "original_label"]


# --------------------------------------------------------------------------
# Small pure helpers
# --------------------------------------------------------------------------

def sha256_file(path: Path, _chunk: int = 1024 * 1024) -> str:
    """Return the full sha256 hex digest of a file (streaming read)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(_chunk), b""):
            h.update(block)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_row_hash(values: Sequence[tuple[str, str]]) -> str:
    """sha256 over normalized (stripped) name=value pairs joined by \\x1f.

    Provenance columns are excluded by the caller.  Deterministic for
    identical inputs, which is what makes dedup/idempotency checks stable.
    """
    canonical = "\x1f".join(f"{name}={value.strip()}" for name, value in values)
    return sha256_text(canonical)


def infer_kind(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".csv": "text/csv",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".exe": "application/x-msdownload",
    }.get(suffix, "application/octet-stream")


def parse_jpeg_dimensions(data: bytes) -> tuple[Optional[int], Optional[int]]:
    """Return (width, height) from the first JPEG SOF segment, stdlib only."""
    if len(data) < 4 or data[0] != 0xFF or data[1] != 0xD8:
        return None, None
    i = 2
    n = len(data)
    while i + 1 < n:
        if data[i] != 0xFF:
            return None, None
        # skip padding 0xFF bytes
        j = i + 1
        while j < n and data[j] == 0xFF:
            j += 1
        if j >= n:
            break
        marker = data[j]
        i = j + 1
        if marker == 0xD9 or marker == 0xDA:  # EOI / SOS: no SOF beyond this point
            break
        if marker == 0x01 or (0xD0 <= marker <= 0xD8):  # standalone markers, no length
            continue
        if i + 1 >= n:
            break
        seg_len = (data[i] << 8) | data[i + 1]
        if seg_len < 2:
            break
        # SOF0..SOF15 except DHT(C4), JPG(C8), DAC(CC)
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 8 < n:
                height = (data[i + 3] << 8) | data[i + 4]
                width = (data[i + 5] << 8) | data[i + 6]
                return width, height
            return None, None
        i += seg_len
    return None, None


def parse_png_dimensions(data: bytes) -> tuple[Optional[int], Optional[int]]:
    """Return (width, height) from a PNG IHDR chunk, stdlib only."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None, None
    if data[12:16] != b"IHDR":
        return None, None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def parse_image_dimensions(path: Path) -> tuple[Optional[int], Optional[int], str]:
    """Return (width, height, format) for an image file; (None, None, '') on failure."""
    with path.open("rb") as fh:
        head = fh.read(1024 * 1024)
    if head.startswith(b"\xff\xd8"):
        width, height = parse_jpeg_dimensions(head)
        return width, height, "JPEG"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        width, height = parse_png_dimensions(head)
        return width, height, "PNG"
    return None, None, ""


# --------------------------------------------------------------------------
# Public-API expectation (completeness gate)
# --------------------------------------------------------------------------

@dataclass
class ExpectedFiles:
    files: dict[str, dict[str, Any]] = field(default_factory=dict)  # rel posix -> {size, sha256, content_type}
    source_sha256: str = ""
    source_size_bytes: int = 0

    @property
    def total(self) -> int:
        return len(self.files)

    def counts_by_suffix(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for rel in self.files:
            suffix = Path(rel).suffix.lower()
            counts[suffix] = counts.get(suffix, 0) + 1
        return counts

    def folder_count(self) -> int:
        return len({Path(rel).parent.as_posix() for rel in self.files if Path(rel).parent.as_posix() not in ("", ".")})


def load_expected(public_api_path: Optional[Path]) -> Optional[ExpectedFiles]:
    """Load expected files from a Mendeley public_api.json, or None if absent/unreadable."""
    if public_api_path is None or not Path(public_api_path).is_file():
        return None
    try:
        payload = json.loads(Path(public_api_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    raw_files = payload.get("files")
    if not isinstance(raw_files, list):
        return None
    expected = ExpectedFiles(
        source_sha256=sha256_file(Path(public_api_path)),
        source_size_bytes=Path(public_api_path).stat().st_size,
    )
    for entry in raw_files:
        if not isinstance(entry, dict):
            continue
        filename = entry.get("filename")
        if not filename:
            continue
        folder_id = entry.get("folder_id") or ""
        rel = f"{folder_id}/{filename}" if folder_id else str(filename)
        details = entry.get("content_details") or {}
        expected.files[rel] = {
            "size": details.get("size", entry.get("size")),
            "sha256": details.get("sha256_hash"),
            "content_type": details.get("content_type"),
        }
    return expected


def evaluate_completeness(
    expected: Optional[ExpectedFiles],
    inputs_by_rel: dict[str, dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    """Compare on-disk inventory against the API expectation (if any)."""
    on_disk_total = len(inputs_by_rel)
    if expected is None:
        return "partial", {
            "expected": None,
            "on_disk_total": on_disk_total,
            "reason": "no public_api expectation available; completeness cannot be verified",
        }
    matched = 0
    size_mismatches: list[str] = []
    sha_mismatches: list[str] = []
    missing: list[str] = []
    for rel, exp in expected.files.items():
        actual = inputs_by_rel.get(rel)
        if actual is None:
            missing.append(rel)
            continue
        ok = True
        if exp.get("size") is not None and int(exp["size"]) != int(actual["size_bytes"]):
            size_mismatches.append(rel)
            ok = False
        if exp.get("sha256") and str(exp["sha256"]).lower() != str(actual["sha256"]).lower():
            sha_mismatches.append(rel)
            ok = False
        if ok:
            matched += 1
    unexpected = sorted(rel for rel in inputs_by_rel if rel not in expected.files)
    complete = (
        matched == expected.total
        and not missing
        and not size_mismatches
        and not sha_mismatches
        and not unexpected
    )
    details: dict[str, Any] = {
        "expected": {
            "total": expected.total,
            "by_suffix": expected.counts_by_suffix(),
            "folders": expected.folder_count(),
        },
        "on_disk_total": on_disk_total,
        "matched": matched,
        "missing_count": len(missing),
        "missing_sample": missing[:20],
        "size_mismatch_count": len(size_mismatches),
        "size_mismatches": size_mismatches[:20],
        "sha_mismatch_count": len(sha_mismatches),
        "sha_mismatches": sha_mismatches[:20],
        "unexpected_count": len(unexpected),
        "unexpected_sample": unexpected[:20],
        "reason": "complete" if complete else "on-disk files do not yet match the API expectation (partial download)",
    }
    return ("complete" if complete else "partial"), details


# --------------------------------------------------------------------------
# Tabular ingestion (CSV / Excel) -- not present in the real download today,
# implemented so any tabular file that appears in raw/ is ingested generically.
# --------------------------------------------------------------------------

def normalize_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if hasattr(value, "isoformat"):  # date/datetime from Excel
        return value.isoformat()
    return str(value)


@dataclass
class TabularData:
    columns: list[str]
    rows: list[dict[str, str]]
    missing_per_column: dict[str, int]
    dropped_columns: list[dict[str, Any]]
    validation_errors: list[dict[str, Any]]
    skipped_blank_rows: int = 0


def _finalize_tabular(
    raw_header: list[str],
    raw_rows: list[list[str]],
    source_file: str,
) -> TabularData:
    errors: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    if not raw_header:
        return TabularData([], [], {}, dropped, [{"source_file": source_file, "error": "empty file / no header row"}])

    # Trailing empty-named columns (e.g. FTIR-style trailing comma) are dropped and recorded.
    last_named = -1
    for idx, name in enumerate(raw_header):
        if name.strip() != "":
            last_named = idx
    kept_header = list(raw_header[: last_named + 1]) if last_named >= 0 else []
    for idx in range(last_named + 1, len(raw_header)):
        dropped.append({"column_index": idx, "column_name": raw_header[idx], "reason": "dropped trailing empty-named column"})

    columns: list[str] = []
    seen: dict[str, int] = {}
    for idx, name in enumerate(kept_header):
        clean = name.strip()
        if clean == "":
            renamed = f"__unnamed_{idx + 1}"
            errors.append({"source_file": source_file, "error": f"empty column header at index {idx}; renamed to {renamed}"})
            clean = renamed
        if clean in seen:
            seen[clean] += 1
            renamed = f"{clean}__{seen[clean]}"
            errors.append({"source_file": source_file, "error": f"duplicate column header {clean!r} at index {idx}; renamed to {renamed}"})
            clean = renamed
        else:
            seen[clean] = 1
        columns.append(clean)

    rows: list[dict[str, str]] = []
    skipped_blank = 0
    for row_number, raw in enumerate(raw_rows, start=2):  # header is row 1
        if len(raw) == 0 or all(cell.strip() == "" for cell in raw):
            skipped_blank += 1
            continue
        cells = list(raw[: last_named + 1]) if last_named >= 0 else []
        extra = list(raw[last_named + 1 :]) if last_named >= 0 else list(raw)
        # Values under dropped trailing columns that are non-empty are preserved in __extra__.
        extra = [c for c in extra if c.strip() != ""]
        if len(raw) > len(kept_header) and extra:
            errors.append({
                "source_file": source_file,
                "row_number": row_number,
                "error": f"row has {len(raw)} cells, header has {len(raw_header)}; extra values preserved in __extra__",
            })
        if len(cells) < len(columns):
            errors.append({
                "source_file": source_file,
                "row_number": row_number,
                "error": f"row has {len(cells)} cells, expected {len(columns)}; padded with empty strings",
            })
            cells += [""] * (len(columns) - len(cells))
        row = dict(zip(columns, cells))
        if extra:
            row["__extra__"] = "\x1f".join(extra)
        rows.append(row)

    if any("__extra__" in r for r in rows) and "__extra__" not in columns:
        columns.append("__extra__")
        for r in rows:
            r.setdefault("__extra__", "")

    missing = {col: sum(1 for r in rows if r.get(col, "") == "") for col in columns}
    return TabularData(columns, rows, missing, dropped, errors, skipped_blank)


def read_csv_rows(path: Path) -> TabularData:
    source_file = path.name
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return TabularData([], [], {}, [], [{"source_file": source_file, "error": f"cannot decode as utf-8: {exc}"}])
    parsed = list(csv.reader(io.StringIO(text)))
    if not parsed:
        return _finalize_tabular([], [], source_file)
    return _finalize_tabular(parsed[0], parsed[1:], source_file)


def read_excel_rows(path: Path) -> TabularData:
    """Read the first sheet of an .xlsx file via openpyxl (lazy import)."""
    source_file = path.name
    try:
        import openpyxl  # type: ignore[import-not-found]
    except ImportError:
        return TabularData([], [], {}, [], [{"source_file": source_file, "error": "openpyxl is not installed; Excel file not ingested"}])
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:  # malformed workbook: report, preserve no rows
        return TabularData([], [], {}, [], [{"source_file": source_file, "error": f"cannot open workbook: {exc}"}])
    try:
        ws = wb.active
        raw = [[normalize_cell(c) for c in row] for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    if not raw:
        return _finalize_tabular([], [], source_file)
    return _finalize_tabular(raw[0], raw[1:], source_file)


def _pip_install_openpyxl() -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "openpyxl"],
            capture_output=True, text=True, timeout=300,
        )
    except Exception as exc:  # pragma: no cover - environment dependent
        return False, f"pip install failed to run: {exc}"
    tail = (proc.stdout or "")[-500:] + (proc.stderr or "")[-500:]
    return proc.returncode == 0, tail.strip()


def ensure_openpyxl(
    excel_paths: Sequence[Path],
    installer: Callable[[], tuple[bool, str]] = _pip_install_openpyxl,
) -> dict[str, Any]:
    """If Excel files exist and openpyxl is missing, try installing it (reported, never fatal)."""
    report: dict[str, Any] = {"needed": bool(excel_paths), "available": False, "attempted": False, "installed": False, "detail": ""}
    if not excel_paths:
        report["detail"] = "no Excel files in raw/; openpyxl not required"
        return report
    try:
        import openpyxl  # noqa: F401
        report.update(available=True, detail="openpyxl already installed")
        return report
    except ImportError:
        pass
    report["attempted"] = True
    ok, detail = installer()
    report["installed"] = ok
    report["detail"] = detail
    if ok:
        try:
            import openpyxl  # noqa: F401
            report["available"] = True
        except ImportError:
            report["detail"] = detail + " (pip reported success but import still fails)"
    return report


# --------------------------------------------------------------------------
# Core ingestion
# --------------------------------------------------------------------------

@dataclass
class IngestResult:
    unchanged: bool
    completeness: str
    row_counts: dict[str, int]
    manifest_path: Path
    outputs: dict[str, dict[str, Any]]
    validation_errors: list[dict[str, Any]]
    summary: dict[str, Any] = field(default_factory=dict)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{path.name}")
    tmp.write_bytes(data)
    tmp.replace(path)


def _csv_bytes(columns: list[str], rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({col: row.get(col, "") for col in columns})
    return buf.getvalue().encode("utf-8")


def _load_existing_manifest(processed_dir: Path) -> Optional[dict[str, Any]]:
    manifest_path = processed_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _inputs_fingerprint_matches(existing: dict[str, Any], inputs: list[dict[str, Any]], api_fingerprint: Optional[dict[str, Any]]) -> bool:
    if existing.get("generator_version") != GENERATOR_VERSION:
        return False
    if existing.get("public_api") != api_fingerprint:
        return False
    old_files = (existing.get("inputs") or {}).get("files")
    if not isinstance(old_files, list) or len(old_files) != len(inputs):
        return False
    for old, new in zip(old_files, inputs):
        if old.get("name") != new["name"] or old.get("size_bytes") != new["size_bytes"] or old.get("sha256") != new["sha256"]:
            return False
    return True


def _outputs_still_match(processed_dir: Path, existing: dict[str, Any]) -> bool:
    outputs = existing.get("outputs") or {}
    if not isinstance(outputs, dict) or not outputs:
        return False
    for rel, meta in outputs.items():
        target = processed_dir / rel
        if not target.is_file():
            return False
        if sha256_file(target) != meta.get("sha256"):
            return False
    return True


def ingest(
    raw_dir: Path,
    processed_dir: Path,
    public_api_path: Optional[Path] = None,
    *,
    source_url: str = SOURCE_URL,
    source_doi: str = SOURCE_DOI,
    licence: str = LICENCE,
    try_install_openpyxl: bool = True,
) -> IngestResult:
    raw_dir = Path(raw_dir)
    processed_dir = Path(processed_dir)
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"raw directory not found: {raw_dir}")

    if public_api_path is None:
        candidate = raw_dir.parent / "public_api.json"
        public_api_path = candidate if candidate.is_file() else None
    expected = load_expected(Path(public_api_path) if public_api_path else None)
    api_fingerprint: Optional[dict[str, Any]] = None
    if expected is not None:
        api_fingerprint = {
            "name": Path(public_api_path).name,  # type: ignore[arg-type]
            "sha256": expected.source_sha256,
            "size_bytes": expected.source_size_bytes,
            "expected_files": expected.total,
        }

    # ---- inventory -------------------------------------------------------
    all_files = sorted(
        (p for p in raw_dir.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(raw_dir).as_posix(),
    )
    inputs: list[dict[str, Any]] = []
    inputs_by_rel: dict[str, dict[str, Any]] = {}
    for path in all_files:
        rel = path.relative_to(raw_dir).as_posix()
        entry = {
            "name": rel,
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "kind": infer_kind(path),
            "path": path,
        }
        inputs.append(entry)
        inputs_by_rel[rel] = entry

    completeness, completeness_details = evaluate_completeness(expected, inputs_by_rel)

    validation_errors: list[dict[str, Any]] = []

    # Expected-vs-on-disk mismatches are validation findings (rows preserved).
    if expected is not None:
        for rel in completeness_details.get("size_mismatches", []):
            validation_errors.append({"source_file": rel, "error": "size mismatch against public_api expectation"})
        for rel in completeness_details.get("sha_mismatches", []):
            validation_errors.append({"source_file": rel, "error": "sha256 mismatch against public_api expectation"})

    # ---- image index -----------------------------------------------------
    image_inputs = [e for e in inputs if Path(e["name"]).suffix.lower() in IMAGE_SUFFIXES]
    inventory_only = [
        e for e in inputs
        if Path(e["name"]).suffix.lower() in INVENTORY_ONLY_SUFFIXES
        or (
            Path(e["name"]).suffix.lower() not in IMAGE_SUFFIXES
            and Path(e["name"]).suffix.lower() not in TABULAR_SUFFIXES
            and Path(e["name"]).suffix.lower() not in INVENTORY_ONLY_SUFFIXES
        )
    ]
    tabular_inputs = [e for e in inputs if Path(e["name"]).suffix.lower() in TABULAR_SUFFIXES]
    for entry in inputs:
        if entry in inventory_only and Path(entry["name"]).suffix.lower() not in INVENTORY_ONLY_SUFFIXES:
            validation_errors.append({"source_file": entry["name"], "error": f"unsupported file type {Path(entry['name']).suffix!r}; inventoried only, not indexed"})

    image_rows: list[dict[str, str]] = []
    seen_row_hash: dict[str, str] = {}   # row_hash -> first raw_relative_path
    natural_keys: dict[tuple[str, str], list[str]] = {}  # (folder_id.lower, filename.lower) -> [row_hash]
    duplicate_groups_map: dict[str, list[str]] = {}

    for entry in image_inputs:
        rel = entry["name"]
        path: Path = entry["path"]
        rel_path = Path(rel)
        folder_id = "" if rel_path.parent.as_posix() == "." else rel_path.parent.as_posix()
        filename = rel_path.name
        band_suffix = rel_path.stem
        original_label = ""  # no labels stated in source; never inferred

        width, height, fmt = parse_image_dimensions(path)
        if width is None or height is None:
            validation_errors.append({"source_file": rel, "error": "could not parse image dimensions (missing or corrupt image header)"})
        if not _BAND_RE.match(band_suffix):
            validation_errors.append({"source_file": rel, "error": f"unexpected image filename {filename!r}; expected MSI_<digits>.jpg pattern, preserved verbatim"})

        row_hash = canonical_row_hash([
            ("image_sha256", entry["sha256"]),
            ("original_label", original_label),
        ])
        is_duplicate = row_hash in seen_row_hash
        duplicate_of = seen_row_hash.get(row_hash, "")
        if not is_duplicate:
            seen_row_hash[row_hash] = rel
        duplicate_groups_map.setdefault(row_hash, []).append(rel)
        natural_keys.setdefault((folder_id.lower(), filename.lower()), []).append(row_hash)

        image_rows.append({
            "source_slug": SOURCE_SLUG,
            "source_url": source_url,
            "source_doi": source_doi,
            "licence": licence,
            "source_file": rel,
            "original_label": original_label,
            "folder_id": folder_id,
            "filename": filename,
            "band_suffix": band_suffix,
            "raw_relative_path": rel,
            "sha256": entry["sha256"],
            "size_bytes": str(entry["size_bytes"]),
            "width": "" if width is None else str(width),
            "height": "" if height is None else str(height),
            "format": fmt,
            "is_duplicate": "true" if is_duplicate else "false",
            "duplicate_of": duplicate_of,
            "row_hash": row_hash,
        })

    for (folder_key, filename_key), hashes in sorted(natural_keys.items()):
        if len(hashes) > 1 and len(set(hashes)) > 1:
            validation_errors.append({
                "source_file": filename_key,
                "folder_id": folder_key,
                "error": "natural-key collision (folder_id, filename) with differing content; rows preserved",
            })

    duplicate_groups = [
        {
            "row_hash": row_hash,
            "sha256": next(e["sha256"] for e in inputs if e["name"] == paths[0]),
            "count": len(paths),
            "raw_relative_paths": paths,
            "duplicate_of": paths[0],
        }
        for row_hash, paths in sorted(duplicate_groups_map.items())
        if len(paths) > 1
    ]

    outputs_data: dict[str, tuple[list[str], list[dict[str, str]]]] = {
        f"{MEASUREMENT_TYPE}/{INDEX_FILENAME}": (INDEX_COLUMNS, image_rows)
    }
    input_row_counts: dict[str, int] = {e["name"]: 1 for e in image_inputs}
    missing_values: dict[str, dict[str, int]] = {
        f"{MEASUREMENT_TYPE}/{INDEX_FILENAME}": {
            col: sum(1 for r in image_rows if r.get(col, "") == "") for col in INDEX_COLUMNS
        }
    }
    dropped_columns: list[dict[str, Any]] = []
    openpyxl_report: dict[str, Any] = {"needed": False, "available": False, "attempted": False, "installed": False, "detail": "no Excel files in raw/; openpyxl not required"}

    # ---- tabular (only when such files exist) ----------------------------
    if tabular_inputs:
        excel_paths = [e["path"] for e in tabular_inputs if e["path"].suffix.lower() in (".xlsx", ".xls")]
        if excel_paths and try_install_openpyxl:
            openpyxl_report = ensure_openpyxl(excel_paths)
        elif excel_paths:
            openpyxl_report = ensure_openpyxl(excel_paths, installer=lambda: (False, "installation disabled by caller"))
        else:
            openpyxl_report = ensure_openpyxl([])
        for entry in tabular_inputs:
            path: Path = entry["path"]
            rel = entry["name"]
            data = read_csv_rows(path) if path.suffix.lower() == ".csv" else read_excel_rows(path)
            validation_errors.extend(data.validation_errors)
            dropped_columns.extend({"source_file": rel, **d} for d in data.dropped_columns)
            columns = PROVENANCE_COLUMNS + [c for c in data.columns if c not in PROVENANCE_COLUMNS] + ["row_hash", "is_duplicate", "duplicate_of"]
            rows: list[dict[str, str]] = []
            seen: dict[str, str] = {}
            for row in data.rows:
                row_hash = canonical_row_hash(
                    [(c, row.get(c, "")) for c in data.columns] + [("original_label", "")]
                )
                is_dup = row_hash in seen
                if not is_dup:
                    seen[row_hash] = row_hash
                out = {
                    "source_slug": SOURCE_SLUG,
                    "source_url": source_url,
                    "source_doi": source_doi,
                    "licence": licence,
                    "source_file": rel,
                    "original_label": "",
                    **row,
                    "row_hash": row_hash,
                    "is_duplicate": "true" if is_dup else "false",
                    "duplicate_of": row_hash if is_dup else "",
                }
                rows.append(out)
            stem = Path(rel).stem
            out_rel = f"tabular/{stem}.csv"
            outputs_data[out_rel] = (columns, rows)
            input_row_counts[rel] = len(rows)
            missing_values[out_rel] = {c: sum(1 for r in rows if r.get(c, "") == "") for c in columns}

    # ---- idempotency: verified no-op --------------------------------------
    manifest_path = processed_dir / "manifest.json"
    existing = _load_existing_manifest(processed_dir)
    if (
        existing is not None
        and _inputs_fingerprint_matches(existing, inputs, api_fingerprint)
        and set((existing.get("outputs") or {}).keys()) == set(outputs_data.keys())
        and _outputs_still_match(processed_dir, existing)
    ):
        row_counts = {rel: int(meta.get("row_count", 0)) for rel, meta in existing["outputs"].items()}
        return IngestResult(
            unchanged=True,
            completeness=str(existing.get("completeness", completeness)),
            row_counts=row_counts,
            manifest_path=manifest_path,
            outputs=existing["outputs"],
            validation_errors=list(existing.get("validation_errors", [])),
            summary={"action": "unchanged", "wrote_files": 0},
        )

    # ---- regenerate outputs atomically ------------------------------------
    processed_dir.mkdir(parents=True, exist_ok=True)
    outputs_meta: dict[str, Any] = {}
    for out_rel, (columns, rows) in sorted(outputs_data.items()):
        payload = _csv_bytes(columns, rows)
        target = processed_dir / out_rel
        _atomic_write_bytes(target, payload)
        outputs_meta[out_rel] = {
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "row_count": len(rows),
            "columns": columns,
        }

    manifest: dict[str, Any] = {
        "generator": GENERATOR,
        "generator_version": GENERATOR_VERSION,
        "source_slug": SOURCE_SLUG,
        "source_url": source_url,
        "source_doi": source_doi,
        "licence": licence,
        "licence_full_name": LICENCE_FULL_NAME,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "completeness": completeness,
        "completeness_details": completeness_details,
        "public_api": api_fingerprint,
        "inputs": {
            "file_count": len(inputs),
            "files": [
                {"name": e["name"], "size_bytes": e["size_bytes"], "sha256": e["sha256"], "kind": e["kind"]}
                for e in inputs
            ],
            "image_file_count": len(image_inputs),
            "tabular_file_count": len(tabular_inputs),
            "inventory_only_file_count": len(inventory_only),
            "inventory_only_extensions": sorted({Path(e["name"]).suffix.lower() for e in inventory_only}),
        },
        "outputs": outputs_meta,
        "row_counts": {rel: meta["row_count"] for rel, meta in outputs_meta.items()},
        "input_row_counts": dict(sorted(input_row_counts.items())),
        "missing_values": missing_values,
        "missing_note": "Empty cells are preserved and counted here; never imputed. original_label is empty for every row because no labels are stated in this source.",
        "validation_errors": validation_errors,
        "dropped_columns": dropped_columns,
        "duplicate_groups": duplicate_groups,
        "provenance_columns": PROVENANCE_COLUMNS,
        "openpyxl": openpyxl_report,
        "notes": [
            "raw/ was read only; images are indexed, never copied into processed/.",
            "Acquisition_v141.exe copies are inventory-only: never executed and never in processed rows.",
            "No adulteration labels, wavelengths, or units are stated in the source; none are inferred.",
        ],
    }
    _atomic_write_bytes(manifest_path, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"))

    return IngestResult(
        unchanged=False,
        completeness=completeness,
        row_counts=manifest["row_counts"],
        manifest_path=manifest_path,
        outputs=outputs_meta,
        validation_errors=validation_errors,
        summary={"action": "regenerated", "wrote_files": len(outputs_meta) + 1},
    )


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ingest the mendeley_multispectral dataset (image index + provenance manifest).",
    )
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW_DIR, help=f"raw input directory (default: {DEFAULT_RAW_DIR})")
    parser.add_argument("--processed", type=Path, default=DEFAULT_PROCESSED_DIR, help=f"processed output directory (default: {DEFAULT_PROCESSED_DIR})")
    parser.add_argument("--public-api", type=Path, default=None, help="path to public_api.json (default: <raw>/../public_api.json if present)")
    args = parser.parse_args(argv)

    try:
        result = ingest(args.raw, args.processed, args.public_api)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"source: {SOURCE_SLUG} ({SOURCE_DOI}, {LICENCE})")
    print(f"completeness: {result.completeness}")
    for rel, count in sorted(result.row_counts.items()):
        print(f"  {rel}: {count} rows")
    print(f"validation_errors: {len(result.validation_errors)}")
    for err in result.validation_errors[:20]:
        print(f"  - {err.get('source_file', '')}: {err.get('error', '')}")
    if len(result.validation_errors) > 20:
        print(f"  ... and {len(result.validation_errors) - 20} more (see manifest.json)")
    if result.unchanged:
        print("unchanged: inputs and outputs hash-match the existing manifest; no files rewritten (idempotent no-op)")
    else:
        print(f"regenerated: wrote {result.summary.get('wrote_files', 0)} file(s)")
    print(f"manifest: {result.manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
