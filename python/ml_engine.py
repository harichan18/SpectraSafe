"""Reusable KNN inference engine with out-of-distribution (OOD) safeguards."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np

from python.config import load_config
from python.utils import (
    EXPERIMENTAL_DISCLAIMER,
    OOD_PREDICTION_LABEL,
    VALIDATION_STATUS_UNVALIDATED,
    configure_logging,
    validate_rgb_values,
)


logger = configure_logging("spectrasafe.ml")


class ModelNotAvailableError(RuntimeError):
    """Raised when the serialized KNN model bundle is missing or invalid."""


class SpectraSafeMLEngine:
    """
    Loads the trained StandardScaler + KNeighborsClassifier bundle once and
    evaluates incoming RGB measurements with distribution boundary checks.
    """

    def __init__(self, model_path: Path | None = None):
        cfg = load_config()
        self.model_path = Path(model_path) if model_path else cfg.model_path
        self.model = None
        self.scaler = None
        self.metadata: dict[str, Any] = {}
        self.loaded: bool = False
        self.load_error: str | None = None

    def load(self) -> None:
        """Load the saved model bundle from disk once."""
        if not self.model_path.exists():
            self.loaded = False
            self.load_error = f"Model artifact not found at {self.model_path}"
            raise ModelNotAvailableError(self.load_error)

        try:
            bundle = joblib.load(self.model_path)
        except Exception as exc:
            self.loaded = False
            self.load_error = f"Failed to load model artifact: {exc}"
            raise ModelNotAvailableError(self.load_error) from exc

        if not isinstance(bundle, dict) or "model" not in bundle or "scaler" not in bundle:
            self.loaded = False
            self.load_error = "Invalid model bundle format (expected 'model' and 'scaler')"
            raise ModelNotAvailableError(self.load_error)

        model = bundle["model"]
        scaler = bundle["scaler"]
        if not hasattr(model, "predict") or not hasattr(model, "kneighbors"):
            self.loaded = False
            self.load_error = "Loaded model object does not implement KNN interface"
            raise ModelNotAvailableError(self.load_error)
        if not hasattr(scaler, "transform"):
            self.loaded = False
            self.load_error = "Loaded scaler object does not implement transform()"
            raise ModelNotAvailableError(self.load_error)

        self.model = model
        self.scaler = scaler
        self.metadata = bundle.get("metadata", {}) or {}
        self.loaded = True
        self.load_error = None
        logger.info(
            "Loaded SpectraSafe KNN model from %s (mode=%s, k=%s)",
            self.model_path,
            self.metadata.get("dataset_mode", "unknown"),
            self.metadata.get("n_neighbors", getattr(model, "n_neighbors", "?")),
        )

    def ensure_loaded(self) -> None:
        """Load model lazily on first prediction if not already loaded."""
        if not self.loaded:
            self.load()

    def get_model_summary(self) -> dict[str, Any]:
        """Return safe status metadata for API and diagnostics."""
        if not self.loaded:
            return {
                "loaded": False,
                "model_path": str(self.model_path),
                "error": self.load_error or "Model not loaded yet",
                "validation_status": VALIDATION_STATUS_UNVALIDATED,
            }

        dist_stats = self.metadata.get("distribution_stats", {})
        return {
            "loaded": True,
            "model_path": str(self.model_path),
            "model_type": self.metadata.get("model_type", "KNeighborsClassifier"),
            "n_neighbors": self.metadata.get("n_neighbors"),
            "classes": self.metadata.get("classes", []),
            "dataset_mode": self.metadata.get("dataset_mode", "demo"),
            "has_sample_id": bool(self.metadata.get("has_sample_id", False)),
            "validation_status": self.metadata.get("validation_status", VALIDATION_STATUS_UNVALIDATED),
            "trained_at_utc": self.metadata.get("trained_at_utc"),
            "feature_stats": dist_stats.get("feature_stats", {}),
            "ood_thresholds": dist_stats.get("ood_thresholds", {}),
        }

    def predict(
        self,
        red: float | int,
        green: float | int,
        blue: float | int,
        scan_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Evaluate a single RGB measurement using the saved scaler and KNN model.
        Preserves scan_id and enforces out-of-distribution checks.
        """
        self.ensure_loaded()
        assert self.model is not None and self.scaler is not None

        r_val, g_val, b_val = validate_rgb_values(red, green, blue)
        sample = np.array([[r_val, g_val, b_val]], dtype=float)
        sample_scaled = self.scaler.transform(sample)

        # Compute standardized distances and z-score diagnostics
        dists, _ = self.model.kneighbors(sample_scaled)
        nearest_distance = float(dists[0][0])
        mean_k_distance = float(np.mean(dists[0]))
        max_abs_z = float(np.max(np.abs(sample_scaled[0])))

        ood_cfg = self.metadata.get("distribution_stats", {}).get("ood_thresholds", {})
        max_nn_dist = float(ood_cfg.get("max_scaled_nn_distance", 1.5))
        max_z_threshold = float(ood_cfg.get("max_abs_z_score", 3.0))

        ood_reasons: list[str] = []
        if nearest_distance > max_nn_dist:
            ood_reasons.append(
                f"scaled nearest-neighbor distance {nearest_distance:.3f} > {max_nn_dist:.3f}"
            )
        if max_abs_z > max_z_threshold:
            ood_reasons.append(
                f"max |z-score| {max_abs_z:.3f} > {max_z_threshold:.3f}"
            )

        in_distribution = len(ood_reasons) == 0

        # Raw model output for diagnostics / in-range classification
        raw_pred = str(self.model.predict(sample_scaled)[0])
        probs = self.model.predict_proba(sample_scaled)[0]
        classes = [str(c) for c in self.model.classes_]
        vote_ratios = {cls: round(float(p), 4) for cls, p in zip(classes, probs)}
        winning_vote_ratio = round(float(vote_ratios.get(raw_pred, 0.0)), 4)

        has_sample_id = bool(self.metadata.get("has_sample_id", False))
        is_lab_validated = bool(self.metadata.get("is_lab_validated", False))

        if not in_distribution:
            prediction_text = OOD_PREDICTION_LABEL
            predicted_label = None
            confidence = None
            confidence_note = "Out of training range; confidence omitted."
            status_code = "OUT_OF_RANGE"
        else:
            predicted_label = raw_pred
            mode_suffix = " (Demo Class)" if not has_sample_id else ""
            prediction_text = f"Experimental model prediction: {raw_pred}{mode_suffix}"
            status_code = "OK"
            if has_sample_id and is_lab_validated:
                confidence = winning_vote_ratio
                confidence_note = "KNN neighbor vote proportion (validated dataset)."
            else:
                # Scientific safeguard: never present uncalibrated demo KNN votes as clinical probability
                confidence = None
                confidence_note = (
                    "Experimental unvalidated dataset; neighbor agreement is non-probabilistic."
                )

        return {
            "scan_id": scan_id,
            "red": int(round(r_val)) if r_val.is_integer() else r_val,
            "green": int(round(g_val)) if g_val.is_integer() else g_val,
            "blue": int(round(b_val)) if b_val.is_integer() else b_val,
            "prediction": prediction_text,
            "predicted_label": predicted_label,
            "confidence": confidence,
            "confidence_note": confidence_note,
            "neighbor_vote_ratio": winning_vote_ratio if in_distribution else None,
            "vote_breakdown": vote_ratios if in_distribution else None,
            "validation_status": VALIDATION_STATUS_UNVALIDATED,
            "disclaimer": EXPERIMENTAL_DISCLAIMER,
            "in_distribution": in_distribution,
            "nearest_distance": round(nearest_distance, 4),
            "mean_k_distance": round(mean_k_distance, 4),
            "max_abs_z": round(max_abs_z, 4),
            "ood_reasons": ood_reasons,
            "scaled_features": [round(float(x), 4) for x in sample_scaled[0]],
            "status": status_code,
        }
