# External Data Compatibility — vs TCS3200 Frequency Counts

> **Conclusion up front: every external measurement type below is
> reference/research only.** None of it is equivalent to SpectraSafe's
> TCS3200 readings, no conversion coefficient between any of it and TCS3200
> frequency counts is defensible from the datasets as they stand, and none of
> it is fed into the TCS3200 screening model (`python/ml_engine.py` is
> untouched by this work). The same stance is encoded at runtime in
> `python/optical_research.py` (`COMPATIBILITY_MATRIX`: every entry has
> `reference_only: true`, `tcs3200_equivalent: false`) and in the API
> disclaimer returned by `/api/external/*`:
> "External research datasets are NOT TCS3200 frequency counts. No conversions
> are applied and existing TCS3200 screening is unchanged. Reference-only."

Counts and schemas in this document are taken from the per-source processed
manifests (`data_external/<slug>/processed/manifest.json`) **at time of
writing** (re-checked 2026-12-10T21:13Z; the multispectral download may be
completed by parallel work, in which case its on-disk counts will have moved
— the "expected" totals from the Mendeley public API do not change).

## What SpectraSafe's TCS3200 actually measures

The TCS3200 is a light-to-frequency converter. For each of three broad
visible channels (red filter, green filter, blue filter, selected via the
S2/S3 pins) the ESP32 measures the period of a square wave whose frequency
is proportional to the irradiance reaching the photodiode array through that
filter, at a fixed 20% frequency scaling. The stored "counts" are therefore
**raw output frequencies (Hz-like pulse counts over a gate window)**, not
radiance, not reflectance, and not CIE colour coordinates. They depend on:

- the illuminant spectrum and intensity in front of the sensor (ambient or
  built-in LED, geometry, distance, aperture),
- the TCS3200's broad, overlapping filter spectral responses and its
  nonlinear frequency-vs-irradiance behaviour,
- supply voltage, temperature, scaling setting, and pulse-measurement window.

SpectraSafe's calibration is explicitly relative only: readings are
normalized against an automatic sensor baseline (default
1773 / 1419 / 1575 counts) — "not laboratory white or CIE XYZ/Lab
calibration" (dashboard calibration view). There is no step anywhere in
SpectraSafe that converts TCS3200 counts to CIE L\*a\*b\*, reflectance, or
sRGB.

## Per measurement type

### 1. HunterLab CIE L\*a\*b\* colourimeter values (`colourimeter_lab`)

- **Actual schema/counts (per manifest at time of writing):**
  `data_external/mendeley_colourimeter/processed/colourimeter_lab/colourimeter_lab.csv`
  — 350 rows × 14 columns (`Sample_ID`, `L*`, `a*`, `b*`, `Target`, plus 9
  provenance/quality columns). Source file: `Hunter_Lab_colorimeter.csv`.
- **What it measures:** CIE lightness/chromaticity coordinates reported by a
  HunterLab colourimeter — a tristimulus colorimeter that integrates the
  sample's reflected light against colour-matching functions under its own
  built-in illuminant/geometry (the file states only the `L* a* b*` headers;
  illuminant/observer/geometry are not restated in the processed file).
- **Illuminant/device dependence:** high. L\*a\*b\* values are only defined
  relative to a specified illuminant (e.g. D65, A) and observer; a different
  instrument or illuminant gives different numbers for the same powder.
- **Why no TCS3200 equivalence:** Lab coordinates are a perceptual
  transform of CIE XYZ tristimulus values. TCS3200 counts are three
  uncalibrated broad-band frequencies with no illuminant control, no white
  calibration, and no XYZ reconstruction path. SpectraSafe's relative
  baseline normalization (raw ÷ baseline) is not CIE colorimetry, so there
  is no Lab ↔ count mapping to fit — any fitted "coefficient" would be an
  artefact of one device, one illuminant, and one sample set.
- **Claimable:** within-dataset differences between the 7 adulteration
  levels in this source (0%, 1%, 2%, 3%, 5%, 7%, 9% w/w wheat flour, n = 50
  each) and joins to the same `Sample_ID`s in the source's other modalities.

### 2. Spectral reflectance 360–780 nm (`spectral_reflectance_360_780`)

- **Actual schema/counts:** `.../processed/spectral_reflectance_360_780/spectral_reflectance_360_780.csv`
  — 350 rows × 54 columns: `Sample_ID`, 43 band columns headed
  360, 370, …, 780, `Target`, plus provenance. Values are reproduced "as
  supplied (scale/unit not stated in file)".
- **What it measures:** wavelength-resolved reflectance of each sample
  across the visible band — a 43-dimensional spectral curve per sample.
- **Illuminant/device dependence:** reflectance is illuminant-independent
  *if* properly measured against a white standard with a calibrated
  spectrophotometer; but the scale/unit and measurement geometry are not
  stated in the source file, so even cross-instrument reuse needs care.
- **Why no TCS3200 equivalence:** 43 narrow reflectance bands cannot be
  mapped onto 3 broad, overlapping, uncalibrated frequency channels. The
  illuminant spectrum of the TCS3200 setup multiplies the reflectance
  before the filters integrate it; that illuminant is uncontrolled and
  unrecorded in SpectraSafe scans. Reconstruction of either quantity from
  the other is not possible, and no paired data exists (see below).
- **Claimable:** band-by-band comparison within this dataset.

### 3. ATR-FTIR wavenumbers (`ftir_atr`)

- **Actual schema/counts:** `.../processed/ftir_atr/ftir_spectra_wide.csv`
  — 350 rows × 2,533 columns: `Sample ID`, 2,522 wavenumber-headed columns
  from 399.47297 to 3996.15644, `Target`, plus provenance. The unit is not
  stated in the file (presumed cm⁻¹, not asserted).
- **What it measures:** mid-infrared absorbance/reflectance spectrum from
  an attenuated-total-reflectance FTIR instrument — i.e. molecular
  vibrational absorption (chemical composition), not visible colour.
- **Illuminant/device dependence:** not an illuminant quantity at all; it
  depends on the ATR crystal, contact pressure, and spectrometer, and it
  probes an entirely different spectral region (mid-IR) from the TCS3200's
  visible filters.
- **Why no TCS3200 equivalence:** there is no physical channel by which an
  IR absorption spectrum converts to visible-band frequency counts. Any
  statistical association would be a dataset-specific correlation via the
  shared adulteration labels, not a measurement equivalence.
- **Claimable:** within-dataset level-separation research on ATR-FTIR
  spectra under the source's own labels.

### 4. EfficientNet-B0 image features (`image_features_efficientnetb0`)

- **Actual schema/counts:** `.../processed/image_features_efficientnetb0/efficientnetb0_features.csv`
  — 350 rows × 1,291 columns: `Sample_ID`, 1,280 `Feature_*` columns,
  `Target`, plus provenance.
- **What it measures:** 1,280-dimensional embeddings produced by feeding
  each source JPG through a pre-trained EfficientNet-B0 network. These are
  opaque learned activations, dimensionless, with no physical unit.
- **Illuminant/device dependence:** total, but unrecoverable — every
  dependence of the source photographs (camera, exposure, white balance,
  lighting) is baked into the embeddings, and the network's training data
  adds a further undocumented layer.
- **Why no TCS3200 equivalence:** embeddings are not measurements of light
  at all; they are function evaluations of a neural network. There is no
  physical or mathematical mapping from a 1,280-d embedding to three TCS3200
  frequencies.
- **Claimable:** counts, shape, and grouping by the source's original
  labels only.

### 5. JPG RGB images (`image_rgb`, mendeley_colourimeter)

- **Actual schema/counts:** `.../processed/image_rgb/image_index.csv` —
  350 rows (one per source JPG, `T{level}S{nn}.JPG`) × 18 columns, an index
  only (filename, sample_id, sha256 prefix, size, pixel dimensions,
  duplicate flags). The dataset description states the images were captured
  "under uniform conditions" at high resolution.
- **What it measures:** camera pixel RGB triples after the camera's sensor,
  demosaicing, exposure, white balance, and JPEG encoding pipeline.
- **Illuminant/device dependence:** severe and mostly undocumented:
  illuminant spectrum, exposure, white-balance gains, and colour profile
  are not stated per image in the processed index.
- **Why no TCS3200 equivalence:** camera RGB is a device-dependent,
  pipeline-processed quantity; it is not CIE Lab and it is not TCS3200
  frequency. Equating pixel RGB (0–255 per channel) with TCS3200 counts
  conflates two unrelated nonlinear pipelines.
- **Claimable:** within-dataset image statistics; labels only from the
  `T{level}S{nn}` filename format documented in the source README (the
  ingestion preserves the verbatim token separately).

### 6. Multispectral JPGs (`multispectral_image`, mendeley_multispectral)

- **Actual schema/counts (per manifest at time of writing):** expected from
  the Mendeley public API — 1,268 files total (1,236 JPG + 32 identical
  `Acquisition_v141.exe` copies) across 124 `folder_id` subfolders.
  On disk at time of writing: 328 files (296 JPG + 32 EXE), i.e. a partial
  download; the processed index therefore has 296 rows × 18 columns
  (`folder_id`, `filename`, `band_suffix` such as `MSI_0`, dimensions,
  sha256, duplicate flags). Live counts are always available from
  `/api/external/optical/multispectral/status` and supersede this snapshot.
- **What it measures:** for each folder, a set of multispectral images
  (`MSI_0.jpg`, `MSI_1.jpg`, …) — but the source states **no band
  wavelengths, no units, and no adulteration labels**.
- **Illuminant/device dependence:** unknown per file: without band
  definitions, illuminant, or camera metadata extracted and asserted, the
  images are uninterpreted pixel arrays.
- **Why no TCS3200 equivalence:** with no stated bands or labels, there is
  nothing to equate or convert. The EXE files are acquisition-software
  copies inventoried as data only — never executed.
- **Claimable:** inventory and completeness only (folder grouping).

### 7. Agriculture statistics (`agriculture_stats`, Dataful sources)

- **Actual schema/counts:** neither Dataful source has been downloaded
  (login/subscription wall; see `docs/INDIA_TURMERIC_INTELLIGENCE.md`), so
  there are **no imported rows**. The read model
  (`python/regional_intelligence.py`) is designed to load processed CSVs
  from `data_external/<slug>/processed/agriculture_stats/` with columns
  fiscal_year, state, district, season, area, production, crop_yield —
  each in its source's own units (`dataful_district`: hectares / tonnes /
  kg per hectare; `dataful_state`: thousand hectares / thousand metric
  tonnes). The two sources are never merged across units.
- **What it measures:** official-style area/production/yield aggregates
  over fiscal years and regions — population-level statistics, not
  measurements of any physical sample.
- **Illuminant/device dependence:** none applicable; the incompatibility
  is categorical, not instrumental.
- **Why no TCS3200 equivalence:** production statistics have no relation
  to sample-level optical readings. They cannot validate, calibrate, or
  contextualize an individual scan beyond background context, and they
  must never be presented as if they measured the sample in hand.
- **Claimable:** production context only, when (and if) a source is
  actually imported under its licence.

## What a defensible calibration would require

A conversion between any external quantity above and TCS3200 counts would
only be defensible with a **paired calibration dataset**:

1. The **same physical samples** measured on **both** devices (e.g. the
   HunterLab colourimeter *and* the SpectraSafe TCS3200 rig), with sample
   identity preserved across instruments.
2. **Controlled, recorded illumination** for the TCS3200 side (measured
   illuminant spectrum/intensity, fixed geometry/distance, white and dark
   references, repeat readings), and the colourimeter's
   illuminant/observer/geometry recorded for the other side.
3. The TCS3200's scaling/window settings and raw frequencies recorded per
   repeat, with temperature/supply noted.
4. A pre-registered mapping fitted on a training subset and reported with
   residuals on held-out samples — per-device, per-illuminant, with the
   sample matrix (powder, packing, presentation) held constant.

No such paired dataset exists in this project: the external datasets were
measured on other instruments, under other illuminants, on other physical
samples. Fitting any coefficient across unpaired datasets would manufacture
precision that the data do not contain. This is why the APIs expose these
datasets as reference-only statistics with `tcs3200_equivalent: false` and
no conversion endpoints.

## Explicit non-claims

- **No synthetic-dye training from wheat-flour labels.** The colourimeter
  source's labels (0–9% w/w) quantify **wheat-flour** adulteration of
  turmeric powder, prepared under controlled lab conditions. Those labels
  must not be used to train or claim detection of synthetic dyes (or any
  other adulterant), and wheat-flour percentage must not be reported as a
  SpectraSafe TCS3200 output.
- **No origin identification.** Agriculture statistics (and optical
  datasets) support no claim that a given sample, scan, or batch comes
  from any particular state, district, or region. Production context is
  background only.
- **No sample-count inflation.** The colourimeter source has **350 distinct
  samples**, each measured in 5 modalities (350 rows per modality). Modalities
  are not additional samples; counts are always reported per modality (and,
  where a single distinct count is needed, as 350 distinct samples).

## Bottom line

Reference/research only — for within-dataset comparison, provenance-aware
exploration, and honest "what else exists" context next to the live TCS3200
screening. SpectraSafe's screening behaviour, model, and calibration are
unchanged by any of the above.
