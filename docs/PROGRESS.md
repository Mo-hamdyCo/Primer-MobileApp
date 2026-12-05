# Primers Mobile v3 Upgrade Progress

## Baseline Inventory (`pre-update-v3`)
- **DocTypes (18):** `Primers Mobile Settings`, `Mobile Access Profile` (+children `Mobile Profile Assignment`, `Mobile Profile Feature`, `Mobile Profile Location`), `Mobile Feature`, `Mobile Location`, `Mobile Doc Config`, `Mobile Device`, `Mobile Checkin Attempt`, `Mobile Notification`, `Mobile Notification Category`, `Mobile Push Log`, `Mobile User Settings` (+child `Mobile User Category Pref`), `Mobile Approval Source`, `Mobile KPI`, `Mobile Temporary Upload`, `Mobile Idempotency Record`.
- **API v1 Modules:** `public` (`handshake`), `auth` (`issue_session`, `refresh`, `logout`), `app` (`get_config_version`, `bootstrap`, `upload_file`), `device`, `notifications`, `hr` (home/checkin/attendance/holidays/leave/payslips), `approvals`, `modules` (`get_kpis`, `list_docs`, `get_doc`, `run_report`, `search_items`, `item_stock`), `admin`.

## Log
- **Phase 1:** Tagged `pre-update-v3` on both repos; added `docs/API_CONTRACT.md`, `test_regression_v3.py`, and standalone `test_unit_regression.py`. Decision: keep `test_unit_*.py` runnable without bench alongside `FrappeTestCase` suites. Next: Phase 2 DocType simplification.
- **Phase 2:** Organized `Primers Mobile Settings` into 7 HTML-helped tabs, added `Mobile Access Profile` feature checkboxes + category/doc_config selectors, added `Mobile Log` + child tables, bumped refresh grace to 300s, deprecated legacy log DocTypes read-only, added idempotent `v1_2_simplify_v3` + `docs/ADMIN_GUIDE.md`. Next: Phase 3 scale & caching.
