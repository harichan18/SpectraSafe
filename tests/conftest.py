"""Shared pytest fixtures for SpectraSafe automated tests."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from train_knn import train_and_save_pipeline


@pytest.fixture()
def trained_model_path(tmp_path: Path) -> Path:
    """Train a fresh isolated KNN artifact in tmp_path using project demo datasets."""
    dataset_dir = tmp_path / "dataset"
    dataset_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "dataset" / "safe.csv", dataset_dir / "safe.csv")
    shutil.copy2(PROJECT_ROOT / "dataset" / "adulterated_demo.csv", dataset_dir / "adulterated_demo.csv")

    model_path = tmp_path / "models" / "spectrasafe_knn.joblib"
    train_and_save_pipeline(
        base_dir=tmp_path,
        model_output_path=model_path,
        k=5,
        save_plots=False,
    )
    return model_path
