# Source — mendeley_colourimeter

- **Title:** Multimodal Dataset for Turmeric Adulteration Detection Using Imaging, ATR-FTIR Spectroscopy, and Color Measurements
- **Source URL:** https://data.mendeley.com/datasets/cb5kbt7bgv/1
- **DOI:** 10.17632/cb5kbt7bgv.2 (current version 2 files retrieved via the Mendeley public API; the landing page version 1 shows DOI 10.17632/cb5kbt7bgv.1)
- **Licence:** CC BY 4.0 — "CC BY 4.0 - Creative Commons Attribution 4.0 International (http://creativecommons.org/licenses/by/4.0): You can share, copy and modify this dataset so long as you give appropriate credit, provide a link to the CC BY license, and indicate if changes were made, but you may not do so in a way that suggests the rights holder has endorsed you or your use of the dataset."
- **Attribution required:** Yes (CC BY 4.0). Cite the dataset title + DOI above in any publication or derivative work.
- **Downloaded:** true — 354 raw files in `raw/` (350 JPG images + `Hunter_Lab_colorimeter.csv` + `FTIR_Data.csv` + `EfficientNetB0_Image_Features.csv` + `README.docx`), ~1.1 GB. Per-file SHA-256 manifest: `manifest.json`; processed manifest: `processed/manifest.json`.
- **Imported (processed row counts):** 350 rows per modality — `colourimeter_lab` 350, `spectral_reflectance_360_780` 350, `ftir_atr` 350, `image_features_efficientnetb0` 350, `image_rgb` 350 (image index). **350 distinct samples** (shared across modalities; modality rows sum to 1750 and are reported separately as `total_modality_rows`).
- **Original labels (preserved verbatim):** adulteration levels `0% 1% 2% 3% 5% 7% 9%` % w/w wheat-flour in turmeric, 50 samples per level. These are wheat-flour labels only — never used for synthetic-dye detection claims.
- **Re-run ingestion:** `.venv\Scripts\python.exe -m python.ingest_mendeley_colourimeter` (idempotent; manifest hash check makes re-runs no-ops).
- **Compatibility:** Reference/research only. CIE L*a*b*, spectral reflectance, FTIR, image features and JPG RGB are NOT TCS3200 frequency counts; no conversions are applied. See `docs/EXTERNAL_DATA_COMPATIBILITY.md`.
