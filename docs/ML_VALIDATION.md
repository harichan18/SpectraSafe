# SpectraSafe — Machine Learning Validation & Scientific Limitations

## 1. Scientific Integrity Statement

**SpectraSafe is an experimental optical color-screening prototype. It is NOT laboratory-validated and MUST NOT be used for food safety certification or regulatory compliance.**

Every prediction emitted by the ML engine, stored in SQLite, published via MQTT, and rendered on the dashboard explicitly carries:
- Classification framing: **`Experimental model prediction`**
- Validation flag: **`NOT_LAB_VALIDATED`**
- Dashboard notice: **`Experimental screening only — not laboratory validated.`**

---

## 2. Current Training Datasets & Known Limitations

The baseline pipeline reuses `train_knn.py`, `dataset/safe.csv`, and `dataset/adulterated_demo.csv`:

| File | Rows | Features | Label | Origin & Scientific Meaning |
|---|---|---|---|---|
| `dataset/safe.csv` | 100 | `R, G, B` (`R: 1042–1044`, `G: 794–796`, `B: 846–847`) | `Safe` | Genuine TCS3200 readings from a pure turmeric bench setup |
| `dataset/adulterated_demo.csv` | 98 | `R, G, B` (`R: 804–805`, `G: 616–618`, `B: 696–699`) | `Adulterated` | Readings from a second bench test setup used strictly as a **demonstration class** |

### Why Demo Accuracy Cannot Be Claimed as Real Adulteration Accuracy
1. **Unverified Second Class**: `adulterated_demo.csv` does **not** represent chemically confirmed adulterated turmeric samples.
2. **Low Intra-Class Variance**: Both files were captured sequentially on static bench setups ($\sigma < 1.0$ count per channel), creating two tight isolated clusters separated by ~240 Red counts. Any simple classifier achieves 100% on the stratified demo split, which verifies **software pipeline correctness**, not analytical chemistry performance.
3. **No Batch Independence in Demo CSVs**: `safe.csv` and `adulterated_demo.csv` lack `Sample_ID`. Real generalization requires multiple independent physical sample preparations split via `GroupShuffleSplit` on `Sample_ID`.
4. **Illumination & Geometry Sensitivity**: TCS3200 readings depend heavily on sensor-to-powder distance, LED warm-up, enclosure light leakage, powder packing density, and ambient temperature.

---

## 3. Preprocessing & Model Architecture

`train_knn.py` builds a leakage-free pipeline:
1. **Split First**:
   - If `Sample_ID` is present: `GroupShuffleSplit(test_size=0.2, random_state=42)` keeps all readings from any physical dish strictly in train or test.
   - Otherwise (demo mode): stratified `train_test_split(test_size=0.2, random_state=42, stratify=y)`.
2. **Standardization (`StandardScaler`)**: Fitted **only** on `X_train`, transforming `[R, G, B]` via $z = (x - \mu) / \sigma$ so all three spectral channels contribute equally to Euclidean distance.
3. **Classifier (`KNeighborsClassifier`)**: `n_neighbors=5`, `metric="euclidean"`, uniform weights.
4. **Artifact Serialization**: Saves `models/spectrasafe_knn.joblib` and `models/model_metadata.json` containing the fitted `StandardScaler`, fitted `KNeighborsClassifier`, training feature statistics, and OOD thresholds. Inference (`python/ml_engine.py`) loads this bundle once and never retrains per scan.

---

## 4. Confidence Policy

`KNeighborsClassifier.predict_proba()` outputs the proportion of the $k=5$ nearest neighbors voting for a class. That vote fraction is **not** a calibrated chemical probability, especially when trained on two isolated demonstration clusters.

- **In Demo Mode (`has_sample_id = False`)**: `confidence` is explicitly set to `null` (`None`) so the API, MQTT payload, and dashboard never display a misleading `"100% confident"` safety claim. The raw neighbor vote proportion is retained separately under `neighbor_vote_ratio` for engineering diagnostics only.
- **In Out-of-Distribution Cases**: `confidence` is always `null` (`None`).
- **With Real Multi-Sample Data (`has_sample_id = True`)**: `confidence` may report the local KNN neighbor agreement ratio only for in-distribution readings, still tagged `NOT_LAB_VALIDATED` unless independent chemical verification metadata is explicitly recorded.

---

## 5. Out-of-Distribution (OOD) Detection

Because KNN always assigns every point in $\mathbb{R}^3$ to its nearest training cluster regardless of distance, feeding uncalibrated readings (e.g., `(1795, 1429, 1582)` under brighter lighting or a different sensor distance) into raw `knn.predict()` would silently force an invalid classification.

`python/ml_engine.py` evaluates three checks before accepting a prediction:
1. **Sensor Validity**: Finite values with `1 <= R, G, B <= 500000`.
2. **Standardized Feature Envelope (`max_abs_z`)**: Computes $z_i = (x_i - \mu_i) / \sigma_i$ using the training `StandardScaler`. If $\max(|z_R|, |z_G|, |z_B|) > 3.0$, the sample lies far outside the training feature spread.
3. **Scaled Nearest-Neighbor Distance (`nearest_distance`)**: Computes Euclidean distance in standardized space from the sample to the nearest training sample in `X_train_scaled`. If `nearest_distance > ood_distance_threshold` (default `max(1.5, 3 * train_p99_1nn_distance)`), the reading does not belong to any known reference cluster.

If either OOD check triggers, the engine returns:
- `prediction`: `"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"`
- `predicted_label`: `null`
- `in_distribution`: `false`
- `confidence`: `null`
- `validation_status`: `"NOT_LAB_VALIDATED"`

---

## 6. Controlled Genuine Sample Collection Procedure

To transition SpectraSafe from demonstration mode to a validated research dataset using `python/data_collector.py`:

1. **Optical Enclosure Setup**:
   - Mount the TCS3200 facing vertically downward inside a matte-black, light-tight enclosure with fixed **15–20 mm** sensor-to-surface spacing.
   - Ensure only the TCS3200 onboard white LEDs illuminate the sample.
2. **Hardware Stabilization**:
   - Power the ESP32 and TCS3200 for **3–5 minutes** prior to logging so LED intensity and sensor temperature stabilize.
   - Keep frequency scaling locked at **20%** (`S0=HIGH, S1=LOW`) and the firmware 10-sample averaging method unchanged.
3. **Sample Handling & Preparation**:
   - Collect pure turmeric reference samples across multiple independent commercial/agricultural batches (`SAFE_01`, `SAFE_02`, ...), plus certified/pre-labeled reference test batches obtained through safe laboratory supply channels.
   - Fill clean glass or matte dishes to at least **5 mm** depth and level gently without uneven compression.
   - Wait **3–5 seconds** after closing the enclosure before scanning.
   - Clean dishes thoroughly with 70% isopropyl alcohol and dry completely between independent samples.
4. **Recording & Retraining**:
   - Record **20–30 readings per physical `Sample_ID`** using `python python/data_collector.py` into `dataset/real/turmeric_real_dataset.csv` (`Sample_ID,Red,Green,Blue,Label`).
   - Retrain with `python train_knn.py --data dataset/real/turmeric_real_dataset.csv` to enforce `GroupShuffleSplit` evaluation on `Sample_ID`.
