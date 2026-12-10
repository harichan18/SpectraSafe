"""External public-dataset source registry read model.

Reads ``data_external/<slug>/source_registry.json`` files (authored from
discovery) and falls back to built-in discovery records when a registry file
is absent. This module performs pure filesystem reads only: no database, no
network, and it never imports or feeds the ML engine. Row counts are NOT
stored here; callers derive them from the per-source processed manifests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["SourceRecord", "load_sources", "get_source", "DISCOVERY_SOURCES"]

# Discovery records (verbatim provenance from the source-discovery phase).
# Statuses: available | incomplete | unavailable.
DISCOVERY_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "slug": "mendeley_colourimeter",
        "title": "Multimodal Dataset for Turmeric Adulteration Detection Using Imaging, ATR-FTIR Spectroscopy, and Color Measurements",
        "url": "https://data.mendeley.com/datasets/cb5kbt7bgv/1",
        "doi": "10.17632/cb5kbt7bgv.2",
        "licence": "CC BY 4.0",
        "licence_text": "CC BY 4.0 - Creative Commons Attribution 4.0 International (http://creativecommons.org/licenses/by/4.0): You can share, copy and modify this dataset so long as you give appropriate credit, provide a link to the CC BY license, and indicate if changes were made, but you may not do so in a way that suggests the rights holder has endorsed you or your use of the dataset.",
        "status": "available",
        "downloaded": True,
        "blocker": None,
        "measurement_types": [
            "colourimeter_lab",
            "spectral_reflectance_360_780",
            "ftir_atr",
            "image_features_efficientnetb0",
            "image_rgb",
        ],
    },
    {
        "slug": "mendeley_multispectral",
        "title": "Multispectral Images of Adulterated Turmeric Powder [Calibration Data]",
        "url": "https://data.mendeley.com/datasets/b7cwddkcjm/3",
        "doi": "10.17632/b7cwddkcjm.3",
        "licence": "CC0 1.0",
        "licence_text": "CC0 1.0 - Public Domain Dedication (http://creativecommons.org/publicdomain/zero/1.0/): You can copy, modify, distribute and perform the work, even for commercial purposes, all without asking permission.",
        "status": "incomplete",
        "downloaded": True,
        "blocker": "Partial download: on-disk files do not yet match the public API expectation (see multispectral status endpoint for live counts).",
        "measurement_types": ["multispectral_image"],
    },
    {
        "slug": "dataful_district",
        "title": "Year, State, District and Season wise Area, Production and Yield Statistics for Turmeric",
        "url": "https://dataful.in/datasets/21156/",
        "doi": None,
        "licence": "Custom license",
        "licence_text": "Custom license (https://dataful.in/terms-and-conditions); dataset licence field is empty - licence unclear - local research only.",
        "status": "unavailable",
        "downloaded": False,
        "blocker": "Login/subscription required: download requires sign-in and an active plan; no data file retrieved. Landing-page preview rows were not ingested.",
        "measurement_types": ["agriculture_stats"],
    },
    {
        "slug": "dataful_state",
        "title": "Year and State wise Area and Production of Turmeric",
        "url": "https://dataful.in/datasets/21319/",
        "doi": None,
        "licence": "Custom license",
        "licence_text": "Custom license (https://dataful.in/terms-and-conditions); dataset licence field is empty - licence unclear - local research only.",
        "status": "unavailable",
        "downloaded": False,
        "blocker": 'Login/subscription required: download endpoint returns HTTP 401 "Access credentials are invalid"; no data file retrieved.',
        "measurement_types": ["agriculture_stats"],
    },
)


@dataclass(frozen=True)
class SourceRecord:
    """One external dataset source from the registry."""

    slug: str
    title: str
    url: str
    doi: str | None
    licence: str
    status: str  # available | incomplete | unavailable
    downloaded: bool
    measurement_types: tuple[str, ...] = field(default_factory=tuple)
    licence_text: str | None = None
    blocker: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": self.title,
            "url": self.url,
            "doi": self.doi,
            "licence": self.licence,
            "licence_text": self.licence_text,
            "status": self.status,
            "downloaded": self.downloaded,
            "blocker": self.blocker,
            "measurement_types": list(self.measurement_types),
        }


def _record_from_dict(data: dict[str, Any]) -> SourceRecord:
    return SourceRecord(
        slug=str(data.get("slug") or ""),
        title=str(data.get("title") or ""),
        url=str(data.get("url") or ""),
        doi=(str(data["doi"]) if data.get("doi") else None),
        licence=str(data.get("licence") or ""),
        licence_text=(str(data["licence_text"]) if data.get("licence_text") else None),
        status=str(data.get("status") or "unavailable"),
        downloaded=bool(data.get("downloaded", False)),
        blocker=(str(data["blocker"]) if data.get("blocker") else None),
        measurement_types=tuple(str(t) for t in (data.get("measurement_types") or ())),
    )


def load_sources(data_external_root: Path | str) -> dict[str, SourceRecord]:
    """Load all source records, preferring on-disk registry JSON files."""
    root = Path(data_external_root)
    records: dict[str, SourceRecord] = {s["slug"]: _record_from_dict(s) for s in DISCOVERY_SOURCES}
    if root.is_dir():
        for registry_path in sorted(root.glob("*/source_registry.json")):
            try:
                data = json.loads(registry_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("slug"):
                records[str(data["slug"])] = _record_from_dict(data)
    return records


def get_source(data_external_root: Path | str, slug: str) -> SourceRecord | None:
    """Return one source by slug, or None (also safe for traversal-like slugs)."""
    return load_sources(data_external_root).get(slug)
