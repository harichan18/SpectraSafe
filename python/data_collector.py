"""
SpectraSafe - Controlled Experimental Dataset Collection & Export Module
=========================================================================
Canonical CSV Schema: Sample_ID,Red,Green,Blue,Label

Design guarantees:
- Preserves original baseline files (dataset/safe.csv, dataset/adulterated_demo.csv)
- Writes experimental datasets strictly inside dataset/real/ (or explicit path)
- Enforces unique Sample_ID and prevents duplicate scan records
- Validates RGB measurement bounds and non-empty labels
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from python.config import load_config
from python.database import SpectraSafeDatabase
from python.utils import configure_logging, validate_identifier, validate_rgb_values


logger = configure_logging("spectrasafe.collector")

CANONICAL_HEADERS = ["Sample_ID", "Red", "Green", "Blue", "Label"]
PROTECTED_BASELINE_FILES = {"safe.csv", "adulterated_demo.csv"}


class SpectraSafeDataCollector:
    """Manages controlled RGB dataset collection into dataset/real/ CSV files."""

    def __init__(self, output_path: Path | str | None = None):
        cfg = load_config()
        default_path = cfg.real_dataset_dir / "turmeric_real_dataset.csv"
        resolved = Path(output_path) if output_path else default_path
        if resolved.name.lower() in PROTECTED_BASELINE_FILES and resolved.parent.name.lower() == "dataset":
            raise ValueError(
                f"Refusing to modify protected baseline dataset '{resolved.name}'. "
                "Experimental datasets must be written under dataset/real/."
            )
        self.output_path = resolved
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self._sample_labels: dict[str, str] = {}
        self._seen_records: set[tuple[str, int, int, int, str]] = set()
        self._ensure_initialized()
        self._load_existing_index()

    def _ensure_initialized(self) -> None:
        if not self.output_path.exists() or self.output_path.stat().st_size == 0:
            with open(self.output_path, mode="w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(CANONICAL_HEADERS)

    def _load_existing_index(self) -> None:
        """Index existing rows to prevent duplicate records and conflicting Sample_ID labels."""
        with open(self.output_path, mode="r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                return
            for row in reader:
                sample_id = (row.get("Sample_ID") or "").strip()
                label = (row.get("Label") or "").strip()
                raw_r = row.get("Red", row.get("R"))
                raw_g = row.get("Green", row.get("G"))
                raw_b = row.get("Blue", row.get("B"))
                if not sample_id or not label or raw_r is None or raw_g is None or raw_b is None:
                    continue
                try:
                    r, g, b = validate_rgb_values(raw_r, raw_g, raw_b)
                except ValueError:
                    continue
                self._sample_labels[sample_id] = label
                self._seen_records.add((sample_id, int(round(r)), int(round(g)), int(round(b)), label))

    def validate_sample_id(self, sample_id: str, label: str, allow_append_same_label: bool = True) -> str:
        """Validate Sample_ID format and prevent conflicting label reuse."""
        cleaned_id = validate_identifier(sample_id, field_name="Sample_ID")
        cleaned_label = label.strip()
        if not cleaned_label:
            raise ValueError("Label cannot be empty")
        if cleaned_id in self._sample_labels:
            existing_label = self._sample_labels[cleaned_id]
            if not allow_append_same_label:
                raise ValueError(f"Duplicate Sample_ID '{cleaned_id}' already exists")
            if existing_label != cleaned_label:
                raise ValueError(
                    f"Sample_ID '{cleaned_id}' is already bound to label '{existing_label}', "
                    f"cannot reuse with '{cleaned_label}'"
                )
        return cleaned_id

    def add_reading(
        self,
        sample_id: str,
        red: float | int,
        green: float | int,
        blue: float | int,
        label: str,
        allow_duplicate_values: bool = False,
    ) -> bool:
        """
        Validate and append a single RGB reading to the experimental CSV.
        Returns True if appended, False if skipped as duplicate.
        """
        cleaned_label = label.strip()
        cleaned_id = self.validate_sample_id(sample_id, cleaned_label)
        r_val, g_val, b_val = validate_rgb_values(red, green, blue)
        r_int, g_int, b_int = int(round(r_val)), int(round(g_val)), int(round(b_val))

        key = (cleaned_id, r_int, g_int, b_int, cleaned_label)
        if not allow_duplicate_values and key in self._seen_records:
            logger.warning("Skipping duplicate reading for Sample_ID=%s (%s,%s,%s)", cleaned_id, r_int, g_int, b_int)
            return False

        with open(self.output_path, mode="a", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow([cleaned_id, r_int, g_int, b_int, cleaned_label])

        self._sample_labels[cleaned_id] = cleaned_label
        self._seen_records.add(key)
        return True

    def add_batch(
        self,
        sample_id: str,
        readings: list[tuple[float | int, float | int, float | int]],
        label: str,
        allow_duplicate_values: bool = True,
    ) -> int:
        """Record a batch of readings belonging to one physical Sample_ID."""
        added = 0
        for r, g, b in readings:
            if self.add_reading(
                sample_id=sample_id,
                red=r,
                green=g,
                blue=b,
                label=label,
                allow_duplicate_values=allow_duplicate_values,
            ):
                added += 1
        return added

    def import_from_database(
        self,
        db: SpectraSafeDatabase,
        sample_id: str,
        label: str,
        limit: int = 50,
    ) -> int:
        """Export recent scans from SQLite into the experimental dataset CSV cleanly."""
        scans = db.get_scans(limit=limit)
        if not scans:
            return 0
        imported = 0
        seen_scan_ids: set[str] = set()
        for scan in reversed(scans):
            sid = str(scan["scan_id"])
            if sid in seen_scan_ids:
                continue
            seen_scan_ids.add(sid)
            if self.add_reading(
                sample_id=sample_id,
                red=scan["red"],
                green=scan["green"],
                blue=scan["blue"],
                label=label,
                allow_duplicate_values=True,
            ):
                imported += 1
        return imported

    def summary(self) -> dict[str, Any]:
        """Return counts of collected rows and unique Sample_ID batches."""
        rows = 0
        with open(self.output_path, mode="r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for _ in reader:
                rows += 1
        return {
            "output_path": str(self.output_path),
            "total_rows": rows,
            "unique_samples": len(self._sample_labels),
            "samples": dict(self._sample_labels),
        }


def run_interactive_cli(output_path: Path | None = None) -> None:
    """Guided CLI session for collecting genuine controlled turmeric reference samples."""
    collector = SpectraSafeDataCollector(output_path=output_path)
    print("\n" + "=" * 65)
    print("      SPECTRASAFE - CONTROLLED DATA COLLECTION TOOL")
    print("=" * 65)
    print(f"Target File : {collector.output_path}")
    print("CSV Schema  : Sample_ID,Red,Green,Blue,Label")
    print("-" * 65)
    print("Controlled Optical Checklist:")
    print(" [1] Light-tight matte-black optical enclosure closed.")
    print(" [2] Fixed 15-20 mm distance from TCS3200 to powder bed (>= 5 mm deep).")
    print(" [3] TCS3200 warmed up for >= 3 minutes (20% scaling: S0=HIGH, S1=LOW).")
    print(" [4] Dish cleaned with 70% IPA and dried thoroughly between samples.")
    print("-" * 65)

    while True:
        print("\nOptions:")
        print("  1. Record manual R G B readings for a new Sample_ID")
        print("  2. Import recent ESP32 scans from SQLite database")
        print("  3. Show collection summary")
        print("  q. Quit")
        choice = input("Select option (1/2/3/q): ").strip().lower()

        if choice in {"q", "quit", "exit"}:
            print(f"Saved dataset at {collector.output_path}")
            break
        elif choice == "3":
            info = collector.summary()
            print(f"Total rows: {info['total_rows']} | Unique Sample_IDs: {info['unique_samples']}")
            continue
        elif choice == "1":
            sample_id = input("Enter unique Sample_ID (e.g., SAFE_01): ").strip()
            label = input("Enter Label (e.g., Safe or Reference_Batch): ").strip()
            if not sample_id or not label:
                print("[ERROR] Sample_ID and Label are required.")
                continue
            print("Enter readings as 'R G B' (type 'done' when finished):")
            while True:
                line = input("  R G B > ").strip()
                if line.lower() == "done":
                    break
                parts = line.split()
                if len(parts) != 3:
                    print("  [!] Enter exactly 3 numbers separated by spaces.")
                    continue
                try:
                    collector.add_reading(
                        sample_id=sample_id,
                        red=float(parts[0]),
                        green=float(parts[1]),
                        blue=float(parts[2]),
                        label=label,
                        allow_duplicate_values=True,
                    )
                    print("  [OK] Recorded.")
                except ValueError as err:
                    print(f"  [ERROR] {err}")
        elif choice == "2":
            sample_id = input("Assign Sample_ID for imported scans (e.g., SAFE_01): ").strip()
            label = input("Assign Label (e.g., Safe): ").strip()
            limit_raw = input("How many recent DB scans to import? [default 20]: ").strip()
            limit = int(limit_raw) if limit_raw.isdigit() else 20
            try:
                db = SpectraSafeDatabase()
                count = collector.import_from_database(db, sample_id=sample_id, label=label, limit=limit)
                print(f"[OK] Imported {count} scan(s) into {collector.output_path}")
            except Exception as err:
                print(f"[ERROR] {err}")
        else:
            print("[!] Invalid choice.")


def main() -> None:
    parser = argparse.ArgumentParser(description="SpectraSafe Controlled Dataset Collector")
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Path to output CSV inside dataset/real/ (default: dataset/real/turmeric_real_dataset.csv)",
    )
    args = parser.parse_args()
    out_path = Path(args.output) if args.output else None
    try:
        run_interactive_cli(output_path=out_path)
    except KeyboardInterrupt:
        print("\nCollection interrupted cleanly.")
        sys.exit(0)


if __name__ == "__main__":
    main()
