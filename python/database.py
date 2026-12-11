"""SQLite persistence layer for SpectraSafe scan history and component telemetry."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from python.colour_calibration import (
    BLUE_BASELINE,
    DEFAULT_BASELINE_TOLERANCE_PCT,
    GREEN_BASELINE,
    RED_BASELINE,
)
from python.config import load_config
from python.utils import VALIDATION_STATUS_UNVALIDATED, configure_logging, utc_now_iso, validate_rgb_values


logger = configure_logging("spectrasafe.db")

EXPORT_COLUMNS = [
    "scan_id",
    "device_id",
    "red",
    "green",
    "blue",
    "device_timestamp_ms",
    "received_at",
    "prediction",
    "predicted_label",
    "confidence",
    "validation_status",
    "in_distribution",
    "nearest_distance",
    "max_abs_z",
    "mqtt_status",
    "notes",
]

CALIBRATION_EXPORT_COLUMNS = [
    "sample_id",
    "calibration_session_id",
    "sample_type",
    "colour_family",
    "shade_name",
    "raw_red",
    "raw_green",
    "raw_blue",
    "repeat_count",
    "median_red",
    "median_green",
    "median_blue",
    "ref_l",
    "ref_a",
    "ref_b",
    "created_at",
    "notes",
]


class SpectraSafeDatabase:
    """Thread-safe SQLite repository with parameterized queries and duplicate prevention."""

    def __init__(self, db_path: Path | str | None = None):
        cfg = load_config()
        self.db_path = Path(db_path) if db_path else cfg.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create tables and indexes if they do not already exist."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_id TEXT NOT NULL UNIQUE,
                    device_id TEXT NOT NULL,
                    red REAL NOT NULL,
                    green REAL NOT NULL,
                    blue REAL NOT NULL,
                    device_timestamp_ms INTEGER,
                    received_at TEXT NOT NULL,
                    prediction TEXT NOT NULL,
                    predicted_label TEXT,
                    confidence REAL,
                    validation_status TEXT NOT NULL DEFAULT 'NOT_LAB_VALIDATED',
                    in_distribution INTEGER NOT NULL DEFAULT 1,
                    nearest_distance REAL,
                    max_abs_z REAL,
                    mqtt_status TEXT NOT NULL DEFAULT 'RECEIVED',
                    notes TEXT
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_scans_received_at
                ON scans (received_at DESC, id DESC);
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_scans_device_id
                ON scans (device_id);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS system_status (
                    component TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    detail TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS calibration_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sample_id TEXT NOT NULL,
                    calibration_session_id TEXT NOT NULL,
                    sample_type TEXT NOT NULL,
                    colour_family TEXT NOT NULL,
                    shade_name TEXT NOT NULL,
                    raw_red REAL NOT NULL,
                    raw_green REAL NOT NULL,
                    raw_blue REAL NOT NULL,
                    raw_readings_json TEXT NOT NULL,
                    repeat_count INTEGER NOT NULL,
                    median_red REAL NOT NULL,
                    median_green REAL NOT NULL,
                    median_blue REAL NOT NULL,
                    ref_l REAL,
                    ref_a REAL,
                    ref_b REAL,
                    source_scan_ids_json TEXT,
                    notes TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(calibration_session_id, sample_id)
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_cal_session_created
                ON calibration_samples (calibration_session_id, id DESC);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS colour_recognition_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_id TEXT,
                    calibration_session_id TEXT NOT NULL,
                    raw_red REAL NOT NULL,
                    raw_green REAL NOT NULL,
                    raw_blue REAL NOT NULL,
                    norm_red REAL,
                    norm_green REAL,
                    norm_blue REAL,
                    approx_x REAL,
                    approx_y REAL,
                    approx_z REAL,
                    approx_l REAL,
                    approx_a REAL,
                    approx_b REAL,
                    approx_preview_hex TEXT,
                    colour_family TEXT NOT NULL,
                    closest_shade TEXT NOT NULL,
                    matched_sample_id TEXT,
                    delta_e_2000 REAL,
                    reliability TEXT NOT NULL,
                    calibration_status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_colour_hist_created
                ON colour_recognition_history (id DESC);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS baseline_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    red_baseline REAL NOT NULL,
                    green_baseline REAL NOT NULL,
                    blue_baseline REAL NOT NULL,
                    tolerance_percent REAL NOT NULL DEFAULT 5.0,
                    rolling_enabled INTEGER NOT NULL DEFAULT 0,
                    is_default INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO baseline_config (
                    id,
                    red_baseline,
                    green_baseline,
                    blue_baseline,
                    tolerance_percent,
                    rolling_enabled,
                    is_default,
                    updated_at
                ) VALUES (1, ?, ?, ?, ?, 0, 1, ?);
                """,
                (
                    RED_BASELINE,
                    GREEN_BASELINE,
                    BLUE_BASELINE,
                    DEFAULT_BASELINE_TOLERANCE_PCT,
                    utc_now_iso(),
                ),
            )
            # Safely migrate an untouched legacy default (1773 / 1419 / 1575) -> new permanent defaults,
            # or promote manually pre-entered 1773 / 1315 / 4090 to is_default=1 while preserving custom baselines.
            existing_base = conn.execute(
                "SELECT red_baseline, green_baseline, blue_baseline, is_default FROM baseline_config WHERE id = 1;"
            ).fetchone()
            if existing_base is not None:
                eb_r = float(existing_base["red_baseline"])
                eb_g = float(existing_base["green_baseline"])
                eb_b = float(existing_base["blue_baseline"])
                if eb_r == 1773.0 and eb_g == 1419.0 and eb_b == 1575.0 and int(existing_base["is_default"]) == 1:
                    conn.execute(
                        """
                        UPDATE baseline_config
                        SET red_baseline = ?, green_baseline = ?, blue_baseline = ?,
                            is_default = 1, updated_at = ?
                        WHERE id = 1;
                        """,
                        (RED_BASELINE, GREEN_BASELINE, BLUE_BASELINE, utc_now_iso()),
                    )
                elif eb_r == RED_BASELINE and eb_g == GREEN_BASELINE and eb_b == BLUE_BASELINE and int(existing_base["is_default"]) == 0:
                    conn.execute(
                        "UPDATE baseline_config SET is_default = 1 WHERE id = 1;"
                    )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS india_spice_references (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    state_ut TEXT NOT NULL,
                    state_type TEXT NOT NULL,
                    spice TEXT NOT NULL,
                    variety_or_basis TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    r INTEGER NOT NULL,
                    g INTEGER NOT NULL,
                    b INTEGER NOT NULL,
                    hex_color TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    UNIQUE(state_ut, spice)
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_spice_refs_lookup
                ON india_spice_references (state_ut, spice);
                """
            )

    def scan_exists(self, scan_id: str) -> bool:
        """Return True if a scan_id has already been recorded."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM scans WHERE scan_id = ? LIMIT 1;",
                (scan_id,),
            ).fetchone()
            return row is not None

    def get_scan_by_id(self, scan_id: str) -> dict[str, Any] | None:
        """Fetch an existing scan record by scan_id, or None if missing."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scans WHERE scan_id = ? LIMIT 1;",
                (scan_id,),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def insert_scan(self, record: dict[str, Any]) -> tuple[bool, int | None]:
        """
        Insert a new scan record using parameterized SQL.
        Returns (True, row_id) on insert, or (False, None) if scan_id already exists.
        """
        received_at = str(record.get("received_at") or utc_now_iso())
        in_dist_int = 1 if bool(record.get("in_distribution", True)) else 0

        try:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO scans (
                        scan_id,
                        device_id,
                        red,
                        green,
                        blue,
                        device_timestamp_ms,
                        received_at,
                        prediction,
                        predicted_label,
                        confidence,
                        validation_status,
                        in_distribution,
                        nearest_distance,
                        max_abs_z,
                        mqtt_status,
                        notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        str(record["scan_id"]),
                        str(record["device_id"]),
                        float(record["red"]),
                        float(record["green"]),
                        float(record["blue"]),
                        record.get("device_timestamp_ms"),
                        received_at,
                        str(record["prediction"]),
                        record.get("predicted_label"),
                        record.get("confidence"),
                        str(record.get("validation_status") or VALIDATION_STATUS_UNVALIDATED),
                        in_dist_int,
                        record.get("nearest_distance"),
                        record.get("max_abs_z"),
                        str(record.get("mqtt_status") or "RECEIVED"),
                        record.get("notes"),
                    ),
                )
                return True, int(cur.lastrowid)
        except sqlite3.IntegrityError:
            logger.warning("Duplicate scan_id blocked by database constraint: %s", record.get("scan_id"))
            return False, None

    def update_mqtt_status(
        self,
        scan_id: str,
        mqtt_status: str,
        notes: str | None = None,
    ) -> bool:
        """Update MQTT processing status for an existing scan."""
        with self._connect() as conn:
            if notes is not None:
                cur = conn.execute(
                    "UPDATE scans SET mqtt_status = ?, notes = ? WHERE scan_id = ?;",
                    (mqtt_status, notes, scan_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE scans SET mqtt_status = ? WHERE scan_id = ?;",
                    (mqtt_status, scan_id),
                )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["in_distribution"] = bool(item.get("in_distribution", 0))
        return item

    def get_latest_scan(self) -> dict[str, Any] | None:
        """Return the most recently stored scan record, or None if empty."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scans ORDER BY id DESC LIMIT 1;"
            ).fetchone()
            return self._row_to_dict(row) if row else None

    @staticmethod
    def _build_scan_filters(
        label: str | None = None,
        in_distribution: bool | None = None,
        search: str | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if label:
            clauses.append("predicted_label = ?")
            params.append(label)
        if in_distribution is not None:
            clauses.append("in_distribution = ?")
            params.append(1 if in_distribution else 0)
        if search and search.strip():
            escaped = (
                search.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            clauses.append(
                "(scan_id LIKE ? ESCAPE '\\' OR device_id LIKE ? ESCAPE '\\' OR prediction LIKE ? ESCAPE '\\')"
            )
            term = f"%{escaped}%"
            params.extend([term, term, term])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, params

    def get_scans(
        self,
        limit: int = 50,
        offset: int = 0,
        label: str | None = None,
        in_distribution: bool | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query scan history with safe parameterized filtering and pagination."""
        safe_limit = max(1, min(int(limit), 1000))
        safe_offset = max(0, int(offset))

        where_sql, params = self._build_scan_filters(
            label=label,
            in_distribution=in_distribution,
            search=search,
        )
        sql = f"SELECT * FROM scans {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?;"
        params.extend([safe_limit, safe_offset])

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_dict(row) for row in rows]

    def count_scans(
        self,
        label: str | None = None,
        in_distribution: bool | None = None,
        search: str | None = None,
    ) -> int:
        """Count scans matching optional filters."""
        where_sql, params = self._build_scan_filters(
            label=label,
            in_distribution=in_distribution,
            search=search,
        )
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM scans {where_sql};",
                params,
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def get_statistics(self) -> dict[str, Any]:
        """Compute aggregate RGB and prediction statistics from recorded scans."""
        with self._connect() as conn:
            summary = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_scans,
                    SUM(CASE WHEN in_distribution = 1 THEN 1 ELSE 0 END) AS in_distribution_count,
                    SUM(CASE WHEN in_distribution = 0 THEN 1 ELSE 0 END) AS out_of_range_count,
                    AVG(red) AS avg_red,
                    AVG(green) AS avg_green,
                    AVG(blue) AS avg_blue,
                    MIN(red) AS min_red,
                    MAX(red) AS max_red,
                    MIN(green) AS min_green,
                    MAX(green) AS max_green,
                    MIN(blue) AS min_blue,
                    MAX(blue) AS max_blue,
                    MAX(received_at) AS latest_scan_time
                FROM scans;
                """
            ).fetchone()

            label_rows = conn.execute(
                """
                SELECT COALESCE(predicted_label, 'Out-of-Range / Unclassified') AS label_key,
                       COUNT(*) AS cnt
                FROM scans
                GROUP BY label_key;
                """
            ).fetchall()

            recent_rows = conn.execute(
                """
                SELECT scan_id, red, green, blue, predicted_label, in_distribution, received_at
                FROM scans
                ORDER BY id DESC
                LIMIT 20;
                """
            ).fetchall()

        total = int(summary["total_scans"] or 0) if summary else 0
        label_breakdown = {str(r["label_key"]): int(r["cnt"]) for r in label_rows}

        return {
            "total_scans": total,
            "in_distribution_count": int(summary["in_distribution_count"] or 0) if summary else 0,
            "out_of_range_count": int(summary["out_of_range_count"] or 0) if summary else 0,
            "latest_scan_time": summary["latest_scan_time"] if summary else None,
            "averages": {
                "red": round(float(summary["avg_red"]), 2) if summary and summary["avg_red"] is not None else None,
                "green": round(float(summary["avg_green"]), 2) if summary and summary["avg_green"] is not None else None,
                "blue": round(float(summary["avg_blue"]), 2) if summary and summary["avg_blue"] is not None else None,
            },
            "ranges": {
                "red": [summary["min_red"], summary["max_red"]] if total else [None, None],
                "green": [summary["min_green"], summary["max_green"]] if total else [None, None],
                "blue": [summary["min_blue"], summary["max_blue"]] if total else [None, None],
            },
            "label_breakdown": label_breakdown,
            "recent_series": [self._row_to_dict(r) for r in reversed(recent_rows)],
        }

    def export_scans_csv(self, output_path: Path | None = None) -> str:
        """Export full scan history to CSV string (and optionally write to disk)."""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {', '.join(EXPORT_COLUMNS)} FROM scans ORDER BY id ASC;"
            ).fetchall()

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(EXPORT_COLUMNS)
        for row in rows:
            row_dict = dict(row)
            row_dict["in_distribution"] = bool(row_dict["in_distribution"])
            writer.writerow([row_dict.get(col) for col in EXPORT_COLUMNS])

        csv_text = buffer.getvalue()
        if output_path is not None:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(csv_text, encoding="utf-8")
        return csv_text

    def set_component_status(
        self,
        component: str,
        status: str,
        detail: str = "",
    ) -> None:
        """Upsert live status for a system component without storing credentials."""
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO system_status (component, status, detail, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(component) DO UPDATE SET
                    status = excluded.status,
                    detail = excluded.detail,
                    updated_at = excluded.updated_at;
                """,
                (component, status, detail, now),
            )

    def get_all_component_statuses(self) -> dict[str, dict[str, Any]]:
        """Retrieve all stored component status rows keyed by component name."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM system_status;").fetchall()
            return {
                str(row["component"]): {
                    "status": row["status"],
                    "detail": row["detail"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            }

    def check_health(self) -> dict[str, Any]:
        """Verify SQLite read/write readiness and report record count."""
        try:
            total = self.count_scans()
            return {
                "status": "HEALTHY",
                "db_path": str(self.db_path),
                "total_scans": total,
            }
        except Exception as exc:
            return {
                "status": "ERROR",
                "db_path": str(self.db_path),
                "error": str(exc),
            }

    # =====================================================================
    # COLOUR CALIBRATION & RECOGNITION STORAGE (SEPARATE FROM TURMERIC ML)
    # =====================================================================
    @staticmethod
    def _cal_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["raw_readings"] = json.loads(item.get("raw_readings_json") or "[]")
        except json.JSONDecodeError:
            item["raw_readings"] = []
        try:
            item["source_scan_ids"] = json.loads(item.get("source_scan_ids_json") or "[]")
        except json.JSONDecodeError:
            item["source_scan_ids"] = []
        return item

    def insert_calibration_sample(self, record: dict[str, Any]) -> tuple[bool, int | None]:
        """Store a calibration reference or swatch sample in calibration_samples."""
        created_at = str(record.get("created_at") or utc_now_iso())
        raw_readings_json = json.dumps(record.get("raw_readings") or [])
        source_scan_ids_json = json.dumps(record.get("source_scan_ids") or [])

        try:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO calibration_samples (
                        sample_id,
                        calibration_session_id,
                        sample_type,
                        colour_family,
                        shade_name,
                        raw_red,
                        raw_green,
                        raw_blue,
                        raw_readings_json,
                        repeat_count,
                        median_red,
                        median_green,
                        median_blue,
                        ref_l,
                        ref_a,
                        ref_b,
                        source_scan_ids_json,
                        notes,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        str(record["sample_id"]),
                        str(record["calibration_session_id"]),
                        str(record["sample_type"]),
                        str(record["colour_family"]),
                        str(record["shade_name"]),
                        float(record["raw_red"]),
                        float(record["raw_green"]),
                        float(record["raw_blue"]),
                        raw_readings_json,
                        int(record["repeat_count"]),
                        float(record["median_red"]),
                        float(record["median_green"]),
                        float(record["median_blue"]),
                        record.get("ref_l"),
                        record.get("ref_a"),
                        record.get("ref_b"),
                        source_scan_ids_json,
                        record.get("notes"),
                        created_at,
                    ),
                )
                return True, int(cur.lastrowid)
        except sqlite3.IntegrityError:
            logger.warning(
                "Duplicate calibration sample_id '%s' in session '%s'",
                record.get("sample_id"),
                record.get("calibration_session_id"),
            )
            return False, None

    def get_calibration_samples(
        self,
        session_id: str | None = None,
        sample_type: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Retrieve calibration samples filtered optionally by session_id and sample_type."""
        safe_limit = max(1, min(int(limit), 1000))
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("calibration_session_id = ?")
            params.append(session_id)
        if sample_type:
            clauses.append("sample_type = ?")
            params.append(sample_type)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM calibration_samples {where_sql} ORDER BY id DESC LIMIT ?;"
        params.append(safe_limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._cal_row_to_dict(r) for r in rows]

    def get_calibration_sessions(self) -> list[dict[str, Any]]:
        """List distinct calibration sessions and their sample counts."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    calibration_session_id AS session_id,
                    COUNT(*) AS total_samples,
                    SUM(CASE WHEN sample_type = 'dark_reference' THEN 1 ELSE 0 END) AS dark_count,
                    SUM(CASE WHEN sample_type = 'white_reference' THEN 1 ELSE 0 END) AS white_count,
                    SUM(CASE WHEN sample_type = 'swatch' THEN 1 ELSE 0 END) AS swatch_count,
                    SUM(CASE WHEN sample_type = 'swatch' AND ref_l IS NOT NULL AND ref_a IS NOT NULL AND ref_b IS NOT NULL THEN 1 ELSE 0 END) AS chart_ref_count,
                    MAX(created_at) AS updated_at
                FROM calibration_samples
                GROUP BY calibration_session_id
                ORDER BY MAX(id) DESC;
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_calibration_sample(self, session_id: str, sample_id: str) -> bool:
        """Delete a single calibration sample by (session_id, sample_id)."""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM calibration_samples WHERE calibration_session_id = ? AND sample_id = ?;",
                (session_id, sample_id),
            )
            return cur.rowcount > 0

    def export_calibration_csv(self, session_id: str | None = None) -> str:
        """Export calibration samples to CSV text cleanly."""
        params: list[Any] = []
        where_sql = ""
        if session_id:
            where_sql = "WHERE calibration_session_id = ?"
            params.append(session_id)

        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {', '.join(CALIBRATION_EXPORT_COLUMNS)} FROM calibration_samples {where_sql} ORDER BY id ASC;",
                params,
            ).fetchall()

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CALIBRATION_EXPORT_COLUMNS)
        for row in rows:
            row_dict = dict(row)
            writer.writerow([row_dict.get(col) for col in CALIBRATION_EXPORT_COLUMNS])
        return buffer.getvalue()

    def insert_colour_recognition(
        self,
        result: dict[str, Any],
        calibration_session_id: str,
    ) -> int:
        """Record a colour recognition evaluation in colour_recognition_history."""
        created_at = utc_now_iso()
        raw_rgb = result.get("raw_rgb") or {}
        norm_rgb = result.get("normalized_rgb") or {}
        xyz = result.get("approx_xyz") or {}
        lab = result.get("approx_lab") or {}

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO colour_recognition_history (
                    scan_id,
                    calibration_session_id,
                    raw_red,
                    raw_green,
                    raw_blue,
                    norm_red,
                    norm_green,
                    norm_blue,
                    approx_x,
                    approx_y,
                    approx_z,
                    approx_l,
                    approx_a,
                    approx_b,
                    approx_preview_hex,
                    colour_family,
                    closest_shade,
                    matched_sample_id,
                    delta_e_2000,
                    reliability,
                    calibration_status,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    result.get("scan_id"),
                    calibration_session_id,
                    float(raw_rgb["red"]),
                    float(raw_rgb["green"]),
                    float(raw_rgb["blue"]),
                    norm_rgb.get("red"),
                    norm_rgb.get("green"),
                    norm_rgb.get("blue"),
                    xyz.get("x"),
                    xyz.get("y"),
                    xyz.get("z"),
                    lab.get("L"),
                    lab.get("a"),
                    lab.get("b"),
                    result.get("approx_preview_hex"),
                    str(result["colour_family"]),
                    str(result["closest_shade"]),
                    result.get("matched_sample_id"),
                    result.get("delta_e_2000"),
                    str(result["reliability"]),
                    str(result["calibration_status"]),
                    created_at,
                ),
            )
            return int(cur.lastrowid)

    def get_colour_recognition_history(
        self,
        limit: int = 50,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve recent colour recognition measurements."""
        safe_limit = max(1, min(int(limit), 500))
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("calibration_session_id = ?")
            params.append(session_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM colour_recognition_history {where_sql} ORDER BY id DESC LIMIT ?;"
        params.append(safe_limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    # =====================================================================
    # AUTOMATIC SENSOR BASELINE CONFIGURATION (NO RAW DATA MUTATION)
    # =====================================================================
    def get_baseline_config(self) -> dict[str, Any]:
        """Return active sensor baseline configuration (seeded with 1773/1315/4090)."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM baseline_config WHERE id = 1;").fetchone()
            if row is None:
                return {
                    "red_baseline": RED_BASELINE,
                    "green_baseline": GREEN_BASELINE,
                    "blue_baseline": BLUE_BASELINE,
                    "tolerance_percent": DEFAULT_BASELINE_TOLERANCE_PCT,
                    "rolling_enabled": False,
                    "is_default": True,
                    "status": "COMPLETE",
                    "label": "SENSOR BASELINE CALIBRATION",
                    "updated_at": utc_now_iso(),
                }
            return {
                "red_baseline": float(row["red_baseline"]),
                "green_baseline": float(row["green_baseline"]),
                "blue_baseline": float(row["blue_baseline"]),
                "tolerance_percent": float(row["tolerance_percent"]),
                "rolling_enabled": bool(row["rolling_enabled"]),
                "is_default": bool(row["is_default"]),
                "status": "COMPLETE",
                "label": "SENSOR BASELINE CALIBRATION",
                "updated_at": row["updated_at"],
            }

    def set_baseline_config(
        self,
        red_baseline: float,
        green_baseline: float,
        blue_baseline: float,
        tolerance_percent: float = DEFAULT_BASELINE_TOLERANCE_PCT,
        rolling_enabled: bool = False,
        is_default: bool = False,
    ) -> dict[str, Any]:
        """Persist updated sensor baseline reference values."""
        r_b, g_b, b_b = validate_rgb_values(red_baseline, green_baseline, blue_baseline)
        tol = float(tolerance_percent)
        if tol <= 0 or tol > 100:
            raise ValueError("tolerance_percent must be between 0 and 100")

        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO baseline_config (
                    id, red_baseline, green_baseline, blue_baseline,
                    tolerance_percent, rolling_enabled, is_default, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    red_baseline = excluded.red_baseline,
                    green_baseline = excluded.green_baseline,
                    blue_baseline = excluded.blue_baseline,
                    tolerance_percent = excluded.tolerance_percent,
                    rolling_enabled = excluded.rolling_enabled,
                    is_default = excluded.is_default,
                    updated_at = excluded.updated_at;
                """,
                (
                    float(r_b),
                    float(g_b),
                    float(b_b),
                    tol,
                    1 if rolling_enabled else 0,
                    1 if is_default else 0,
                    now,
                ),
            )
        return self.get_baseline_config()

    def reset_baseline_config(self) -> dict[str, Any]:
        """Restore default sensor baseline values (1773 / 1315 / 4090, ±5%)."""
        return self.set_baseline_config(
            red_baseline=RED_BASELINE,
            green_baseline=GREEN_BASELINE,
            blue_baseline=BLUE_BASELINE,
            tolerance_percent=DEFAULT_BASELINE_TOLERANCE_PCT,
            rolling_enabled=False,
            is_default=True,
        )

    # =====================================================================
    # INDIA SPICE RGB REFERENCE DATASET STORAGE
    # =====================================================================
    def sync_spice_references(self, rows: list[dict[str, Any]]) -> int:
        """Persist validated india_states_spice_rgb records into SQLite cleanly."""
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute("DELETE FROM india_spice_references;")
            conn.executemany(
                """
                INSERT INTO india_spice_references (
                    state_ut, state_type, spice, variety_or_basis,
                    source_type, r, g, b, hex_color, imported_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        str(item["state_ut"]),
                        str(item["type"]),
                        str(item["spice"]),
                        str(item["variety_or_basis"]),
                        str(item["source_type"]),
                        int(item["r"]),
                        int(item["g"]),
                        int(item["b"]),
                        str(item["hex"]),
                        now,
                    )
                    for item in rows
                ],
            )
        return len(rows)

    def get_spice_references(self) -> list[dict[str, Any]]:
        """Return all stored spice reference rows ordered by State_UT, Spice."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM india_spice_references ORDER BY state_ut ASC, spice ASC;"
            ).fetchall()
            return [dict(r) for r in rows]
