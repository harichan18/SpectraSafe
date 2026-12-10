# India Turmeric Intelligence — Source Record

This document records, per external source: identification, licence
(verbatim), download evidence, imported counts per measurement type,
blockers, API endpoints, attribution requirements, and how to re-run
ingestion. Counts are **per manifest/registry at time of writing**
(re-checked 2026-12-10T21:13Z against
`data_external/<slug>/source_registry.json` and
`data_external/<slug>/processed/manifest.json`); the multispectral
download may be completed by parallel work, which will update its
manifest and the live status endpoint —
`/api/external/optical/multispectral/status` is authoritative for live
counts. Note: no `SOURCE.md` exists in any slug directory at time of
writing; provenance lives in each `source_registry.json`, each processed
`manifest.json`, and `python/external_sources.py` (`DISCOVERY_SOURCES`,
used as fallback when a registry file is absent).

SpectraSafe remains an experimental screening project
("Experimental screening only — not laboratory validated."). External
datasets are reference/research only and are never TCS3200-equivalent;
see `docs/EXTERNAL_DATA_COMPATIBILITY.md`.

## 1. mendeley_colourimeter

- **Title:** Multimodal Dataset for Turmeric Adulteration Detection Using Imaging, ATR-FTIR Spectroscopy, and Color Measurements
- **URL:** https://data.mendeley.com/datasets/cb5kbt7bgv/1
- **DOI:** 10.17632/cb5kbt7bgv.2
- **Licence (verbatim):** CC BY 4.0 — "CC BY 4.0 - Creative Commons Attribution 4.0 International (http://creativecommons.org/licenses/by/4.0): You can share, copy and modify this dataset so long as you give appropriate credit, provide a link to the CC BY license, and indicate if changes were made, but you may not do so in a way that suggests the rights holder has endorsed you or your use of the dataset."
- **Downloaded?** Yes. Evidence at time of writing: `raw/` holds 354 files
  totalling 1,157,072,917 bytes (3 CSVs, 1 README.docx, 350 JPGs);
  `source_registry.json` records `downloaded: true`, `status: available`,
  `raw_file_count_expected: 354`; processed manifest completeness:
  `complete` (generated 2026-12-10T20:59:37Z by
  `python.ingest_mendeley_colourimeter`).
- **Imported counts per measurement type** (processed manifest
  `row_counts`, identical in the processed CSVs): 350 rows each for
  `colourimeter_lab`, `spectral_reflectance_360_780`, `ftir_atr`,
  `image_features_efficientnetb0`, and `image_rgb`.
  **These are the same 350 distinct samples measured five ways — not
  1,750 samples.** Labels describe wheat-flour adulteration at
  0%, 1%, 2%, 3%, 5%, 7%, 9% w/w (n = 50 per level); no synthetic-dye or
  origin claims are made from them.
- **Blockers:** none.
- **Attribution requirements:** CC BY 4.0 — give appropriate credit to the
  dataset creators (see the DOI landing page), link
  http://creativecommons.org/licenses/by/4.0, indicate changes (the
  processed CSVs add provenance/quality columns), and do not suggest
  endorsement. The `source_url`, `source_doi`, and `licence` columns are
  carried on every processed row to keep attribution attached.
- **Re-run ingestion:**
  `python -m python.ingest_mendeley_colourimeter`
  (defaults: `--raw-dir data_external/mendeley_colourimeter/raw`,
  `--processed-dir data_external/mendeley_colourimeter/processed`;
  `--force` regenerates; ingestion is idempotent and never writes `raw/`).

## 2. mendeley_multispectral

- **Title:** Multispectral Images of Adulterated Turmeric Powder [Calibration Data]
- **URL:** https://data.mendeley.com/datasets/b7cwddkcjm/3
- **DOI:** 10.17632/b7cwddkcjm.3
- **Licence (verbatim):** CC0 1.0 — "CC0 1.0 - Public Domain Dedication (http://creativecommons.org/publicdomain/zero/1.0/): You can copy, modify, distribute and perform the work, even for commercial purposes, all without asking permission."
- **Downloaded?** Partially. Evidence at time of writing: the Mendeley
  public API expects 1,268 files (1,236 JPG + 32 identical
  `Acquisition_v141.exe` copies) across 124 `folder_id` subfolders;
  `raw/` holds 328 files totalling 13,205,926 bytes (296 JPG + 32 EXE).
  Registry: `downloaded: true`, `status: incomplete`,
  `raw_file_count_expected: 1268`. Processed manifest completeness:
  `partial` (generated 2026-12-10T20:57:55Z).
- **Imported counts per measurement type:** `multispectral_image` — 296
  rows in the processed index at time of writing (one per JPG on disk;
  the 32 EXE copies are inventory-only: never executed, never in
  processed rows). No labels, band wavelengths, or units are stated in
  the source; none are inferred.
- **Blockers:** "Partial download: on-disk files do not yet match the
  public API expectation (see multispectral status endpoint for live
  counts)." Completing the download requires a browser User-Agent +
  Referer (plain curl receives Cloudflare 403) against
  `https://data.mendeley.com/public-files/datasets/<dsid>/files/<file_id>/file_downloaded`
  with ids from `data_external/mendeley_multispectral/public_api.json`.
  This document does not assert completion; check
  `/api/external/optical/multispectral/status`.
- **Attribution requirements:** CC0 1.0 — no permission or attribution is
  legally required; a courtesy citation of the DOI is still recorded in
  provenance columns.
- **Re-run ingestion:**
  `python -m python.ingest_mendeley_multispectral`
  (defaults: `--raw data_external/mendeley_multispectral/raw`,
  `--processed data_external/mendeley_multispectral/processed`,
  `--public-api` defaults to `<raw>/../public_api.json` if present;
  idempotent — a second run with unchanged inputs is a no-op).

## 3. dataful_district

- **Title:** Year, State, District and Season wise Area, Production and Yield Statistics for Turmeric
- **URL:** https://dataful.in/datasets/21156/
- **DOI:** none (registry `doi: null`)
- **Licence (verbatim):** Custom license — "Custom license (https://dataful.in/terms-and-conditions); dataset licence field is empty - licence unclear - local research only."
- **Downloaded?** No. Evidence at time of writing: `raw/` holds 0 files
  (0 bytes), there is no `processed/manifest.json`, and the registry
  records `downloaded: false`, `status: unavailable`.
- **Imported counts per measurement type:** `agriculture_stats` — 0 rows
  (no processed CSVs under `processed/agriculture_stats/`). Discovery
  metadata claimed 7,298 rows for dataset 21156; that claim was **not**
  downloaded or ingested and is not reported as data anywhere.
- **Blockers:** "Login/subscription required: download requires sign-in and an active plan; no data file retrieved. Landing-page preview rows were not ingested."
  (A metadata-API retry via
  `https://mande-server.dataful.in/public/datasets/<id>` distribution
  `contentUrls` with a browser User-Agent is the recorded next step
  before declaring this permanently blocked; landing-page preview rows
  must never be ingested as data.)
- **Attribution requirements:** licence unclear / custom terms at
  https://dataful.in/terms-and-conditions — local research only; do not
  redistribute. If ever imported, credit Dataful (Factly) and the
  underlying source as stated in its metadata, keep the licence text
  attached, and honour the terms in force at download time.
- **How data would be ingested (when legitimately obtained):** place the
  downloaded file under `raw/`, produce normalized CSV(s) under
  `data_external/dataful_district/processed/agriculture_stats/` with the
  columns `python/regional_intelligence.py` reads (fiscal_year, state,
  district, season, area, production, crop_yield), and update
  `source_registry.json` status/downloaded. Units for this source: area
  in Hectares, production in Tonnes, crop_yield in kg per Hectare —
  never merged with `dataful_state` units.

## 4. dataful_state

- **Title:** Year and State wise Area and Production of Turmeric
- **URL:** https://dataful.in/datasets/21319/
- **DOI:** none (registry `doi: null`)
- **Licence (verbatim):** Custom license — "Custom license (https://dataful.in/terms-and-conditions); dataset licence field is empty - licence unclear - local research only."
- **Downloaded?** No. Evidence at time of writing: `raw/` holds 0 files
  (0 bytes), there is no `processed/manifest.json`, and the registry
  records `downloaded: false`, `status: unavailable`. (The discovery
  probe metadata at `dataful_state/probe_api/21319_metadata.json`
  describes temporal coverage 2011-12 to 2025-26 and units
  "production in thousand metric tonnes, area in thousand hectares";
  it is metadata only, not data.)
- **Imported counts per measurement type:** `agriculture_stats` — 0 rows.
  Discovery metadata claimed 445 rows for dataset 21319; that claim was
  **not** downloaded or ingested and is not reported as data anywhere.
- **Blockers:** "Login/subscription required: download endpoint returns HTTP 401 \"Access credentials are invalid\"; no data file retrieved."
  (Same recorded retry path as `dataful_district`: metadata API
  `https://mande-server.dataful.in/public/datasets/21319` distribution
  `contentUrls` with a browser User-Agent, before declaring blocked.)
- **Attribution requirements:** as for `dataful_district` — custom
  licence, local research only, no redistribution; credit Dataful
  (Factly) and the underlying Department of Agriculture and Farmers
  Welfare source (per its metadata `source_link`) if ever imported.
- **How data would be ingested:** as for `dataful_district`, under
  `data_external/dataful_state/processed/agriculture_stats/`. Units for
  this source: area in thousand hectares, production in thousand metric
  tonnes (no crop_yield) — never merged with `dataful_district` units.

## API endpoints

All endpoints are read-only and defined in `python/app.py`. Regional
(honest-empty while a Dataful source is unimported: `available: false`
with the registry blocker and empty rows):

- `GET /api/regional/meta`
- `GET /api/regional/states` (params: `source`, `fiscal_year`)
- `GET /api/regional/districts` (params: `state`, `source`, `fiscal_year`, `season`)
- `GET /api/regional/production` (params: `source`, `state`, `district`, `fiscal_year`, `season`, `limit`, `offset`)

External research datasets:

- `GET /api/external/sources`
- `GET /api/external/sources/<slug>`
- `GET /api/external/optical/stats` (params: `source`, `measurement_type`)
- `GET /api/external/optical/levels` (params: `source`, `measurement_type`)
- `GET /api/external/optical/samples` (params: `source`, `measurement_type`, `level`, `sample_id`, `columns`, `limit`, `offset`)
- `GET /api/external/optical/images` (params: `source`, `level`, `band`, `limit`, `offset`)
- `GET /api/external/optical/multispectral/status`
- `GET /api/external/agriculture/states` (params: `source`, `fiscal_year`)
- `GET /api/external/agriculture/districts` (params: `state`, `source`, `fiscal_year`, `season`)
- `GET /api/external/agriculture/summary` (params: `source`, `group_by` = `state` | `fiscal_year`)

Live hardware remains on the pre-existing endpoint `GET /api/latest-scan`;
the India dashboard tab's live panel uses only that endpoint. No endpoint
exposes credentials, and no endpoint performs optical conversion or
training.

## Map omission rationale

The India view deliberately has **no map**. No licensed state/district
boundary GeoJSON was obtained during this work, and geography must never
be invented: drawing approximate boundaries, placing pins, or shading
regions from memory would fabricate spatial data and could misattribute
production to places it did not come from. Regional data is therefore
presented as filterable lists and charts keyed by the state's/district's
name exactly as stated in the source. If a properly licensed boundary
dataset (with documented licence and vintage) is obtained later, a map
can be added then — keyed by name joins, with unmatched names shown
honestly as unmatched.

## Re-running ingestion (summary)

```powershell
# Colourimeter (complete; idempotent; raw/ is read-only for ingestion)
python -m python.ingest_mendeley_colourimeter

# Multispectral (resume the download first; EXE copies stay inert)
python -m python.ingest_mendeley_multispectral

# Dataful sources: no downloader/ingester exists yet because no data file
# has been legitimately obtained. Do not ingest landing-page previews.
# Once a file is obtained under its licence, normalize it into
# data_external/<slug>/processed/agriculture_stats/*.csv (see §3/§4) and
# update that slug's source_registry.json.
```

After any re-ingestion, verify via `/api/external/sources`,
`/api/external/optical/stats`, `/api/regional/meta`, and
`/api/external/optical/multispectral/status` rather than trusting this
snapshot.
