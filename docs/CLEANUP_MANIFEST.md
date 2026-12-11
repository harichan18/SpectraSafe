# SpectraSafe — Cleanup Manifest

- **Pre-cleanup backup:** `D:\SpectraSafe_pre_cleanup_backup.zip` (`1,866` files, `1,214,122,593` bytes)
- **Date:** `2026-12-11`

## 1. Files Deleted (Positively Confirmed Unnecessary / Duplicate)

| Item | Type | Size / Verification | Reason |
|---|---|---|---|
| `confusion_matrix.png` | Exact duplicate image | `61,198` bytes; SHA256 `18E49BC8355A22002C911FA896FFFB19EAA3F646798475C159D611F58CEC30EE` | Byte-for-byte duplicate of `results/confusion_matrix.png`; `results/confusion_matrix.png` preserved |
| `LOVABLE.md` | Exact duplicate note | `896` bytes; SHA256 `588C4171B080B8A1678B90975CEBC0E6971933A1A6F58A1B5CD3CD88E5A11C26` | Byte-for-byte duplicate of unused Figma/Lovable `.cursorrules`; copy retained in `archive/review_required/.cursorrules` |
| `.playwright-mcp/` (`59` files) | Runtime verification artifacts | Logs & YAML snapshots | Temporary headless browser verification output |
| `.pytest_cache/` (`5` files) | Pytest cache | Regenerable test cache | Temporary pytest index cache |
| `__pycache__/`, `python/__pycache__/`, `tests/__pycache__/` (`37` files) | Python bytecode cache | Included orphaned `.pyc` for already-removed research files | Automatically regenerable Python bytecode cache |

## 2. Files Moved to `archive/review_required/`

| Source Path | Archive Destination | Reason |
|---|---|---|
| `SpectraSafe/SpectraSafe.ino` (`4,765` bytes) | `archive/review_required/SpectraSafe/SpectraSafe.ino` | Unrelated ESP32 L298N Robot Car + NEO-6M GPS HTTP sketch (not TCS3200/MQTT SpectraSafe firmware); archived rather than deleted to preserve user sketch safely (`archive/` and `**/SpectraSafe.ino` excluded in `.gitignore`) |
| `.cursorrules` (`896` bytes) | `archive/review_required/.cursorrules` | Generic Lovable/Figma React template instructions unused by Flask/Python dashboard |
| `project_summary.txt` (`5,739` bytes) | `archive/review_required/project_summary.txt` | Outdated static directory summary superseded by live repository documentation |

## 3. Preserved Core Components

- **Firmware & Certificates:** `firmware/spectrasafe_mqtt.ino`, `firmware/config.h`, `firmware/config.example.h`, `certificates/emqxsl-ca.crt`
- **Backend (`python/`):** All 17 Python files (`app.py`, `run_system.py`, `mqtt_receiver.py`, `database.py`, `ml_engine.py`, `colour_calibration.py`, `india_spice.py`, `data_collector.py`, `config.py`, `utils.py`, `optical_research.py`, `regional_intelligence.py`, `agriculture_stats.py`, `external_sources.py`, `ingest_mendeley_colourimeter.py`, `ingest_mendeley_multispectral.py`, `__init__.py`)
- **Dashboard (`dashboard/`):** `templates/index.html`, `static/css/styles.css`, `static/js/dashboard.js`
- **ML & Plots:** `train_knn.py`, `analyze_dataset.py`, `collect_dataset_template.py`, `models/*`, `results/*`
- **Datasets:** `dataset/*` (including `dataset/regional/india_states_spice_rgb.csv`) and `data_external/*` (`1,734` files preserved untouched)
- **Database:** `database/spectrasafe.db` (actual ESP32 scan history preserved)
- **Security Config:** `.env`, `.env.example`, `.gitignore`, `requirements.txt`
- **Tests:** `tests/` (`conftest.py` + 10 test modules, `69` automated tests)
