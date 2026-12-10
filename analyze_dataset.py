"""
SpectraSafe - Dataset Analysis & Visualization Script
=====================================================
College Project: Portable IoT Device for Turmeric Adulteration Detection
Hardware: TCS3200 Color Sensor + ESP32
Model: K-Nearest Neighbors (KNN)

IMPORTANT NOTICE / SCIENTIFIC DISCLAIMER:
-----------------------------------------
- safe.csv contains 100 real TCS3200 sensor readings for pure turmeric.
- adulterated_demo.csv contains 98 readings from a second test setup.
- The second dataset is intentionally labeled "Adulterated" as a DEMO /
  two-class proof-of-concept to verify the data and ML pipeline.
- It is NOT real adulterated turmeric. Do not present demo separation
  or classification metrics as real-world adulteration detection accuracy.
"""

import sys
from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns

# Ensure standard UTF-8 console output if supported
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass


def get_project_root() -> Path:
    """Return the absolute path to the project root directory."""
    return Path(__file__).resolve().parent


def load_and_validate_data(base_dir: Path):
    """
    Load safe and adulterated demo CSV files with robust error handling.
    Returns:
        tuple of (df_safe, df_adulterated, df_combined)
    """
    safe_path = base_dir / "dataset" / "safe.csv"
    adulterated_path = base_dir / "dataset" / "adulterated_demo.csv"

    # Check file existence
    if not safe_path.exists():
        print(f"[ERROR] Safe dataset not found at: {safe_path}")
        sys.exit(1)
    if not adulterated_path.exists():
        print(f"[ERROR] Adulterated demo dataset not found at: {adulterated_path}")
        sys.exit(1)

    print("\n" + "=" * 65)
    print("      SPECTRASAFE - TCS3200 DATASET ANALYSIS PIPELINE")
    print("=" * 65)
    print(f"[*] Loading datasets:")
    print(f"    - Safe:             {safe_path.name}")
    print(f"    - Adulterated Demo: {adulterated_path.name}")

    try:
        df_safe = pd.read_csv(safe_path)
        df_adulterated = pd.read_csv(adulterated_path)
    except Exception as e:
        print(f"[ERROR] Failed to read CSV files: {e}")
        sys.exit(1)

    # Validate required columns
    required_cols = {"R", "G", "B", "Label"}
    for name, df in [("safe.csv", df_safe), ("adulterated_demo.csv", df_adulterated)]:
        missing = required_cols - set(df.columns)
        if missing:
            print(f"[ERROR] File '{name}' is missing required columns: {missing}")
            sys.exit(1)

        # Check for missing values
        null_count = df[["R", "G", "B", "Label"]].isnull().sum().sum()
        if null_count > 0:
            print(f"[WARNING] File '{name}' contains {null_count} null/missing values. Dropping NaN rows.")
            df.dropna(subset=["R", "G", "B", "Label"], inplace=True)

    # Combine datasets for comparative analysis
    df_combined = pd.concat([df_safe, df_adulterated], ignore_index=True)

    # Ensure numeric types for R, G, B
    for col in ["R", "G", "B"]:
        df_combined[col] = pd.to_numeric(df_combined[col], errors="coerce")
    df_combined.dropna(subset=["R", "G", "B"], inplace=True)

    return df_safe, df_adulterated, df_combined


def print_statistics(df_safe: pd.DataFrame, df_adulterated: pd.DataFrame, df_combined: pd.DataFrame):
    """Print descriptive statistics: counts, min, max, mean, std per class."""
    print("\n" + "-" * 65)
    print(" 1. DATASET SUMMARY & ROW COUNTS")
    print("-" * 65)
    print(f"  Safe Samples (Pure Turmeric)       : {len(df_safe)} rows")
    print(f"  Adulterated Demo Samples (Run 2)   : {len(df_adulterated)} rows")
    print(f"  Total Combined Samples             : {len(df_combined)} rows")
    print(f"  Target Classes                     : {list(df_combined['Label'].unique())}")

    print("\n" + "-" * 65)
    print(" 2. SENSOR FEATURE STATISTICS (R, G, B) BY CLASS")
    print("-" * 65)

    channels = ["R", "G", "B"]
    for label_name, df_group in [("Safe (Pure Turmeric)", df_safe), ("Adulterated (Demo Test Run)", df_adulterated)]:
        print(f"\n >>> Class: {label_name} (n={len(df_group)})")
        stats_table = []
        for ch in channels:
            series = df_group[ch]
            stats_table.append({
                "Channel": ch,
                "Min": f"{series.min():.1f}",
                "Max": f"{series.max():.1f}",
                "Mean": f"{series.mean():.2f}",
                "Std Dev": f"{series.std():.3f}"
            })
        print(pd.DataFrame(stats_table).to_string(index=False))

    print("\n" + "-" * 65)
    print(" 3. SCIENTIFIC OBSERVATION")
    print("-" * 65)
    print(" [!] Notice the standard deviations (std < 1.0) are very low because")
    print("     readings were collected sequentially from static experimental setups.")
    print(" [!] The two sets form distinct color-sensor clusters, serving as an")
    print("     ideal sanity check for our data-processing and ML classification pipeline.")


def generate_visualizations(df_combined: pd.DataFrame, results_dir: Path):
    """
    Generate and save comprehensive visualizations in the results directory:
      1. rgb_distributions.png (Box plots and KDE distribution plots)
      2. feature_relationships.png (Pairwise 2D scatter plots)
      3. feature_correlations.png (Correlation heatmap)
      4. 3d_color_space.png (3D scatter plot of R, G, B space)
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    print("\n" + "-" * 65)
    print(" 4. GENERATING VISUALIZATIONS")
    print("-" * 65)

    palette = {"Safe": "#2ecc71", "Adulterated": "#e74c3c"}
    channels = ["R", "G", "B"]

    # -------------------------------------------------------------
    # Plot 1: RGB Channel Distributions (Boxplots & Histograms)
    # -------------------------------------------------------------
    fig, axes = plt.subplots(2, 3, figsize=(15, 9))
    fig.suptitle(
        "SpectraSafe - TCS3200 Color Sensor Channel Distributions\n(Safe vs Adulterated Demo)",
        fontsize=14,
        fontweight="bold"
    )

    for i, ch in enumerate(channels):
        # Boxplot
        sns.boxplot(
            data=df_combined,
            x="Label",
            y=ch,
            hue="Label",
            palette=palette,
            legend=False,
            ax=axes[0, i]
        )
        axes[0, i].set_title(f"{ch} Channel - Boxplot", fontweight="bold")
        axes[0, i].set_ylabel(f"Sensor Reading ({ch})")
        axes[0, i].grid(True, linestyle="--", alpha=0.5)

        # KDE / Histogram
        sns.histplot(
            data=df_combined,
            x=ch,
            hue="Label",
            palette=palette,
            kde=True,
            ax=axes[1, i],
            element="step"
        )
        axes[1, i].set_title(f"{ch} Channel - Distribution", fontweight="bold")
        axes[1, i].set_xlabel(f"Sensor Reading ({ch})")
        axes[1, i].set_ylabel("Count")
        axes[1, i].grid(True, linestyle="--", alpha=0.5)

    plt.tight_layout()
    dist_path = results_dir / "rgb_distributions.png"
    plt.savefig(dist_path, dpi=300)
    plt.close()
    print(f" [OK] Saved: {dist_path.name}")

    # -------------------------------------------------------------
    # Plot 2: Pairwise Feature Relationships (2D Scatter Plots)
    # -------------------------------------------------------------
    pairs = [("R", "G"), ("R", "B"), ("G", "B")]
    fig, axes = plt.subplots(1, 3, figsize=(16, 5))
    fig.suptitle(
        "SpectraSafe - Pairwise Sensor Feature Separation\n(Pipeline Demo Classes)",
        fontsize=14,
        fontweight="bold"
    )

    for i, (x_ch, y_ch) in enumerate(pairs):
        sns.scatterplot(
            data=df_combined,
            x=x_ch,
            y=y_ch,
            hue="Label",
            style="Label",
            palette=palette,
            s=70,
            alpha=0.9,
            ax=axes[i]
        )
        axes[i].set_title(f"{x_ch} vs {y_ch}", fontweight="bold")
        axes[i].set_xlabel(f"{x_ch} Value")
        axes[i].set_ylabel(f"{y_ch} Value")
        axes[i].grid(True, linestyle="--", alpha=0.5)

    plt.tight_layout()
    rel_path = results_dir / "feature_relationships.png"
    plt.savefig(rel_path, dpi=300)
    plt.close()
    print(f" [OK] Saved: {rel_path.name}")

    # -------------------------------------------------------------
    # Plot 3: Feature Correlation Heatmap
    # -------------------------------------------------------------
    fig, ax = plt.subplots(figsize=(6, 5))
    corr = df_combined[channels].corr()
    sns.heatmap(
        corr,
        annot=True,
        cmap="coolwarm",
        vmin=-1,
        vmax=1,
        fmt=".3f",
        square=True,
        linewidths=1,
        cbar_kws={"label": "Pearson Correlation"},
        ax=ax
    )
    ax.set_title("SpectraSafe - Feature Correlation (R, G, B)", fontsize=12, fontweight="bold")
    plt.tight_layout()
    corr_path = results_dir / "feature_correlations.png"
    plt.savefig(corr_path, dpi=300)
    plt.close()
    print(f" [OK] Saved: {corr_path.name}")

    # -------------------------------------------------------------
    # Plot 4: 3D Color Space Representation
    # -------------------------------------------------------------
    fig = plt.figure(figsize=(9, 7))
    ax = fig.add_subplot(111, projection="3d")

    for label_val, color in palette.items():
        subset = df_combined[df_combined["Label"] == label_val]
        ax.scatter(
            subset["R"],
            subset["G"],
            subset["B"],
            c=color,
            label=f"{label_val} (n={len(subset)})",
            s=50,
            alpha=0.8,
            edgecolors="k",
            linewidth=0.5
        )

    ax.set_xlabel("R (Red Channel)", labelpad=10)
    ax.set_ylabel("G (Green Channel)", labelpad=10)
    ax.set_zlabel("B (Blue Channel)", labelpad=10)
    ax.set_title("SpectraSafe - 3D TCS3200 Color Feature Space", fontsize=13, fontweight="bold", pad=20)
    ax.legend(loc="upper left")
    plt.tight_layout()

    space_3d_path = results_dir / "3d_color_space.png"
    plt.savefig(space_3d_path, dpi=300)
    plt.close()
    print(f" [OK] Saved: {space_3d_path.name}")

    print(f"\n[*] All analysis plots saved to: {results_dir.resolve()}")


def main():
    base_dir = get_project_root()
    df_safe, df_adulterated, df_combined = load_and_validate_data(base_dir)
    print_statistics(df_safe, df_adulterated, df_combined)
    results_dir = base_dir / "results"
    generate_visualizations(df_combined, results_dir)
    print("\n" + "=" * 65)
    print("      DATASET ANALYSIS COMPLETED SUCCESSFULLY")
    print("=" * 65)


if __name__ == "__main__":
    main()
