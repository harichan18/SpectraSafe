# Source — mendeley_multispectral

- **Title:** Multispectral Images of Adulterated Turmeric Powder [Calibration Data]
- **Source URL:** https://data.mendeley.com/datasets/b7cwddkcjm/3
- **DOI:** 10.17632/b7cwddkcjm.3
- **Licence:** CC0 1.0 — "CC0 1.0 - Public Domain Dedication (http://creativecommons.org/publicdomain/zero/1.0/): You can copy, modify, distribute and perform the work, even for commercial purposes, all without asking permission."
- **Attribution required:** No (CC0), though citation of the DOI above is appreciated.
- **Downloaded:** true, completed 2026-12-11 — all **1,268 files** from the public API list are on disk in `raw/` (1,236 JPG multispectral images + 32 identical `Acquisition_v141.exe` copies across 124 folders). Download report: `complete_download_report.json` (940 downloaded, 328 already correct, 0 failed). The EXE copies are inert data files, hash-verified and **never executed**.
- **Imported (processed row counts):** `multispectral_image/multispectral_index.csv` — **1,236 rows** (one per JPG; manifest `completeness: complete`). Distinct records indexed: 1,236 images.
- **Re-run ingestion:** `.venv\Scripts\python.exe -m python.ingest_mendeley_multispectral` (idempotent no-op when inputs hash-match). Re-run download completion only if files go missing: `.venv\Scripts\python.exe -I data_external\mendeley_multispectral\complete_download.py`.
- **Compatibility:** Reference/research only. Multispectral JPG pixel values are NOT TCS3200 frequency counts; no conversions are applied. See `docs/EXTERNAL_DATA_COMPATIBILITY.md`.
- **Note:** `source_registry.json` status was updated to `available` after download completion; the live `/api/external/optical/multispectral/status` endpoint remains the authoritative completeness source.
