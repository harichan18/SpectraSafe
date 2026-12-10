"""Regional agriculture read models over processed public datasets.

Loads ONLY processed agriculture CSVs under
``data_external/<slug>/processed/agriculture_stats/``. Nothing here touches
the raw downloads, the SQLite scan database, or the ML engine, and no optical
inference of any kind is performed.

Honesty rule: while a Dataful source has not been downloaded (login /
subscription wall), every query returns ``available=false`` with the exact
blocker from the source registry and empty rows. Landing-page preview rows
are never ingested or returned as data. The two Dataful datasets keep their
own units and are never merged:

* ``dataful_district``: area in Hectares, production in Tonnes,
  crop_yield in kg per Hectare.
* ``dataful_state``: area in thousand hectares, production in thousand
  metric tonnes.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable

from python.external_sources import load_sources

__all__ = [
    "REGIONAL_DISCLAIMER",
    "SOURCE_UNITS",
    "get_regional_meta",
    "list_states",
    "list_districts",
    "query_production",
    "agriculture_summary",
]

REGIONAL_DISCLAIMER = (
    "Regional agriculture statistics are production context only. They are not "
    "TCS3200 frequency counts, are not comparable to optical readings, and no "
    "conversions are applied."
)

SOURCE_UNITS: dict[str, dict[str, str]] = {
    "dataful_district": {
        "area": "Hectares",
        "production": "Tonnes",
        "crop_yield": "kg per Hectare",
        "unit": "area in Hectares, production in Tonnes, crop_yield in kg per Hectare",
    },
    "dataful_state": {
        "area": "thousand hectares",
        "production": "thousand metric tonnes",
        "crop_yield": None,
        "unit": "area in thousand hectares, production in thousand metric tonnes",
    },
}

AGRICULTURE_SLUGS = ("dataful_district", "dataful_state")

# Flexible source-column mapping (real schemas are used as-is when present).
_COL_ALIASES: dict[str, tuple[str, ...]] = {
    "fiscal_year": ("fiscal_year", "year", "Fiscal Year"),
    "state": ("state", "State"),
    "district": ("district_as_per_source", "district_as_per_lgd", "district", "District"),
    "season": ("season", "Season"),
    "area": ("area", "Area"),
    "production": ("production", "Production"),
    "crop_yield": ("crop_yield", "yield", "Yield", "cropYield"),
    "unit": ("unit", "Unit"),
}


def _num(value: Any) -> Any:
    """Parse a float when possible; otherwise return the stripped string/None."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "":
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _pick(row: dict[str, str], key: str) -> str:
    for alias in _COL_ALIASES[key]:
        if alias in row:
            return str(row[alias]).strip()
    return ""


def _processed_files(root: Path, slug: str) -> list[Path]:
    directory = root / slug / "processed" / "agriculture_stats"
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.csv"))


def _load_rows(root: Path, slug: str) -> list[dict[str, Any]]:
    """Load and normalize rows for one source (empty when not imported)."""
    rows: list[dict[str, Any]] = []
    units = SOURCE_UNITS.get(slug, {})
    for path in _processed_files(root, slug):
        with open(path, newline="", encoding="utf-8-sig") as handle:
            for raw in csv.DictReader(handle):
                if raw is None:
                    continue
                unit_text = _pick(raw, "unit") or units.get("unit") or ""
                rows.append(
                    {
                        "source_slug": slug,
                        "fiscal_year": _pick(raw, "fiscal_year") or None,
                        "state": _pick(raw, "state") or None,
                        "district": _pick(raw, "district") or None,
                        "season": _pick(raw, "season") or None,
                        "area": _num(_pick(raw, "area")),
                        "production": _num(_pick(raw, "production")),
                        "crop_yield": _num(_pick(raw, "crop_yield")),
                        "unit": unit_text,
                    }
                )
    return rows


def _source_block(root: Path, slug: str, sources: dict[str, Any]) -> dict[str, Any]:
    record = sources.get(slug)
    files = _processed_files(root, slug)
    rows_count = 0
    # Row count only from real processed files; 0 while not imported.
    for path in files:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            rows_count += sum(1 for _ in csv.reader(handle)) - 1
    available = bool(files) and record is not None and record.status != "unavailable"
    return {
        "slug": slug,
        "title": record.title if record else None,
        "url": record.url if record else None,
        "doi": record.doi if record else None,
        "licence": record.licence if record else None,
        "status": record.status if record else "unavailable",
        "downloaded": record.downloaded if record else False,
        "available": available,
        "blocker": None if available else (record.blocker if record else "source not imported"),
        "units": dict(SOURCE_UNITS.get(slug, {})),
        "row_count": rows_count if available else 0,
        "processed_files": [p.name for p in files],
    }


def _resolve_slug(root: Path, sources: dict[str, Any], source: str | None) -> str | None:
    if source:
        return source if source in AGRICULTURE_SLUGS else None
    for slug in AGRICULTURE_SLUGS:
        if _processed_files(root, slug):
            return slug
    return "dataful_district"


def get_regional_meta(data_external_root: Path | str) -> dict[str, Any]:
    """Metadata for both regional sources, with honest availability."""
    root = Path(data_external_root)
    sources = load_sources(root)
    blocks = [_source_block(root, slug, sources) for slug in AGRICULTURE_SLUGS]
    return {
        "available": any(b["available"] for b in blocks),
        "sources": blocks,
        "total_records": sum(b["row_count"] for b in blocks),
        "disclaimer": REGIONAL_DISCLAIMER,
    }


def list_states(
    data_external_root: Path | str,
    source: str | None = None,
    fiscal_year: str | None = None,
) -> dict[str, Any]:
    root = Path(data_external_root)
    sources = load_sources(root)
    slug = _resolve_slug(root, sources, source)
    if slug is None:
        return {
            "available": False,
            "source": source,
            "states": [],
            "total": 0,
            "blocker": "unknown agriculture source",
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    block = _source_block(root, slug, sources)
    if not block["available"]:
        return {
            "available": False,
            "source": slug,
            "states": [],
            "total": 0,
            "blocker": block["blocker"],
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    rows = _load_rows(root, slug)
    if fiscal_year:
        rows = [r for r in rows if r["fiscal_year"] == fiscal_year]
    states = sorted({r["state"] for r in rows if r["state"]})
    return {
        "available": True,
        "source": slug,
        "states": states,
        "total": len(states),
        "fiscal_year": fiscal_year,
        "units": dict(SOURCE_UNITS.get(slug, {})),
        "disclaimer": REGIONAL_DISCLAIMER,
    }


def list_districts(
    data_external_root: Path | str,
    state: str | None = None,
    source: str | None = None,
    fiscal_year: str | None = None,
    season: str | None = None,
) -> dict[str, Any]:
    root = Path(data_external_root)
    sources = load_sources(root)
    slug = _resolve_slug(root, sources, source)
    if slug is None:
        return {
            "available": False,
            "source": source,
            "districts": [],
            "rows": [],
            "total": 0,
            "blocker": "unknown agriculture source",
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    block = _source_block(root, slug, sources)
    if not block["available"]:
        return {
            "available": False,
            "source": slug,
            "districts": [],
            "rows": [],
            "total": 0,
            "blocker": block["blocker"],
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    rows = _load_rows(root, slug)
    if state:
        rows = [r for r in rows if r["state"] == state]
    if fiscal_year:
        rows = [r for r in rows if r["fiscal_year"] == fiscal_year]
    if season:
        rows = [r for r in rows if r["season"] == season]
    districts = sorted({r["district"] for r in rows if r["district"]})
    return {
        "available": True,
        "source": slug,
        "state": state,
        "districts": districts,
        "rows": [{"state": r["state"], "district": r["district"]} for r in rows if r["district"]],
        "total": len(districts),
        "units": dict(SOURCE_UNITS.get(slug, {})),
        "disclaimer": REGIONAL_DISCLAIMER,
    }


def query_production(
    data_external_root: Path | str,
    source: str | None = None,
    state: str | None = None,
    district: str | None = None,
    fiscal_year: str | None = None,
    season: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Production/area/yield series with year/season/state/district filters."""
    root = Path(data_external_root)
    sources = load_sources(root)
    slug = _resolve_slug(root, sources, source)
    if slug is None:
        return {
            "available": False,
            "source": source,
            "total": 0,
            "limit": limit,
            "offset": offset,
            "rows": [],
            "blocker": "unknown agriculture source",
            "units": {},
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    block = _source_block(root, slug, sources)
    if not block["available"]:
        return {
            "available": False,
            "source": slug,
            "total": 0,
            "limit": limit,
            "offset": offset,
            "rows": [],
            "blocker": block["blocker"],
            "units": dict(SOURCE_UNITS.get(slug, {})),
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    rows = _load_rows(root, slug)
    if state:
        rows = [r for r in rows if r["state"] == state]
    if district:
        rows = [r for r in rows if r["district"] == district]
    if fiscal_year:
        rows = [r for r in rows if r["fiscal_year"] == fiscal_year]
    if season:
        rows = [r for r in rows if r["season"] == season]
    total = len(rows)
    page = rows[offset : offset + limit]
    return {
        "available": True,
        "source": slug,
        "total": total,
        "limit": limit,
        "offset": offset,
        "rows": page,
        "blocker": None,
        "units": dict(SOURCE_UNITS.get(slug, {})),
        "disclaimer": REGIONAL_DISCLAIMER,
    }


def agriculture_summary(
    data_external_root: Path | str,
    source: str = "dataful_district",
    group_by: str = "state",
) -> dict[str, Any]:
    """Grouped production totals (honest empty state while unavailable)."""
    root = Path(data_external_root)
    sources = load_sources(root)
    slug = source if source in AGRICULTURE_SLUGS else None
    if slug is None:
        return {
            "available": False,
            "source": source,
            "group_by": group_by,
            "rows": [],
            "total": 0,
            "blocker": "unknown agriculture source",
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    block = _source_block(root, slug, sources)
    if not block["available"]:
        return {
            "available": False,
            "source": slug,
            "group_by": group_by,
            "rows": [],
            "total": 0,
            "blocker": block["blocker"],
            "units": dict(SOURCE_UNITS.get(slug, {})),
            "disclaimer": REGIONAL_DISCLAIMER,
        }
    key = "state" if group_by == "state" else "fiscal_year"
    groups: dict[str, dict[str, Any]] = {}
    for row in _load_rows(root, slug):
        name = row.get(key)
        if not name:
            continue
        entry = groups.setdefault(name, {"key": name, "production": 0.0, "area": 0.0, "n": 0})
        if isinstance(row["production"], (int, float)):
            entry["production"] += float(row["production"])
        if isinstance(row["area"], (int, float)):
            entry["area"] += float(row["area"])
        entry["n"] += 1
    out_rows = [groups[k] for k in sorted(groups)]
    return {
        "available": True,
        "source": slug,
        "group_by": group_by,
        "rows": out_rows,
        "total": len(out_rows),
        "units": dict(SOURCE_UNITS.get(slug, {})),
        "disclaimer": REGIONAL_DISCLAIMER,
    }
