"""
SpectraSafe - K-Nearest Neighbors (KNN) ML Training Pipeline
============================================================
Portable IoT Turmeric Optical Screening System
Hardware: TCS3200 Color Sensor + ESP32
Model: K-Nearest Neighbors (KNN) + StandardScaler

IMPORTANT SCIENTIFIC DISCLAIMER:
------------------------------------------------------------
1. safe.csv contains 100 genuine TCS3200 readings of pure turmeric.
2. adulterated_demo.csv contains 98 readings from a second test setup.
   It is labeled "Adulterated" solely as a DEMO / second class so that
   the complete machine learning pipeline (ingestion, scaling, training,
   evaluation, serialization, and inference) can be verified end-to-end.
3. Because the second dataset is NOT chemically verified adulterated
   turmeric, metrics obtained on demo data reflect pipeline separation only.
   Do NOT claim or present this as laboratory-validated detection accuracy.
4. When genuine datasets containing 'Sample_ID' are provided, this pipeline
   automatically uses GroupShuffleSplit so all readings from any physical
   sample stay strictly in either train or test, preventing data leakage.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import (
    ConfusionMatrixDisplay,
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import GroupShuffleSplit, train_test_split
from sklearn.neighbors import KNeighborsClassifier
from sklearn.preprocessing import StandardScaler

# Ensure UTF-8 console output for Windows cmd/PowerShell compatibility
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


FEATURE_COLUMNS = ["R", "G", "B"]
DEFAULT_OOD_MAX_ABS_Z = 3.0
DEFAULT_OOD_MIN_DISTANCE = 1.5


def get_project_root() -> Path:
    """Return the absolute path to the project root directory."""
    return Path(__file__).resolve().parent


def normalize_dataset_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Normalize CSV column aliases so both 'R,G,B' and 'Red,Green,Blue' schemas
    work seamlessly without mutating source files.
    """
    normalized = df.copy()
    rename_map = {}
    if "R" not in normalized.columns and "Red" in normalized.columns:
        rename_map["Red"] = "R"
    if "G" not in normalized.columns and "Green" in normalized.columns:
        rename_map["Green"] = "G"
    if "B" not in normalized.columns and "Blue" in normalized.columns:
        rename_map["Blue"] = "B"
    if rename_map:
        normalized = normalized.rename(columns=rename_map)
    return normalized


# =====================================================================
# STEP 1: LOAD AND VALIDATE DATASETS
# =====================================================================
def load_and_prepare_data(
    base_dir: Path,
    custom_csv_path: str | None = None,
) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    """
    Load either a custom Sample_ID dataset or the default demo datasets
    (dataset/safe.csv + dataset/adulterated_demo.csv).
    """
    print("\n" + "=" * 65)
    print("      SPECTRASAFE - KNN TRAINING & EVALUATION PIPELINE")
    print("=" * 65)

    required_features = list(FEATURE_COLUMNS)
    required_columns = required_features + ["Label"]

    if custom_csv_path:
        csv_file = Path(custom_csv_path)
        if not csv_file.is_absolute():
            csv_file = base_dir / custom_csv_path
        if not csv_file.exists():
            raise FileNotFoundError(f"Specified dataset file not found: {csv_file}")
        print(f"[*] Ingesting custom/real experimental dataset: {csv_file.name}")
        df_all = normalize_dataset_columns(pd.read_csv(csv_file))
        dataset_sources = [str(csv_file.name)]
    else:
        safe_file = base_dir / "dataset" / "safe.csv"
        demo_file = base_dir / "dataset" / "adulterated_demo.csv"

        if not safe_file.exists():
            raise FileNotFoundError(f"Missing required dataset: {safe_file}")
        if not demo_file.exists():
            raise FileNotFoundError(f"Missing required dataset: {demo_file}")

        df_safe = normalize_dataset_columns(pd.read_csv(safe_file))
        df_demo = normalize_dataset_columns(pd.read_csv(demo_file))

        for name, df_part in [("safe.csv", df_safe), ("adulterated_demo.csv", df_demo)]:
            missing = [col for col in required_columns if col not in df_part.columns]
            if missing:
                raise ValueError(f"{name} is missing mandatory column(s): {missing}")

        df_all = pd.concat([df_safe, df_demo], ignore_index=True)
        dataset_sources = ["dataset/safe.csv", "dataset/adulterated_demo.csv"]

    missing = [col for col in required_columns if col not in df_all.columns]
    if missing:
        raise ValueError(f"Dataset is missing mandatory column(s): {missing}")

    nan_count = int(df_all[required_columns].isnull().sum().sum())
    if nan_count > 0:
        print(f"[WARNING] Found {nan_count} missing value(s). Removing those rows.")
        df_all = df_all.dropna(subset=required_columns).copy()

    for col in required_features:
        df_all[col] = pd.to_numeric(df_all[col], errors="coerce")
    df_all = df_all.dropna(subset=required_features).copy()
    df_all["Label"] = df_all["Label"].astype(str).str.strip()

    unique_labels = sorted(df_all["Label"].unique().tolist())
    has_sample_id = "Sample_ID" in df_all.columns and df_all["Sample_ID"].notna().all()

    print("\n[*] 1. DATASET INGESTION SUMMARY:")
    print(f"    - Total Usable Readings              : {len(df_all)}")
    print(f"    - Input Features (X)                 : {required_features}")
    print(f"    - Target Classes (y)                 : {unique_labels}")
    print(f"    - Sample_ID Tracking Available       : {'YES (Group-Split Mode)' if has_sample_id else 'NO (Demo Mode)'}")

    if has_sample_id:
        num_samples = int(df_all["Sample_ID"].nunique())
        print(f"    - Unique Physical Samples (Dishes)   : {num_samples}")
        for lbl in unique_labels:
            sub_samples = int(df_all[df_all["Label"] == lbl]["Sample_ID"].nunique())
            print(f"      * {lbl}: {sub_samples} distinct sample batches")

    info = {
        "sources": dataset_sources,
        "total_rows": int(len(df_all)),
        "classes": unique_labels,
        "has_sample_id": bool(has_sample_id),
        "dataset_mode": "real_grouped" if has_sample_id else "demo",
    }
    return df_all, required_features, info


# =====================================================================
# STEP 2: GROUP-BASED OR STRATIFIED SPLIT AND FEATURE SCALING
# =====================================================================
def split_and_scale_data(
    df: pd.DataFrame,
    feature_cols: list[str],
    test_size: float = 0.2,
    random_state: int = 42,
):
    """
    Split dataset BEFORE fitting StandardScaler to prevent data leakage.
    Uses GroupShuffleSplit when Sample_ID is available, otherwise stratified split.
    """
    X = df[feature_cols].to_numpy(dtype=float)
    y = df["Label"].to_numpy()

    has_sample_id = "Sample_ID" in df.columns and df["Sample_ID"].notna().all()
    if has_sample_id:
        print("\n[*] 2. TRAIN / TEST SPLIT (Group-Based via 'Sample_ID'):")
        print("    [!] SCIENTIFIC INTEGRITY ENFORCED:")
        print("        All readings from any physical sample stay strictly in train OR test.")

        gss = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=random_state)
        train_idx, test_idx = next(gss.split(X, y, groups=df["Sample_ID"]))

        X_train, X_test = X[train_idx], X[test_idx]
        y_train, y_test = y[train_idx], y[test_idx]

        train_samples = sorted(df.iloc[train_idx]["Sample_ID"].astype(str).unique())
        test_samples = sorted(df.iloc[test_idx]["Sample_ID"].astype(str).unique())
        overlap = set(train_samples).intersection(set(test_samples))
        if overlap:
            raise AssertionError(f"Critical leakage: {overlap} present in both train and test")

        print(f"    - Training Readings: {len(X_train)} across {len(train_samples)} batches")
        print(f"    - Testing Readings : {len(X_test)} across {len(test_samples)} batches")
        print("    - Zero-Leakage Check: PASSED")
    else:
        X_train, X_test, y_train, y_test = train_test_split(
            X,
            y,
            test_size=test_size,
            random_state=random_state,
            stratify=y,
        )
        print("\n[*] 2. TRAIN / TEST SPLIT (Stratified - Demo Dataset Mode):")
        print(f"    - Training Samples : {len(X_train)} (80%)")
        print(f"    - Testing Samples  : {len(X_test)} (20%)")
        print("    [!] 'Sample_ID' not present in demo CSVs. Evaluating with stratified split.")

    # Strict featurization ordering: fit scaler ONLY on training split
    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    return X_train, X_test, X_train_scaled, X_test_scaled, y_train, y_test, scaler


# =====================================================================
# STEP 3: TRAIN KNN MODEL (k=5) & COMPUTE EVALUATION METRICS
# =====================================================================
def train_and_evaluate_knn(
    X_train_scaled: np.ndarray,
    X_test_scaled: np.ndarray,
    y_train: np.ndarray,
    y_test: np.ndarray,
    base_dir: Path,
    k: int = 5,
    save_plots: bool = True,
) -> tuple[KNeighborsClassifier, dict[str, Any]]:
    """Train KNeighborsClassifier, evaluate on test split, and optionally save plots."""
    effective_k = min(k, len(X_train_scaled))
    print(f"\n[*] 3. TRAINING K-NEAREST NEIGHBORS (k={effective_k}):")
    knn = KNeighborsClassifier(n_neighbors=effective_k, metric="euclidean")
    knn.fit(X_train_scaled, y_train)

    y_pred = knn.predict(X_test_scaled)
    labels = sorted(list(set(y_train).union(set(y_test))))
    pos_label = "Safe" if "Safe" in labels else labels[0]
    avg_mode = "binary" if len(labels) == 2 else "macro"

    acc = float(accuracy_score(y_test, y_pred))
    prec = float(precision_score(y_test, y_pred, pos_label=pos_label, average=avg_mode, zero_division=0))
    rec = float(recall_score(y_test, y_pred, pos_label=pos_label, average=avg_mode, zero_division=0))
    f1 = float(f1_score(y_test, y_pred, pos_label=pos_label, average=avg_mode, zero_division=0))

    print("\n" + "-" * 65)
    print(f" MODEL PERFORMANCE METRICS (k={effective_k} on Test Split)")
    print("-" * 65)
    print(f"  Test Accuracy          : {acc * 100:.2f}%")
    print(f"  Precision ({pos_label})       : {prec * 100:.2f}%")
    print(f"  Recall ({pos_label})          : {rec * 100:.2f}%")
    print(f"  F1-Score ({pos_label})        : {f1 * 100:.2f}%")
    print("\n Detailed Classification Report:")
    print(classification_report(y_test, y_pred, labels=labels, digits=4, zero_division=0))

    cm = confusion_matrix(y_test, y_pred, labels=labels)
    if save_plots:
        fig, ax = plt.subplots(figsize=(6, 5))
        disp = ConfusionMatrixDisplay(confusion_matrix=cm, display_labels=labels)
        disp.plot(cmap="Blues", values_format="d", ax=ax, colorbar=False)
        ax.set_title(
            f"SpectraSafe - KNN Confusion Matrix (k={effective_k})",
            fontsize=11,
            fontweight="bold",
        )
        plt.tight_layout()

        cm_path_root = base_dir / "confusion_matrix.png"
        plt.savefig(cm_path_root, dpi=300)

        results_dir = base_dir / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        cm_path_results = results_dir / "confusion_matrix.png"
        plt.savefig(cm_path_results, dpi=300)
        plt.close()
        print(f"\n [OK] Confusion matrix plot saved to: {cm_path_root.name} and results/{cm_path_results.name}")

    metrics = {
        "k": effective_k,
        "test_accuracy": acc,
        "precision": prec,
        "recall": rec,
        "f1_score": f1,
        "labels": labels,
        "test_size": int(len(y_test)),
        "train_size": int(len(y_train)),
    }
    return knn, metrics


# =====================================================================
# STEP 4: COMPARE MULTIPLE K VALUES
# =====================================================================
def compare_k_values(
    X_train_scaled: np.ndarray,
    X_test_scaled: np.ndarray,
    y_train: np.ndarray,
    y_test: np.ndarray,
    k_values: tuple[int, ...] = (1, 3, 5, 7, 9),
) -> list[dict[str, Any]]:
    """Evaluate KNN across multiple k values on the fixed test split."""
    print("\n" + "-" * 65)
    print(" 4. HYPERPARAMETER ANALYSIS: COMPARISON OF K VALUES")
    print("-" * 65)

    results: list[dict[str, Any]] = []
    for k in k_values:
        if k > len(X_train_scaled):
            continue
        model = KNeighborsClassifier(n_neighbors=k, metric="euclidean")
        model.fit(X_train_scaled, y_train)
        acc = float(model.score(X_test_scaled, y_test))
        results.append({"k": k, "Accuracy (%)": f"{acc * 100:.2f}%", "accuracy": acc})

    if results:
        df_k = pd.DataFrame(results)
        print(df_k[["k", "Accuracy (%)"]].to_string(index=False))
    return results


# =====================================================================
# STEP 5: DISTRIBUTION CALIBRATION & MODEL SERIALIZATION
# =====================================================================
def compute_training_distribution_stats(
    X_train: np.ndarray,
    X_train_scaled: np.ndarray,
    y_train: np.ndarray,
    knn_model: KNeighborsClassifier,
    feature_names: list[str],
) -> dict[str, Any]:
    """
    Compute empirical training distribution bounds and nearest-neighbor distance
    thresholds strictly from X_train for out-of-distribution (OOD) detection.
    """
    feature_stats: dict[str, dict[str, float]] = {}
    for idx, col in enumerate(feature_names):
        vals = X_train[:, idx]
        feature_stats[col] = {
            "min": float(np.min(vals)),
            "max": float(np.max(vals)),
            "mean": float(np.mean(vals)),
            "std": float(np.std(vals, ddof=0)),
            "p01": float(np.percentile(vals, 1)),
            "p99": float(np.percentile(vals, 99)),
        }

    class_stats: dict[str, dict[str, dict[str, float]]] = {}
    for cls in sorted(set(y_train.tolist())):
        mask = y_train == cls
        cls_vals = X_train[mask]
        class_stats[str(cls)] = {
            col: {
                "mean": float(np.mean(cls_vals[:, idx])),
                "std": float(np.std(cls_vals[:, idx], ddof=0)),
                "min": float(np.min(cls_vals[:, idx])),
                "max": float(np.max(cls_vals[:, idx])),
            }
            for idx, col in enumerate(feature_names)
        }

    # Leave-one-out 1-NN distance on training set (using 2 neighbors, take index 1)
    if len(X_train_scaled) > 1:
        dists, _ = knn_model.kneighbors(X_train_scaled, n_neighbors=2)
        loo_1nn_dists = dists[:, 1]
        p95_1nn = float(np.percentile(loo_1nn_dists, 95))
        p99_1nn = float(np.percentile(loo_1nn_dists, 99))
        max_1nn = float(np.max(loo_1nn_dists))
    else:
        p95_1nn = 0.0
        p99_1nn = 0.0
        max_1nn = 0.0

    ood_distance_threshold = float(max(DEFAULT_OOD_MIN_DISTANCE, p99_1nn * 3.0))

    return {
        "feature_stats": feature_stats,
        "class_stats": class_stats,
        "train_1nn_distance": {
            "p95": p95_1nn,
            "p99": p99_1nn,
            "max": max_1nn,
        },
        "ood_thresholds": {
            "max_scaled_nn_distance": ood_distance_threshold,
            "max_abs_z_score": DEFAULT_OOD_MAX_ABS_Z,
        },
    }


def save_model_artifacts(
    model: KNeighborsClassifier,
    scaler: StandardScaler,
    feature_names: list[str],
    dataset_info: dict[str, Any],
    metrics: dict[str, Any],
    distribution_stats: dict[str, Any],
    model_output_path: Path,
) -> Path:
    """Persist trained model, scaler, and distribution metadata to models/."""
    model_output_path.parent.mkdir(parents=True, exist_ok=True)
    trained_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    metadata = {
        "model_type": "KNeighborsClassifier",
        "n_neighbors": int(model.n_neighbors),
        "metric": str(model.metric),
        "feature_names": list(feature_names),
        "classes": [str(c) for c in model.classes_],
        "dataset_mode": dataset_info["dataset_mode"],
        "has_sample_id": bool(dataset_info["has_sample_id"]),
        "is_lab_validated": False,
        "validation_status": "NOT_LAB_VALIDATED",
        "dataset_sources": dataset_info["sources"],
        "total_rows": int(dataset_info["total_rows"]),
        "metrics": metrics,
        "distribution_stats": distribution_stats,
        "trained_at_utc": trained_at,
    }

    bundle = {
        "model": model,
        "scaler": scaler,
        "metadata": metadata,
    }

    joblib.dump(bundle, model_output_path)

    metadata_json_path = model_output_path.parent / "model_metadata.json"
    with open(metadata_json_path, "w", encoding="utf-8") as fh:
        json.dump(metadata, fh, indent=2)

    print(f"\n [OK] Saved reusable model artifact : {model_output_path}")
    print(f" [OK] Saved model metadata JSON     : {metadata_json_path}")
    return model_output_path


def train_and_save_pipeline(
    base_dir: Path | None = None,
    custom_csv_path: str | None = None,
    model_output_path: Path | None = None,
    k: int = 5,
    save_plots: bool = True,
) -> dict[str, Any]:
    """Programmatic entry point to train, evaluate, and save the KNN pipeline."""
    root = base_dir or get_project_root()
    target_model_path = model_output_path or (root / "models" / "spectrasafe_knn.joblib")

    df, feature_cols, dataset_info = load_and_prepare_data(root, custom_csv_path=custom_csv_path)
    X_train, _, X_train_scaled, X_test_scaled, y_train, y_test, scaler = split_and_scale_data(
        df, feature_cols, test_size=0.2, random_state=42
    )
    knn_model, metrics = train_and_evaluate_knn(
        X_train_scaled, X_test_scaled, y_train, y_test, base_dir=root, k=k, save_plots=save_plots
    )
    k_comparison = compare_k_values(
        X_train_scaled, X_test_scaled, y_train, y_test, k_values=(1, 3, 5, 7, 9)
    )
    distribution_stats = compute_training_distribution_stats(
        X_train, X_train_scaled, y_train, knn_model, feature_cols
    )
    save_model_artifacts(
        knn_model, scaler, feature_cols, dataset_info, metrics, distribution_stats, target_model_path
    )

    return {
        "model": knn_model,
        "scaler": scaler,
        "metrics": metrics,
        "k_comparison": k_comparison,
        "distribution_stats": distribution_stats,
        "model_path": target_model_path,
    }


def manual_prediction_section(
    knn_model: KNeighborsClassifier,
    scaler: StandardScaler,
    cli_args: list[str] | None = None,
    interactive: bool = True,
) -> None:
    """Support CLI --predict or interactive single-sample console testing."""
    print("\n" + "=" * 65)
    print(" 5. SINGLE-SAMPLE PREDICTION INTERACTION (EXPERIMENTAL)")
    print("=" * 65)
    print(" Reference Demo Means: Safe ~ R:1042, G:795, B:846 | Demo ~ R:805, G:617, B:698")
    print(" Disclaimer: Experimental screening only — NOT_LAB_VALIDATED")

    def predict_sample(r_val: float, g_val: float, b_val: float) -> None:
        sample = np.array([[r_val, g_val, b_val]], dtype=float)
        sample_scaled = scaler.transform(sample)
        pred = knn_model.predict(sample_scaled)[0]
        probs = knn_model.predict_proba(sample_scaled)[0]
        classes = knn_model.classes_
        prob_dict = {cls: prob for cls, prob in zip(classes, probs)}

        print(f"\n --> Input Sensor Values : R={r_val:.1f}, G={g_val:.1f}, B={b_val:.1f}")
        print(f" --> Scaled Features     : [{sample_scaled[0][0]:.3f}, {sample_scaled[0][1]:.3f}, {sample_scaled[0][2]:.3f}]")
        print(f" --> Experimental Class  : *** {pred} (NOT_LAB_VALIDATED) ***")
        prob_str = ", ".join([f"{cls}={prob_dict.get(cls, 0.0)*100:.1f}%" for cls in classes])
        print(f" --> Neighbor Vote Ratio : {prob_str}")

    if cli_args and len(cli_args) == 3:
        try:
            r, g, b = float(cli_args[0]), float(cli_args[1]), float(cli_args[2])
            predict_sample(r, g, b)
            return
        except ValueError:
            print("[WARNING] Invalid numeric values passed via --predict.")

    if interactive and sys.stdin.isatty():
        try:
            user_choice = input("\nWould you like to enter manual R, G, B readings? (y/n, default 'n'): ").strip().lower()
            if user_choice in ["y", "yes"]:
                raw_r = input("Enter R value: ").strip()
                raw_g = input("Enter G value: ").strip()
                raw_b = input("Enter B value: ").strip()
                if raw_r and raw_g and raw_b:
                    predict_sample(float(raw_r), float(raw_g), float(raw_b))
                    return
        except (ValueError, EOFError, KeyboardInterrupt):
            print("\nSkipping manual prompt.")

    print("\n--- Running Sample Demonstrations ---")
    predict_sample(1042.0, 795.0, 846.0)
    predict_sample(805.0, 617.0, 698.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="SpectraSafe KNN Training Pipeline")
    parser.add_argument(
        "--data",
        "--dataset",
        type=str,
        default=None,
        help="Path to custom CSV dataset with R/Red, G/Green, B/Blue, Label, and optional Sample_ID",
    )
    parser.add_argument(
        "--predict",
        nargs=3,
        metavar=("R", "G", "B"),
        help="Predict label for custom R, G, B values (e.g. --predict 1042 795 846)",
    )
    parser.add_argument(
        "--no-interactive",
        action="store_true",
        help="Disable interactive console prompt after training",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=5,
        help="Number of neighbors k for KNN (default: 5)",
    )
    args = parser.parse_args()

    base_dir = get_project_root()
    try:
        artifacts = train_and_save_pipeline(
            base_dir=base_dir,
            custom_csv_path=args.data,
            k=args.k,
            save_plots=True,
        )
    except Exception as exc:
        print(f"[ERROR] {exc}")
        sys.exit(1)

    manual_prediction_section(
        artifacts["model"],
        artifacts["scaler"],
        cli_args=args.predict,
        interactive=not args.no_interactive,
    )

    print("\n" + "=" * 65)
    print("      TRAINING PIPELINE FINISHED SUCCESSFULLY")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
