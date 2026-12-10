"""Flask test-client tests for regional + external research APIs.

Covers ``/api/regional/*`` and ``/api/external/*`` (defined in
``python/app.py``, implemented in ``python/regional_intelligence.py``,
``python/optical_research.py`` and ``python/external_sources.py``).

Honesty rules enforced here:
* Counts are derived at runtime from the on-disk processed manifests /
  registry — never hardcoded expectations beyond loose shape checks.
* Agriculture behaviour **branches on the registry/processed state**: while
  a Dataful source is unavailable the APIs must return ``available=false``
  with the blocker and empty rows; only when real processed CSVs exist may
  real series be asserted. Fabricated rows are never asserted.
* The colourimeter source has 350 distinct samples across 5 modalities
  (350 rows each) — tests assert the per-modality manifest counts and do
  NOT cement any summed "distinct samples" total.
* No password/secret material may leak into any of these responses.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from python.app import create_app
from python.config import load_config
from python.external_sources import load_sources

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_EXTERNAL_ROOT = PROJECT_ROOT / "data_external"

AGRICULTURE_SLUGS = ("dataful_district", "dataful_state")
EXPECTED_SOURCE_SLUGS = {
    "mendeley_colourimeter",
    "mendeley_multispectral",
    "dataful_district",
    "dataful_state",
}
SECRET_MARKERS = ("password", "passwd", "secret", "api_key", "apikey")


def _create_client(tmp_path: Path, trained_model_path: Path):
    cfg = load_config()
    app = create_app(db_path=tmp_path / "regional_api.db", model_path=trained_model_path, config=cfg)
    app.config["TESTING"] = True
    return app.test_client()


def _manifest_per_modality_counts(slug: str) -> dict[str, int]:
    """Per-measurement-type row counts from processed/manifest.json ({} if none)."""
    manifest_path = DATA_EXTERNAL_ROOT / slug / "processed" / "manifest.json"
    if not manifest_path.is_file():
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    outputs = manifest.get("outputs")
    if isinstance(outputs, list):
        for entry in outputs:
            if isinstance(entry, dict) and isinstance(entry.get("row_count"), int):
                counts[str(entry.get("measurement_type"))] = int(entry["row_count"])
    elif isinstance(outputs, dict):
        for rel_path, meta in outputs.items():
            if isinstance(meta, dict) and isinstance(meta.get("row_count"), int):
                counts[Path(rel_path).parent.name] = int(meta["row_count"])
    return counts


def _agriculture_processed_rows(slug: str) -> tuple[list[Path], int]:
    """(processed agriculture CSV paths, summed data-row count) for a slug."""
    directory = DATA_EXTERNAL_ROOT / slug / "processed" / "agriculture_stats"
    if not directory.is_dir():
        return [], 0
    files = sorted(directory.glob("*.csv"))
    total = 0
    for path in files:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            total += max(0, sum(1 for _ in csv.reader(handle)) - 1)
    return files, total


def _agriculture_expected_available(slug: str) -> bool:
    """Mirror the read model's rule: processed files + registry not unavailable."""
    record = load_sources(DATA_EXTERNAL_ROOT).get(slug)
    files, _ = _agriculture_processed_rows(slug)
    return bool(files) and record is not None and record.status != "unavailable"


def _assert_no_secrets(payload) -> None:
    dumped = json.dumps(payload, default=str).lower()
    for marker in SECRET_MARKERS:
        assert marker not in dumped, f"secret marker {marker!r} leaked into response"


def _get_json(client, url: str):
    response = client.get(url)
    assert response.status_code == 200, f"{url} -> {response.status_code}: {response.get_data(as_text=True)[:300]}"
    payload = response.get_json()
    assert isinstance(payload, dict)
    _assert_no_secrets(payload)
    return payload


def test_regional_meta_shape_and_availability_consistency(tmp_path, trained_model_path):
    client = _create_client(tmp_path, trained_model_path)

    meta = _get_json(client, "/api/regional/meta")
    assert {"available", "sources", "total_records", "disclaimer"} <= set(meta)
    assert "production context only" in meta["disclaimer"]
    assert "no conversions" in meta["disclaimer"].lower()

    blocks = {block["slug"]: block for block in meta["sources"]}
    assert set(blocks) == set(AGRICULTURE_SLUGS)

    for slug, block in blocks.items():
        assert {
            "slug", "title", "url", "doi", "licence", "status", "downloaded",
            "available", "blocker", "units", "row_count", "processed_files",
        } <= set(block)
        expected_available = _agriculture_expected_available(slug)
        assert block["available"] is expected_available, slug
        files, counted_rows = _agriculture_processed_rows(slug)
        if expected_available:
            assert block["row_count"] == counted_rows > 0
            assert block["processed_files"] == [p.name for p in files]
            assert block["blocker"] is None
        else:
            # Honest empty state while the source has not been imported.
            assert block["row_count"] == 0
            assert block["blocker"], f"{slug} unavailable without a blocker"

    assert meta["available"] is any(b["available"] for b in blocks.values())
    assert meta["total_records"] == sum(b["row_count"] for b in blocks.values())

    # Each source keeps its own stated units; the two are never merged.
    assert blocks["dataful_district"]["units"]["production"] == "Tonnes"
    assert blocks["dataful_state"]["units"]["production"] == "thousand metric tonnes"


def test_external_sources_shape_and_manifest_counts(tmp_path, trained_model_path):
    client = _create_client(tmp_path, trained_model_path)

    payload = _get_json(client, "/api/external/sources")
    assert {"sources", "disclaimer"} <= set(payload)
    assert "NOT TCS3200" in payload["disclaimer"]

    entries = {entry["slug"]: entry for entry in payload["sources"]}
    assert set(entries) == EXPECTED_SOURCE_SLUGS

    for slug, entry in entries.items():
        assert {
            "slug", "title", "url", "doi", "licence", "licence_text", "status",
            "downloaded", "blocker", "measurement_types", "records_imported",
            "processed", "completeness",
        } <= set(entry)
        assert entry["title"] and entry["url"] and entry["licence"]
        assert isinstance(entry["measurement_types"], list) and entry["measurement_types"]
        assert isinstance(entry["records_imported"], int) and entry["records_imported"] >= 0
        # Stated per-modality counts must match the manifest on disk.
        assert entry["processed"] == _manifest_per_modality_counts(slug), slug

    colourimeter = entries["mendeley_colourimeter"]
    manifest_counts = _manifest_per_modality_counts("mendeley_colourimeter")
    assert manifest_counts, "colourimeter processed manifest missing at test time"
    # Loose on the aggregate by design: 350 distinct samples x 5 modalities.
    # The aggregate must be at least the largest modality count; a future
    # distinct-samples fix (350) and the legacy sum (1750) both satisfy this.
    assert colourimeter["records_imported"] >= max(manifest_counts.values())

    # Multispectral completeness is live/partial-aware, never assumed done.
    status = _get_json(client, "/api/external/optical/multispectral/status")
    manifest_path = DATA_EXTERNAL_ROOT / "mendeley_multispectral" / "processed" / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = (manifest.get("completeness_details") or {}).get("expected") or {}
        if expected.get("total") is not None:
            assert status["expected"]["total"] == expected["total"]
    if status["expected"]["total"] is not None:
        assert status["on_disk"]["total"] <= status["expected"]["total"]
    assert status["complete"] is (status["completeness"] == "complete")


def test_districts_depend_on_state_and_production_honesty(tmp_path, trained_model_path):
    client = _create_client(tmp_path, trained_model_path)

    # Pagination validation applies regardless of import state.
    assert client.get("/api/regional/production?limit=invalid").status_code == 400

    if not _agriculture_expected_available("dataful_district"):
        # Unavailable branch: empty-honest for every state filter, with blocker.
        for url in (
            "/api/regional/districts",
            "/api/regional/districts?state=Kerala",
            "/api/regional/districts?state=Maharashtra",
        ):
            districts = _get_json(client, url)
            assert districts["available"] is False
            assert districts["districts"] == [] and districts["rows"] == []
            assert districts["total"] == 0
            assert districts["blocker"]

        states = _get_json(client, "/api/regional/states")
        assert states["available"] is False
        assert states["states"] == [] and states["total"] == 0
        assert states["blocker"]

        production = _get_json(client, "/api/regional/production?limit=5")
        assert production["available"] is False
        assert production["rows"] == [] and production["total"] == 0
        assert production["blocker"]
        assert production["units"]["production"] == "Tonnes"
        return

    # Imported branch: real series, and districts genuinely depend on state.
    states = _get_json(client, "/api/regional/states")
    assert states["available"] is True
    assert states["total"] == len(states["states"])

    unfiltered = _get_json(client, "/api/regional/districts")
    assert unfiltered["available"] is True
    assert unfiltered["total"] == len(unfiltered["districts"])

    if states["states"]:
        first_state = states["states"][0]
        filtered = _get_json(client, f"/api/regional/districts?state={first_state}")
        assert filtered["available"] is True
        assert set(filtered["districts"]) <= set(unfiltered["districts"])
        assert all(row["state"] == first_state for row in filtered["rows"])

    production = _get_json(client, "/api/regional/production?limit=5&offset=0")
    assert production["available"] is True
    assert production["total"] >= len(production["rows"])
    for row in production["rows"]:
        assert {
            "source_slug", "fiscal_year", "state", "district", "season",
            "area", "production", "crop_yield", "unit",
        } <= set(row)


def test_optical_stats_no_secrets_and_unknown_source(tmp_path, trained_model_path):
    client = _create_client(tmp_path, trained_model_path)

    stats = _get_json(
        client,
        "/api/external/optical/stats?source=mendeley_colourimeter&measurement_type=colourimeter_lab",
    )
    assert "NOT TCS3200" in stats["disclaimer"]
    lab_counts = _manifest_per_modality_counts("mendeley_colourimeter")
    matching = [d for d in stats["datasets"] if d["measurement_type"] == "colourimeter_lab"]
    assert len(matching) == 1
    if lab_counts.get("colourimeter_lab"):
        assert matching[0]["available"] is True
        assert matching[0]["row_count"] == lab_counts["colourimeter_lab"]
    assert matching[0]["reference_only"] is True
    assert matching[0]["tcs3200_equivalent"] is False
    for entry in stats["compatibility_matrix"]:
        assert entry["reference_only"] is True
        assert entry["tcs3200_equivalent"] is False

    detail = _get_json(client, "/api/external/sources/mendeley_colourimeter")
    assert detail["slug"] == "mendeley_colourimeter"
    _assert_no_secrets(detail)

    missing = client.get("/api/external/sources/definitely-not-a-source")
    assert missing.status_code == 404
    assert "error" in missing.get_json()
