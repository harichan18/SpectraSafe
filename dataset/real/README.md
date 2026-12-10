# SpectraSafe - Real Experimental Dataset Storage

This directory (`dataset/real/`) stores **genuine experimental sensor readings** collected under controlled conditions using the SpectraSafe optical chamber and TCS3200 + ESP32 hardware.

## Recommended CSV Schema (Phase 9 Standard)

`python/data_collector.py` writes new experimental datasets using the canonical column schema:

```csv
Sample_ID,Red,Green,Blue,Label
```

*(Optional trailing metadata columns such as `Device_ID`, `Scan_ID`, `Timestamp`, or `Notes` may be included.)*

### Backward Compatibility with Existing Demo Datasets
- Existing baseline files (`dataset/safe.csv`, `dataset/adulterated_demo.csv`) use `R,G,B,Label` and are preserved unmodified.
- `train_knn.py` and `python/data_collector.py` accept both `R,G,B` and `Red,Green,Blue` column naming automatically.

### Column Descriptions
- **`Sample_ID`**: Unique identifier for each physical specimen preparation (e.g., `SAFE_01`, `REF_SAMPLE_01`).
- **`Red` (`R`)**: Numeric TCS3200 frequency count for the Red filter (`S2=LOW, S3=LOW`).
- **`Green` (`G`)**: Numeric TCS3200 frequency count for the Green filter (`S2=HIGH, S3=HIGH`).
- **`Blue` (`B`)**: Numeric TCS3200 frequency count for the Blue filter (`S2=LOW, S3=HIGH`).
- **`Label`**: Sample classification label (e.g., `Safe`, `Reference_Pure`, or `Test_Batch`).

## Why `Sample_ID` is Mandatory
Repeated readings captured from the **same physical sample dish** are strongly correlated. To avoid data leakage and accurately measure generalization to unseen turmeric batches, `train_knn.py` automatically uses **Group-Based Splitting (`GroupShuffleSplit`)** on `Sample_ID` whenever `Sample_ID` is present.

## Controlled Collection Procedure
Refer to [REAL_DATA_COLLECTION_PROTOCOL.md](../../REAL_DATA_COLLECTION_PROTOCOL.md) and [ML_VALIDATION.md](../../docs/ML_VALIDATION.md) for safe optical chamber stabilization, cleaning, and sample-logging procedures.
