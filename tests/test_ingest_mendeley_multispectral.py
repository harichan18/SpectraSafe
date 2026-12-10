"""Tests for python.ingest_mendeley_multispectral.

Fixtures are tiny synthetic files (hand-built minimal JPEGs, small CSVs)
matching the REAL mendeley_multispectral schema discovered on disk:
``MSI_<n>.jpg`` images under ``folder_id`` directories plus identical
``Acquisition_v141.exe`` copies, no labels, no tabular files in raw/.
"""

from __future__ import annotations

import csv
import hashlib
import json
import struct
from pathlib import Path

import pytest

from python.ingest_mendeley_multispectral import (
    LICENCE,
    SOURCE_DOI,
    SOURCE_URL,
    canonical_row_hash,
    ensure_openpyxl,
    ingest,
    main,
    parse_jpeg_dimensions,
    parse_png_dimensions,
    read_csv_rows,
    sha256_file,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REAL_RAW = PROJECT_ROOT / "data_external" / "mendeley_multispectral" / "raw"


def minimal_jpeg(width: int = 1280, height: int = 1024, tag: bytes = b"\x01") -> bytes:
    """Smallest well-formed-enough JPEG: SOI + SOF0 segment + EOI."""
    sof_payload = b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    sof = b"\xff\xc0" + struct.pack(">H", len(sof_payload) + 2) + sof_payload
    # A COM segment carrying `tag` so distinct files get distinct bytes.
    com = b"\xff\xfe" + struct.pack(">H", len(tag) + 2) + tag
    return b"\xff\xd8" + com + sof + b"\xff\xd9"


def write_image(raw: Path, folder: str, name: str, data: bytes) -> Path:
    path = raw / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def read_index(processed: Path) -> list[dict[str, str]]:
    with (processed / "multispectral_image" / "multispectral_index.csv").open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def make_public_api(raw: Path, entries: list[tuple[str, str, Path]]) -> Path:
    """entries: (folder_id, filename, on-disk path) -> writes public_api.json next to raw/."""
    files = []
    for folder_id, filename, path in entries:
        data = path.read_bytes()
        files.append({
            "filename": filename,
            "id": "synthetic-id",
            "folder_id": folder_id,
            "content_details": {
                "sha256_hash": hashlib.sha256(data).hexdigest(),
                "content_type": "image/jpeg",
                "size": len(data),
            },
            "size": len(data),
            "status": "synthetic",
        })
    api_path = raw.parent / "public_api.json"
    api_path.write_text(json.dumps({"doi": {"id": SOURCE_DOI}, "files": files}), encoding="utf-8")
    return api_path


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_sha256_file_matches_hashlib():
    import tempfile, os
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.bin"
        p.write_bytes(b"abc")
        assert sha256_file(p) == hashlib.sha256(b"abc").hexdigest()


def test_parse_jpeg_dimensions():
    assert parse_jpeg_dimensions(minimal_jpeg(640, 480)) == (640, 480)
    assert parse_jpeg_dimensions(b"not a jpeg") == (None, None)
    assert parse_jpeg_dimensions(b"\xff\xd8\xff") == (None, None)


def test_parse_png_dimensions():
    png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 3, 5) + b"\x08\x00\x00\x00\x00"
    assert parse_png_dimensions(png) == (3, 5)
    assert parse_png_dimensions(b"\x89PNG") == (None, None)


def test_canonical_row_hash_strips_and_is_deterministic():
    a = canonical_row_hash([("k", "  v "), ("original_label", "")])
    b = canonical_row_hash([("k", "v"), ("original_label", "")])
    assert a == b
    assert a != canonical_row_hash([("k", "w"), ("original_label", "")])


def test_read_csv_rows_missing_stays_empty_and_trailing_empty_column_dropped(tmp_path):
    path = tmp_path / "mini.csv"
    path.write_text("Sample ID,Target,\nS1,0%,\nS2,,\n", encoding="utf-8")
    data = read_csv_rows(path)
    assert data.columns == ["Sample ID", "Target"]
    assert data.dropped_columns and "trailing empty-named" in data.dropped_columns[0]["reason"]
    assert data.rows[0] == {"Sample ID": "S1", "Target": "0%"}
    assert data.rows[1]["Target"] == ""  # missing stays empty, never imputed
    assert data.missing_per_column == {"Sample ID": 0, "Target": 1}


def test_read_csv_rows_schema_validation_preserves_rows(tmp_path):
    path = tmp_path / "ragged.csv"
    path.write_text("a,a\n1,2,3\n4\n", encoding="utf-8")
    data = read_csv_rows(path)
    assert data.columns == ["a", "a__2", "__extra__"]
    assert len(data.rows) == 2  # both ragged rows preserved
    assert data.rows[0]["__extra__"] == "3"
    assert data.rows[1]["a__2"] == ""
    assert len(data.validation_errors) >= 2


def test_ensure_openpyxl_no_excel_files():
    report = ensure_openpyxl([])
    assert report["needed"] is False
    assert report["attempted"] is False


# ---------------------------------------------------------------------------
# Ingestion on synthetic fixtures matching the real schema
# ---------------------------------------------------------------------------

@pytest.fixture()
def synthetic_raw(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    p1 = write_image(raw, "folder-aaa", "MSI_0.jpg", minimal_jpeg(tag=b"A"))
    p2 = write_image(raw, "folder-aaa", "MSI_1.jpg", minimal_jpeg(tag=b"B"))
    p3 = write_image(raw, "folder-bbb", "MSI_0.jpg", minimal_jpeg(tag=b"C"))
    return raw, [( "folder-aaa", "MSI_0.jpg", p1), ("folder-aaa", "MSI_1.jpg", p2), ("folder-bbb", "MSI_0.jpg", p3)]


def test_ingest_image_index_schema_and_provenance(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    processed = tmp_path / "processed"
    result = ingest(raw, processed, make_public_api(raw, entries))

    rows = read_index(processed)
    assert len(rows) == 3
    assert result.row_counts["multispectral_image/multispectral_index.csv"] == 3
    by_rel = {r["raw_relative_path"]: r for r in rows}
    row = by_rel["folder-aaa/MSI_0.jpg"]
    assert row["source_url"] == SOURCE_URL
    assert row["source_doi"] == SOURCE_DOI
    assert row["licence"] == LICENCE == "CC0 1.0"
    assert row["source_file"] == "folder-aaa/MSI_0.jpg"
    assert row["original_label"] == ""  # no labels stated in this source
    assert row["folder_id"] == "folder-aaa"
    assert row["band_suffix"] == "MSI_0"
    assert row["width"] == "1280" and row["height"] == "1024"
    assert row["sha256"] == hashlib.sha256(minimal_jpeg(tag=b"A")).hexdigest()
    assert row["is_duplicate"] == "false" and row["duplicate_of"] == ""
    assert result.completeness == "complete"


def test_ingest_is_idempotent_second_run_is_noop(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    processed = tmp_path / "processed"
    ingest(raw, processed, make_public_api(raw, entries))
    index_bytes_1 = (processed / "multispectral_image" / "multispectral_index.csv").read_bytes()
    manifest_bytes_1 = (processed / "manifest.json").read_bytes()

    result2 = ingest(raw, processed, make_public_api(raw, entries))
    assert result2.unchanged is True
    assert (processed / "multispectral_image" / "multispectral_index.csv").read_bytes() == index_bytes_1
    assert (processed / "manifest.json").read_bytes() == manifest_bytes_1

    rows = read_index(processed)
    assert len(rows) == 3, "re-run must never duplicate rows"
    manifest = json.loads(manifest_bytes_1)
    assert manifest["inputs"]["file_count"] == 3
    assert all(len(f["sha256"]) == 64 for f in manifest["inputs"]["files"])
    assert manifest["row_counts"]["multispectral_image/multispectral_index.csv"] == 3


def test_duplicate_content_flagged_never_deleted(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    write_image(raw, "folder-ccc", "MSI_9.jpg", minimal_jpeg(tag=b"A"))  # byte-identical to folder-aaa/MSI_0.jpg
    processed = tmp_path / "processed"
    ingest(raw, processed, make_public_api(raw, entries))
    rows = {r["raw_relative_path"]: r for r in read_index(processed)}
    assert len(rows) == 4  # duplicate retained, flagged
    dup = rows["folder-ccc/MSI_9.jpg"]
    assert dup["is_duplicate"] == "true"
    assert dup["duplicate_of"] == "folder-aaa/MSI_0.jpg"
    assert dup["row_hash"] == rows["folder-aaa/MSI_0.jpg"]["row_hash"]


def test_exe_inventory_only_never_in_processed(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    exe = write_image(raw, "folder-aaa", "Acquisition_v141.exe", b"MZ synthetic exe bytes")
    processed = tmp_path / "processed"
    ingest(raw, processed, make_public_api(raw, entries))
    rows = read_index(processed)
    assert all(not r["filename"].endswith(".exe") for r in rows)
    assert not list(processed.rglob("*.exe"))
    manifest = json.loads((processed / "manifest.json").read_text(encoding="utf-8"))
    names = [f["name"] for f in manifest["inputs"]["files"]]
    assert "folder-aaa/Acquisition_v141.exe" in names  # inventoried...
    assert exe.is_file()                               # ...and untouched


def test_partial_completeness_gate(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    processed = tmp_path / "processed"
    api = make_public_api(raw, entries[:2])  # expect only 2, but 3 on disk -> unexpected
    result = ingest(raw, processed, api)
    assert result.completeness == "partial"

    raw2 = tmp_path / "case2" / "raw"
    raw2.mkdir(parents=True)
    only = write_image(raw2, "f1", "MSI_0.jpg", minimal_jpeg(tag=b"Z"))
    make_public_api(raw2, [("f1", "MSI_0.jpg", only), ("f2", "MSI_0.jpg", only)])
    result2 = ingest(raw2, tmp_path / "case2" / "processed", tmp_path / "case2" / "public_api.json")
    assert result2.completeness == "partial"  # expected file missing on disk


def test_missing_dimensions_counted_rows_preserved(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    write_image(raw, "folder-ddd", "MSI_3.jpg", b"\xff\xd8 truncated garbage")
    processed = tmp_path / "processed"
    result = ingest(raw, processed, make_public_api(raw, entries))
    rows = {r["raw_relative_path"]: r for r in read_index(processed)}
    bad = rows["folder-ddd/MSI_3.jpg"]
    assert bad["width"] == "" and bad["height"] == ""
    manifest = json.loads((processed / "manifest.json").read_text(encoding="utf-8"))
    missing = manifest["missing_values"]["multispectral_image/multispectral_index.csv"]
    assert missing["width"] == 1 and missing["height"] == 1
    assert any("dimensions" in e["error"] for e in result.validation_errors)


def test_unexpected_filename_reported_row_preserved(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw
    write_image(raw, "folder-eee", "notes.jpg", minimal_jpeg(tag=b"N"))
    processed = tmp_path / "processed"
    result = ingest(raw, processed, make_public_api(raw, entries))
    assert any("notes.jpg" in e["source_file"] for e in result.validation_errors)
    rows = {r["raw_relative_path"] for r in read_index(processed)}
    assert "folder-eee/notes.jpg" in rows


def test_raw_tree_immutable(synthetic_raw, tmp_path):
    raw, entries = synthetic_raw

    def snapshot():
        return {
            p.relative_to(raw).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(raw.rglob("*")) if p.is_file()
        }

    before = snapshot()
    ingest(raw, tmp_path / "processed", make_public_api(raw, entries))
    assert snapshot() == before


def test_tabular_csv_ingestion_when_present(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "labels.csv").write_text("Sample ID,Target\nS1,0%\nS2,\n", encoding="utf-8")
    processed = tmp_path / "processed"
    ingest(raw, processed, None)
    out = processed / "tabular" / "labels.csv"
    assert out.is_file()
    with out.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["source_doi"] == SOURCE_DOI
    assert rows[0]["Target"] == "0%"  # original label preserved verbatim, not coerced
    assert rows[1]["Target"] == ""    # missing stays empty
    manifest = json.loads((processed / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["missing_values"]["tabular/labels.csv"]["Target"] == 1


def test_main_cli_on_fixture(synthetic_raw, tmp_path, capsys):
    raw, entries = synthetic_raw
    processed = tmp_path / "processed"
    api = make_public_api(raw, entries)
    assert main(["--raw", str(raw), "--processed", str(processed), "--public-api", str(api)]) == 0
    out = capsys.readouterr().out
    assert "multispectral_index.csv: 3 rows" in out
    assert main(["--raw", str(raw), "--processed", str(processed), "--public-api", str(api)]) == 0
    assert "unchanged" in capsys.readouterr().out


def test_main_missing_raw_returns_error(tmp_path):
    assert main(["--raw", str(tmp_path / "nope"), "--processed", str(tmp_path / "p")]) == 2


# ---------------------------------------------------------------------------
# Real raw/ tree (skipped when absent, per task instructions)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_RAW.is_dir(), reason="real mendeley_multispectral raw/ not present")
def test_real_raw_processed_manifest_consistency():
    manifest_path = PROJECT_ROOT / "data_external" / "mendeley_multispectral" / "processed" / "manifest.json"
    assert manifest_path.is_file(), "run the CLI once to generate processed/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source_doi"] == SOURCE_DOI
    index_rel = "multispectral_image/multispectral_index.csv"
    rows = read_index(manifest_path.parent)
    assert manifest["row_counts"][index_rel] == len(rows)
    assert all(r["original_label"] == "" for r in rows)
    assert all(not r["filename"].endswith(".exe") for r in rows)
