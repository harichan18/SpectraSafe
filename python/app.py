"""
SpectraSafe - Modular Flask Backend API & Live Dashboard Server
===============================================================
Reads live state exclusively from SQLite and the serialized ML artifact.
Never fabricates sensor readings or connection states, and never exposes
MQTT or Wi-Fi credentials.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flask import Flask, Response, jsonify, render_template, request

from python.colour_calibration import (
    BLUE_BASELINE,
    CALIBRATION_DISCLAIMER,
    DEFAULT_MAX_MATCH_DELTA_E,
    GREEN_BASELINE,
    RED_BASELINE,
    build_session_calibration,
    compute_repeated_summary,
    maybe_update_rolling_baseline,
    normalize_with_baseline,
    recognize_colour,
    recognize_colour_with_baseline,
)
from python import india_spice, optical_research, regional_intelligence
from python.config import SpectraSafeConfig, load_config
from python.database import SpectraSafeDatabase
from python.external_sources import load_sources
from python.ml_engine import ModelNotAvailableError, SpectraSafeMLEngine
from python.utils import (
    EXPERIMENTAL_DISCLAIMER,
    configure_logging,
    utc_now_iso,
    validate_identifier,
    validate_rgb_values,
)


logger = configure_logging("spectrasafe.api")


def _parse_iso_age_seconds(iso_ts: str | None) -> float | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds())
    except ValueError:
        return None


def create_app(
    db_path: Path | str | None = None,
    model_path: Path | str | None = None,
    config: SpectraSafeConfig | None = None,
) -> Flask:
    """Application factory creating the Flask dashboard and REST API."""
    cfg = config or load_config()
    template_dir = cfg.project_root / "dashboard" / "templates"
    static_dir = cfg.project_root / "dashboard" / "static"

    app = Flask(
        __name__,
        template_folder=str(template_dir),
        static_folder=str(static_dir),
    )

    db = SpectraSafeDatabase(db_path or cfg.db_path)
    ml_engine = SpectraSafeMLEngine(model_path or cfg.model_path)
    try:
        ml_engine.load()
    except ModelNotAvailableError as exc:
        logger.warning("Dashboard starting before ML model is trained/loaded: %s", exc)

    app.config["SPECTRASAFE_DB"] = db
    app.config["SPECTRASAFE_ML"] = ml_engine
    app.config["SPECTRASAFE_CFG"] = cfg
    app.config["SPECTRASAFE_DATASET_ROOT"] = cfg.dataset_dir
    app.config["SPECTRASAFE_EXTERNAL_ROOT"] = cfg.project_root / "data_external"
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

    @app.after_request
    def _disable_api_caching(response: Response) -> Response:
        if (
            request.path in {"/", "/calibration", "/india"}
            or request.path.startswith("/api/")
            or request.path.startswith("/static/")
        ):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    @app.get("/")
    @app.get("/calibration")
    @app.get("/india")
    def index() -> str:
        return render_template("index.html")

    @app.get("/favicon.ico")
    def favicon() -> tuple[str, int]:
        return "", 204

    @app.get("/api/health")
    def api_health() -> tuple[Response, int]:
        db_health = db.check_health()
        status_code = 200 if db_health.get("status") == "HEALTHY" else 500
        return jsonify({"ok": status_code == 200, "database": db_health, "timestamp": utc_now_iso()}), status_code

    @app.get("/api/status")
    def api_status() -> Response:
        # Refresh ML load lazily in case model was trained after server startup
        if not ml_engine.loaded:
            try:
                ml_engine.load()
            except ModelNotAvailableError:
                pass

        db_health = db.check_health()
        stored = db.get_all_component_statuses()

        esp32_entry = stored.get("esp32", {"status": "UNKNOWN", "detail": "No device status received yet", "updated_at": None})
        mqtt_entry = stored.get("mqtt_broker", {"status": "DISCONNECTED", "detail": "Receiver not connected", "updated_at": None})
        receiver_entry = stored.get("python_receiver", {"status": "STOPPED", "detail": "Receiver not started", "updated_at": None})

        # Detect stale receiver heartbeat honestly if process died unexpectedly
        rx_age = _parse_iso_age_seconds(receiver_entry.get("updated_at"))
        if (
            receiver_entry.get("status") in {"RUNNING", "RUNNING_RECONNECTING"}
            and rx_age is not None
            and rx_age > cfg.receiver_stale_seconds
        ):
            receiver_entry = {
                "status": "STALE",
                "detail": f"No heartbeat for {int(rx_age)}s",
                "updated_at": receiver_entry.get("updated_at"),
            }
            if mqtt_entry.get("status") == "CONNECTED":
                mqtt_entry = {
                    "status": "UNKNOWN",
                    "detail": "Receiver heartbeat stale",
                    "updated_at": mqtt_entry.get("updated_at"),
                }

        # Never report live ESP32 ONLINE when receiver/broker cannot verify it
        rx_status = str(receiver_entry.get("status", "STOPPED")).upper()
        mqtt_status = str(mqtt_entry.get("status", "DISCONNECTED")).upper()
        if rx_status != "SIMULATION" and (
            rx_status in {"STOPPED", "STALE", "UNKNOWN"}
            or mqtt_status not in {"CONNECTED"}
        ):
            if esp32_entry.get("status") == "ONLINE":
                esp32_entry = {
                    "status": "UNKNOWN",
                    "detail": "Live state unverified (receiver or EMQX broker inactive)",
                    "updated_at": esp32_entry.get("updated_at"),
                }

        latest_scan = db.get_latest_scan()
        return jsonify(
            {
                "project": "SpectraSafe",
                "disclaimer": EXPERIMENTAL_DISCLAIMER,
                "timestamp": utc_now_iso(),
                "total_scans": db_health.get("total_scans", 0),
                "latest_row_id": latest_scan["id"] if latest_scan else 0,
                "latest_scan_time": latest_scan["received_at"] if latest_scan else None,
                "components": {
                    "esp32": esp32_entry,
                    "mqtt_broker": {
                        **mqtt_entry,
                        "host": cfg.emqx_host,
                        "port": cfg.emqx_port,
                        "tls_verified": True,
                    },
                    "python_receiver": receiver_entry,
                    "database": db_health,
                    "ml_model": ml_engine.get_model_summary(),
                },
            }
        )

    @app.get("/api/latest-scan")
    def api_latest_scan() -> Response:
        latest = db.get_latest_scan()
        recent_two = db.get_scans(limit=2)
        previous = recent_two[1] if len(recent_two) > 1 else None
        return jsonify(
            {
                "has_scan": latest is not None,
                "latest_row_id": latest["id"] if latest else 0,
                "scan": latest,
                "previous_scan": previous,
                "timestamp": utc_now_iso(),
                "disclaimer": EXPERIMENTAL_DISCLAIMER,
            }
        )

    @app.get("/api/scans")
    def api_scans() -> tuple[Response, int] | Response:
        raw_limit = request.args.get("limit", "50")
        raw_offset = request.args.get("offset", "0")
        raw_in_dist = request.args.get("in_distribution")
        label = request.args.get("label") or None
        search = request.args.get("search") or None

        try:
            limit = int(raw_limit)
            offset = int(raw_offset)
        except ValueError:
            return jsonify({"error": "Parameters 'limit' and 'offset' must be integers"}), 400

        if limit < 1 or limit > 500:
            return jsonify({"error": "Parameter 'limit' must be between 1 and 500"}), 400
        if offset < 0:
            return jsonify({"error": "Parameter 'offset' cannot be negative"}), 400

        in_dist_filter: bool | None = None
        if raw_in_dist is not None and raw_in_dist != "":
            lowered = raw_in_dist.strip().lower()
            if lowered in {"true", "1", "yes"}:
                in_dist_filter = True
            elif lowered in {"false", "0", "no"}:
                in_dist_filter = False
            else:
                return jsonify({"error": "Parameter 'in_distribution' must be true or false"}), 400

        scans = db.get_scans(
            limit=limit,
            offset=offset,
            label=label,
            in_distribution=in_dist_filter,
            search=search,
        )
        total = db.count_scans(
            label=label,
            in_distribution=in_dist_filter,
            search=search,
        )
        return jsonify(
            {
                "scans": scans,
                "total": total,
                "limit": limit,
                "offset": offset,
                "disclaimer": EXPERIMENTAL_DISCLAIMER,
            }
        )

    @app.get("/api/scans/export")
    def api_scans_export() -> Response:
        csv_text = db.export_scans_csv()
        return Response(
            csv_text,
            mimetype="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="spectrasafe_scan_history.csv"'
            },
        )

    @app.get("/api/statistics")
    def api_statistics() -> Response:
        stats = db.get_statistics()
        model_info = ml_engine.get_model_summary()
        class_stats = ml_engine.metadata.get("distribution_stats", {}).get("class_stats", {}) if ml_engine.loaded else {}
        return jsonify(
            {
                **stats,
                "model_summary": model_info,
                "training_reference_stats": class_stats,
                "disclaimer": EXPERIMENTAL_DISCLAIMER,
            }
        )

    # =====================================================================
    # COLOUR CALIBRATION & RECOGNITION APIs (SEPARATE FROM TURMERIC ML)
    # =====================================================================
    def _resolve_session_id(explicit_sid: str | None) -> str | None:
        if explicit_sid and explicit_sid.strip():
            return explicit_sid.strip()
        sessions = db.get_calibration_sessions()
        return str(sessions[0]["session_id"]) if sessions else None

    def _build_sanitized_session_summary(session_id: str | None) -> dict[str, Any]:
        if not session_id:
            return build_session_calibration([])
        samples = db.get_calibration_samples(session_id=session_id, limit=500)
        cal = build_session_calibration(samples)
        # Keep JSON concise by summarizing swatches cleanly
        cal["swatches"] = [
            {
                "sample_id": sw["sample_id"],
                "colour_family": sw["colour_family"],
                "shade_name": sw["shade_name"],
                "median_red": sw["median_red"],
                "median_green": sw["median_green"],
                "median_blue": sw["median_blue"],
                "repeat_count": sw["repeat_count"],
                "normalization": sw["normalization"],
                "has_chart_lab": sw["has_chart_lab"],
                "lab": (
                    {"L": round(sw["lab"][0], 3), "a": round(sw["lab"][1], 3), "b": round(sw["lab"][2], 3)}
                    if sw["lab"] is not None
                    else None
                ),
                "lab_source": sw["lab_source"],
                "created_at": sw["created_at"],
            }
            for sw in cal["swatches"]
        ]
        return cal

    @app.get("/api/calibration/baseline")
    def api_get_baseline() -> Response:
        baseline = db.get_baseline_config()
        latest = db.get_latest_scan()
        recent = db.get_scans(limit=3)
        repeated = [(float(r["red"]), float(r["green"]), float(r["blue"])) for r in reversed(recent)] if len(recent) >= 2 else None

        live_eval = None
        if latest is not None:
            live_eval = normalize_with_baseline(
                (latest["red"], latest["green"], latest["blue"]),
                baseline=baseline,
                repeated_readings=repeated,
            )
            live_eval["scan_id"] = latest["scan_id"]
            live_eval["received_at"] = latest["received_at"]

        return jsonify(
            {
                "baseline": baseline,
                "live_evaluation": live_eval,
                "disclaimer": CALIBRATION_DISCLAIMER,
            }
        )

    @app.post("/api/calibration/baseline")
    def api_set_baseline() -> tuple[Response, int]:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "Request body must be valid JSON"}), 400

        current = db.get_baseline_config()
        try:
            r_b = float(body.get("red_baseline", current["red_baseline"]))
            g_b = float(body.get("green_baseline", current["green_baseline"]))
            b_b = float(body.get("blue_baseline", current["blue_baseline"]))
            tol = float(body.get("tolerance_percent", current["tolerance_percent"]))
            rolling = bool(body.get("rolling_enabled", current["rolling_enabled"]))
            updated = db.set_baseline_config(
                red_baseline=r_b,
                green_baseline=g_b,
                blue_baseline=b_b,
                tolerance_percent=tol,
                rolling_enabled=rolling,
                is_default=(r_b == RED_BASELINE and g_b == GREEN_BASELINE and b_b == BLUE_BASELINE),
            )
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400

        return jsonify({"baseline": updated, "disclaimer": CALIBRATION_DISCLAIMER}), 200

    @app.post("/api/calibration/baseline/reset")
    def api_reset_baseline() -> Response:
        restored = db.reset_baseline_config()
        return jsonify({"baseline": restored, "disclaimer": CALIBRATION_DISCLAIMER})

    @app.get("/api/calibration/sessions")
    def api_calibration_sessions() -> Response:
        sessions = db.get_calibration_sessions()
        requested_sid = _resolve_session_id(request.args.get("session_id"))
        active_cal = _build_sanitized_session_summary(requested_sid)
        return jsonify(
            {
                "baseline": db.get_baseline_config(),
                "sessions": sessions,
                "active_session_id": requested_sid,
                "calibration": active_cal,
                "disclaimer": CALIBRATION_DISCLAIMER,
            }
        )

    @app.get("/api/calibration/samples")
    def api_calibration_samples() -> Response:
        requested_sid = request.args.get("session_id") or None
        sample_type = request.args.get("sample_type") or None
        samples = db.get_calibration_samples(session_id=requested_sid, sample_type=sample_type, limit=500)
        active_sid = _resolve_session_id(requested_sid)
        cal = _build_sanitized_session_summary(active_sid)
        return jsonify(
            {
                "samples": samples,
                "active_session_id": active_sid,
                "calibration": cal,
                "disclaimer": CALIBRATION_DISCLAIMER,
            }
        )

    @app.post("/api/calibration/samples")
    def api_create_calibration_sample() -> tuple[Response, int]:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "Request body must be valid JSON"}), 400

        try:
            session_id = validate_identifier(body.get("calibration_session_id"), field_name="calibration_session_id")
            sample_id = validate_identifier(body.get("sample_id"), field_name="sample_id")
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        sample_type = str(body.get("sample_type") or "").strip().lower()
        if sample_type not in {"dark_reference", "white_reference", "swatch"}:
            return jsonify({"error": "sample_type must be 'dark_reference', 'white_reference', or 'swatch'"}), 400

        colour_family = str(body.get("colour_family") or "").strip()
        shade_name = str(body.get("shade_name") or "").strip()
        if sample_type == "dark_reference":
            colour_family = colour_family or "Dark"
            shade_name = shade_name or "Dark Reference"
        elif sample_type == "white_reference":
            colour_family = colour_family or "White"
            shade_name = shade_name or "Matte White Reference"
        else:
            if not colour_family or not shade_name:
                return jsonify({"error": "colour_family and shade_name are required for swatch samples"}), 400

        raw_readings = body.get("readings")
        if not isinstance(raw_readings, list) or not raw_readings:
            return jsonify({"error": "readings must be a non-empty list of [red, green, blue] triplets"}), 400

        parsed_triplets: list[tuple[float, float, float]] = []
        try:
            for item in raw_readings:
                if isinstance(item, dict):
                    r, g, b = item.get("red"), item.get("green"), item.get("blue")
                elif isinstance(item, (list, tuple)) and len(item) == 3:
                    r, g, b = item[0], item[1], item[2]
                else:
                    raise ValueError("Each reading must be [red, green, blue] or {red, green, blue}")
                parsed_triplets.append(validate_rgb_values(r, g, b))
            summary = compute_repeated_summary(parsed_triplets)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        ref_l = body.get("ref_l")
        ref_a = body.get("ref_a")
        ref_b = body.get("ref_b")
        if any(v is not None and v != "" for v in (ref_l, ref_a, ref_b)):
            if any(v is None or v == "" for v in (ref_l, ref_a, ref_b)):
                return jsonify({"error": "Provide all three ref_l, ref_a, ref_b values or leave all blank"}), 400
            try:
                ref_l = float(ref_l)
                ref_a = float(ref_a)
                ref_b = float(ref_b)
                if not (0.0 <= ref_l <= 100.0):
                    return jsonify({"error": "ref_l (L*) must be between 0 and 100"}), 400
            except (TypeError, ValueError):
                return jsonify({"error": "ref_l, ref_a, ref_b must be numeric"}), 400
        else:
            ref_l = ref_a = ref_b = None

        source_scan_ids = body.get("source_scan_ids")
        if source_scan_ids is not None and not isinstance(source_scan_ids, list):
            return jsonify({"error": "source_scan_ids must be a list if provided"}), 400

        record = {
            "sample_id": sample_id,
            "calibration_session_id": session_id,
            "sample_type": sample_type,
            "colour_family": colour_family[:64],
            "shade_name": shade_name[:80],
            "raw_red": summary["raw_red"],
            "raw_green": summary["raw_green"],
            "raw_blue": summary["raw_blue"],
            "raw_readings": summary["raw_readings"],
            "repeat_count": summary["repeat_count"],
            "median_red": summary["median_red"],
            "median_green": summary["median_green"],
            "median_blue": summary["median_blue"],
            "ref_l": ref_l,
            "ref_a": ref_a,
            "ref_b": ref_b,
            "source_scan_ids": source_scan_ids or [],
            "notes": str(body.get("notes") or "")[:200] or None,
        }

        inserted, row_id = db.insert_calibration_sample(record)
        if not inserted:
            return jsonify({"error": f"Sample ID '{sample_id}' already exists in session '{session_id}'"}), 409

        cal_summary = _build_sanitized_session_summary(session_id)
        return jsonify(
            {
                "id": row_id,
                "sample": {**record, "iqr": summary["iqr"], "cv_percent": summary["cv_percent"]},
                "calibration": cal_summary,
                "disclaimer": CALIBRATION_DISCLAIMER,
            }
        ), 201

    @app.delete("/api/calibration/samples/<session_id>/<sample_id>")
    def api_delete_calibration_sample(session_id: str, sample_id: str) -> tuple[Response, int]:
        deleted = db.delete_calibration_sample(session_id=session_id, sample_id=sample_id)
        if not deleted:
            return jsonify({"error": "Calibration sample not found"}), 404
        return jsonify(
            {
                "deleted": True,
                "calibration": _build_sanitized_session_summary(session_id),
            }
        ), 200

    @app.get("/api/calibration/export")
    def api_calibration_export() -> Response:
        session_id = request.args.get("session_id") or None
        csv_text = db.export_calibration_csv(session_id=session_id)
        return Response(
            csv_text,
            mimetype="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="spectrasafe_calibration_samples.csv"'
            },
        )

    @app.get("/api/colour/recognize-latest")
    def api_colour_recognize_latest() -> tuple[Response, int] | Response:
        requested_sid = _resolve_session_id(request.args.get("session_id"))
        raw_max_de = request.args.get("max_delta_e", str(DEFAULT_MAX_MATCH_DELTA_E))
        use_median = request.args.get("use_median", "false").strip().lower() in {"1", "true", "yes"}
        try:
            max_de = float(raw_max_de)
            if max_de <= 0:
                raise ValueError("max_delta_e must be > 0")
        except ValueError:
            return jsonify({"error": "max_delta_e must be a positive number"}), 400

        baseline = db.get_baseline_config()
        latest = db.get_latest_scan()
        samples = db.get_calibration_samples(session_id=requested_sid, limit=500) if requested_sid else []
        session_cal = build_session_calibration(samples)

        if latest is None:
            return jsonify(
                {
                    "has_scan": False,
                    "baseline": baseline,
                    "active_session_id": requested_sid,
                    "calibration_status": "SENSOR_BASELINE_COMPLETE",
                    "calibration_message": f"Sensor baseline initialized ({int(RED_BASELINE)} / {int(GREEN_BASELINE)} / {int(BLUE_BASELINE)}). Waiting for live scan.",
                    "recognition": None,
                    "disclaimer": CALIBRATION_DISCLAIMER,
                }
            )

        repeated = None
        if use_median:
            recent = db.get_scans(limit=3)
            if len(recent) >= 2:
                repeated = [(float(r["red"]), float(r["green"]), float(r["blue"])) for r in reversed(recent)]

        rec = recognize_colour_with_baseline(
            raw_rgb=(latest["red"], latest["green"], latest["blue"]),
            baseline_cfg=baseline,
            session_calibration=session_cal,
            repeated_readings=repeated,
            max_delta_e=max_de,
            scan_id=latest["scan_id"],
        )
        return jsonify(
            {
                "has_scan": True,
                "latest_row_id": latest["id"],
                "received_at": latest["received_at"],
                "baseline": baseline,
                "active_session_id": requested_sid,
                "calibration_status": rec["calibration_status"],
                "calibration_message": rec["calibration_message"],
                "fit_metrics": session_cal.get("fit_metrics"),
                "recognition": rec,
                "disclaimer": CALIBRATION_DISCLAIMER,
            }
        )

    @app.post("/api/colour/recognize")
    def api_colour_recognize() -> tuple[Response, int]:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "Request body must be valid JSON"}), 400

        requested_sid = _resolve_session_id(body.get("calibration_session_id")) or "baseline_default"
        use_median = bool(body.get("use_median", False))
        try:
            max_de = float(body.get("max_delta_e", DEFAULT_MAX_MATCH_DELTA_E))
            if max_de <= 0:
                raise ValueError("max_delta_e must be positive")
        except (TypeError, ValueError):
            return jsonify({"error": "max_delta_e must be a positive number"}), 400

        baseline = db.get_baseline_config()
        scan_id = body.get("scan_id")
        if all(k in body and body[k] is not None for k in ("red", "green", "blue")):
            try:
                raw_rgb = validate_rgb_values(body["red"], body["green"], body["blue"])
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        else:
            latest = db.get_latest_scan()
            if latest is None:
                return jsonify({"error": "No live scans available and no RGB values provided"}), 400
            raw_rgb = (float(latest["red"]), float(latest["green"]), float(latest["blue"]))
            scan_id = scan_id or latest["scan_id"]

        repeated = None
        if use_median:
            recent = db.get_scans(limit=3)
            if len(recent) >= 2:
                repeated = [(float(r["red"]), float(r["green"]), float(r["blue"])) for r in reversed(recent)]

        samples = db.get_calibration_samples(session_id=requested_sid, limit=500)
        session_cal = build_session_calibration(samples)
        rec = recognize_colour_with_baseline(
            raw_rgb=raw_rgb,
            baseline_cfg=baseline,
            session_calibration=session_cal,
            repeated_readings=repeated,
            max_delta_e=max_de,
            scan_id=scan_id,
        )

        # Optional rolling baseline update ONLY when enabled AND tightly within baseline lock
        rolling_result = None
        if baseline.get("rolling_enabled"):
            rolling_result = maybe_update_rolling_baseline(
                raw_rgb=raw_rgb,
                current_baseline=baseline,
                rolling_enabled=True,
                repeated_readings=repeated,
            )
            if rolling_result.get("updated"):
                nb = rolling_result["baseline"]
                baseline = db.set_baseline_config(
                    red_baseline=nb["red_baseline"],
                    green_baseline=nb["green_baseline"],
                    blue_baseline=nb["blue_baseline"],
                    tolerance_percent=nb["tolerance_percent"],
                    rolling_enabled=True,
                    is_default=False,
                )

        history_id = None
        if body.get("save_history", True):
            history_id = db.insert_colour_recognition(rec, calibration_session_id=requested_sid)

        return jsonify(
            {
                "history_id": history_id,
                "baseline": baseline,
                "rolling_update": rolling_result,
                "active_session_id": requested_sid,
                "recognition": rec,
                "disclaimer": CALIBRATION_DISCLAIMER,
            }
        ), 200

    @app.get("/api/colour/history")
    def api_colour_history() -> tuple[Response, int] | Response:
        try:
            limit = int(request.args.get("limit", "50"))
        except ValueError:
            return jsonify({"error": "Parameter 'limit' must be an integer"}), 400
        session_id = request.args.get("session_id") or None
        rows = db.get_colour_recognition_history(limit=limit, session_id=session_id)
        return jsonify({"history": rows, "disclaimer": CALIBRATION_DISCLAIMER})

    # EXTERNAL PUBLIC DATASETS (READ-ONLY RESEARCH; SEPARATE FROM TCS3200 ML)
    def _external_root() -> Path:
        return cfg.project_root / "data_external"

    def _parse_pagination():
        try:
            limit = int(request.args.get("limit", "50"))
            offset = int(request.args.get("offset", "0"))
        except (TypeError, ValueError):
            return None, (jsonify({"error": "Parameters 'limit' and 'offset' must be integers"}), 400)
        if limit < 1 or limit > 500:
            return None, (jsonify({"error": "Parameter 'limit' must be between 1 and 500"}), 400)
        if offset < 0:
            return None, (jsonify({"error": "Parameter 'offset' cannot be negative"}), 400)
        return (limit, offset), None

    def _validate_optical(require_both):
        source = request.args.get("source") or None
        mt = request.args.get("measurement_type") or None
        if require_both and (not source or not mt):
            return None, None, (jsonify({"error": "Parameters 'source' and 'measurement_type' are required"}), 400)
        if source is not None and source not in load_sources(_external_root()):
            return None, None, (jsonify({"error": f"unknown source: {source}"}), 400)
        if mt is not None and source is not None and (source, mt) not in optical_research.DATASET_INDEX:
            return None, None, (jsonify({"error": f"measurement_type '{mt}' is not valid for source '{source}'"}), 400)
        if mt is not None and source is None and mt not in {m for _, m in optical_research.DATASET_INDEX}:
            return None, None, (jsonify({"error": f"unknown measurement_type: {mt}"}), 400)
        return source, mt, None

    @app.get("/api/regional/meta")
    def api_regional_meta() -> Response:
        return jsonify(regional_intelligence.get_regional_meta(_external_root()))

    @app.get("/api/regional/states")
    def api_regional_states() -> Response:
        return jsonify(regional_intelligence.list_states(_external_root(), source=request.args.get("source") or None, fiscal_year=request.args.get("fiscal_year") or None))

    @app.get("/api/regional/districts")
    def api_regional_districts() -> Response:
        return jsonify(regional_intelligence.list_districts(_external_root(), state=request.args.get("state") or None, source=request.args.get("source") or None, fiscal_year=request.args.get("fiscal_year") or None, season=request.args.get("season") or None))

    @app.get("/api/regional/production")
    def api_regional_production():
        parsed, err = _parse_pagination()
        if err is not None:
            return err
        limit, offset = parsed
        return jsonify(regional_intelligence.query_production(_external_root(), source=request.args.get("source") or None, state=request.args.get("state") or None, district=request.args.get("district") or None, fiscal_year=request.args.get("fiscal_year") or None, season=request.args.get("season") or None, limit=limit, offset=offset))

    @app.get("/api/external/sources")
    def api_external_sources() -> Response:
        root = _external_root()
        counts = optical_research.processed_counts(root)
        sources = []
        for slug, record in load_sources(root).items():
            info = counts.get(slug, {})
            entry = record.to_dict()
            entry["records_imported"] = info.get("distinct_samples", info.get("total_records", 0))
            entry["distinct_samples"] = info.get("distinct_samples", info.get("total_records", 0))
            entry["total_modality_rows"] = info.get("total_modality_rows", 0)
            entry["processed"] = {o.get("measurement_type"): o.get("row_count") for o in info.get("processed", [])}
            entry["completeness"] = info.get("completeness")
            if slug in regional_intelligence.SOURCE_UNITS:
                entry["units"] = regional_intelligence.SOURCE_UNITS[slug]
            sources.append(entry)
        return jsonify({"sources": sources, "disclaimer": optical_research.OPTICAL_DISCLAIMER})

    @app.get("/api/external/sources/<slug>")
    def api_external_source_detail(slug: str):
        root = _external_root()
        record = load_sources(root).get(slug)
        if record is None:
            return jsonify({"error": "unknown source slug"}), 404
        info = optical_research.processed_counts(root).get(slug, {})
        raw_dir = root / slug / "raw"
        raw_count = sum(1 for p in raw_dir.rglob("*") if p.is_file()) if raw_dir.is_dir() else 0
        expected_count = optical_research.multispectral_status(root)["expected"]["total"] if slug == "mendeley_multispectral" else None
        labels_and_units = {mt: {"unit": meta["unit"]} for (ds, mt), meta in optical_research.DATASET_INDEX.items() if ds == slug}
        if slug in regional_intelligence.SOURCE_UNITS:
            labels_and_units["agriculture_stats"] = {"unit": regional_intelligence.SOURCE_UNITS[slug]["unit"]}
        detail = record.to_dict()
        detail.update({"files": {"raw_count": raw_count, "expected_count": expected_count, "complete": info.get("completeness") == "complete"}, "completeness": info.get("completeness"), "total_records": info.get("total_records", 0), "distinct_samples": info.get("distinct_samples", info.get("total_records", 0)), "total_modality_rows": info.get("total_modality_rows", 0), "processed": info.get("processed", []), "labels_and_units": labels_and_units, "disclaimer": optical_research.OPTICAL_DISCLAIMER})
        return jsonify(detail)

    @app.get("/api/external/optical/stats")
    def api_external_optical_stats():
        source, mt, err = _validate_optical(require_both=False)
        if err is not None:
            return err
        return jsonify(optical_research.get_dataset_stats(_external_root(), source=source, measurement_type=mt))

    @app.get("/api/external/optical/levels")
    def api_external_optical_levels():
        source, mt, err = _validate_optical(require_both=True)
        if err is not None:
            return err
        return jsonify(optical_research.get_levels(_external_root(), source, mt))

    @app.get("/api/external/optical/samples")
    def api_external_optical_samples():
        source, mt, err = _validate_optical(require_both=True)
        if err is not None:
            return err
        parsed, perr = _parse_pagination()
        if perr is not None:
            return perr
        limit, offset = parsed
        columns = None
        raw_columns = request.args.get("columns") or None
        if raw_columns:
            columns = [c.strip() for c in raw_columns.split(",") if c.strip()]
            if len(columns) > 50:
                return jsonify({"error": "Parameter 'columns' accepts at most 50 columns"}), 400
        try:
            return jsonify(optical_research.get_samples(_external_root(), source, mt, level=request.args.get("level") or None, sample_id=request.args.get("sample_id") or None, limit=limit, offset=offset, columns=columns))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/external/optical/images")
    def api_external_optical_images():
        source = request.args.get("source") or None
        if not source:
            return jsonify({"error": "Parameter 'source' is required"}), 400
        if source not in load_sources(_external_root()):
            return jsonify({"error": f"unknown source: {source}"}), 400
        if source not in ("mendeley_colourimeter", "mendeley_multispectral"):
            return jsonify({"error": f"source '{source}' has no image index"}), 400
        parsed, err = _parse_pagination()
        if err is not None:
            return err
        limit, offset = parsed
        return jsonify(optical_research.get_images(_external_root(), source, level=request.args.get("level") or None, band=request.args.get("band") or None, limit=limit, offset=offset))

    @app.get("/api/external/optical/multispectral/status")
    def api_external_multispectral_status() -> Response:
        return jsonify(optical_research.multispectral_status(_external_root()))

    @app.get("/api/external/agriculture/states")
    def api_external_agriculture_states() -> Response:
        return jsonify(regional_intelligence.list_states(_external_root(), source=request.args.get("source") or "dataful_district", fiscal_year=request.args.get("fiscal_year") or None))

    @app.get("/api/external/agriculture/districts")
    def api_external_agriculture_districts():
        if "limit" in request.args or "offset" in request.args:
            parsed, err = _parse_pagination()
            if err is not None:
                return err
        return jsonify(regional_intelligence.list_districts(_external_root(), state=request.args.get("state") or None, source=request.args.get("source") or "dataful_district", fiscal_year=request.args.get("fiscal_year") or None, season=request.args.get("season") or None))

    @app.get("/api/external/agriculture/summary")
    def api_external_agriculture_summary():
        group_by = request.args.get("group_by") or "state"
        if group_by not in ("state", "fiscal_year"):
            return jsonify({"error": "Parameter 'group_by' must be 'state' or 'fiscal_year'"}), 400
        return jsonify(regional_intelligence.agriculture_summary(_external_root(), source=request.args.get("source") or "dataful_district", group_by=group_by))

    # ===================================================================
    # INDIA SPICE INTELLIGENCE (india_states_spice_rgb.csv + TCS3200)
    # ===================================================================
    @app.get("/api/spice-intelligence/options")
    def api_spice_intelligence_options() -> Response:
        ds_root = Path(app.config["SPECTRASAFE_DATASET_ROOT"])
        return jsonify(india_spice.get_spice_options(dataset_root=ds_root, db=db))

    @app.get("/api/spice-intelligence/catalog")
    def api_spice_intelligence_catalog() -> tuple[Response, int] | Response:
        ds_root = Path(app.config["SPECTRASAFE_DATASET_ROOT"])
        try:
            catalog = india_spice.inspect_spice_selection(
                state=request.args.get("state", ""),
                spice=request.args.get("spice", ""),
                dataset_root=ds_root,
                db=db,
            )
            catalog.pop("_all_rows", None)
            return jsonify(catalog)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/spice-intelligence/scan")
    def api_spice_intelligence_scan() -> tuple[Response, int]:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "Request body must be valid JSON"}), 400

        ds_root = Path(app.config["SPECTRASAFE_DATASET_ROOT"])

        raw_consumed = body.get("last_consumed_row_id")
        last_consumed_row_id: int | None = None
        if raw_consumed is not None and raw_consumed != "":
            try:
                last_consumed_row_id = int(raw_consumed)
            except (TypeError, ValueError):
                return jsonify({"error": "last_consumed_row_id must be an integer"}), 400

        raw_max_age = body.get("max_age_seconds", india_spice.DEFAULT_STALE_SCAN_SECONDS)
        try:
            max_age_seconds = float(raw_max_age)
            if max_age_seconds < 0:
                raise ValueError("max_age_seconds cannot be negative")
        except (TypeError, ValueError):
            return jsonify({"error": "max_age_seconds must be a non-negative number"}), 400

        try:
            latest_scan = db.get_latest_scan()
            baseline_cfg = db.get_baseline_config()
            result = india_spice.evaluate_spice_scan(
                state=body.get("state", ""),
                spice=body.get("spice", ""),
                latest_scan=latest_scan,
                baseline_cfg=baseline_cfg,
                dataset_root=ds_root,
                db=db,
                last_consumed_row_id=last_consumed_row_id,
                max_age_seconds=max_age_seconds,
            )
            return jsonify(result), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    return app


def main() -> None:
    cfg = load_config()
    app = create_app(config=cfg)
    logger.info("Starting SpectraSafe dashboard on http://%s:%s", cfg.flask_host, cfg.flask_port)
    app.run(host=cfg.flask_host, port=cfg.flask_port, debug=cfg.flask_debug)


if __name__ == "__main__":
    main()
