"""Compatibility shim: regional agriculture read models.

The canonical implementation lives in :mod:`python.regional_intelligence`.
This module re-exports it under the agriculture-stats naming used by the
external-data design, without duplicating logic. While a Dataful source has
not been imported, queries honestly return ``available=false``.
"""

from __future__ import annotations

from python.regional_intelligence import (
    REGIONAL_DISCLAIMER,
    SOURCE_UNITS,
    agriculture_summary,
    get_regional_meta,
    list_districts,
    list_states,
    query_production,
)

__all__ = [
    "REGIONAL_DISCLAIMER",
    "SOURCE_UNITS",
    "agriculture_summary",
    "get_regional_meta",
    "list_districts",
    "list_states",
    "query_production",
    "query_state_stats",
    "query_district_stats",
    "summarize",
]


def query_state_stats(data_external_root, **kwargs):
    """State-level agriculture query (delegates to regional_intelligence)."""
    return list_states(data_external_root, **kwargs)


def query_district_stats(data_external_root, **kwargs):
    """District-level agriculture query (delegates to regional_intelligence)."""
    return list_districts(data_external_root, **kwargs)


def summarize(data_external_root, **kwargs):
    """Grouped agriculture summary (delegates to regional_intelligence)."""
    return agriculture_summary(data_external_root, **kwargs)
