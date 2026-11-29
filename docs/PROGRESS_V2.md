# Implementation Progress V2

## Phase 1 — Fix Check-in
- [x] 2.1 Static trace: compare backend and app payload & write `docs/CHECKIN_TRACE.md`
- [x] 2.2 Suspect list analysis (S1 through S10)
- [x] 2.3 Backend check-in fixes (coords safety, structured errors, audit row persistence)
- [x] 2.4 Smoke script `scripts/smoke_api.sh`
- [x] 2.5 App-side check-in error handling & UI feedback
- [x] 2.6 Phase 1 Quality Gate (`flutter analyze`)

## Phase 2 — Geolocation Field on Mobile Location
- [x] 3.1 Field definition & schema review (`location`, `coordinates_text`, `google_maps_url`, `latitude`, `longitude`)
- [x] 3.2 Server logic (`mobile_location.py` validate, GeoJSON Point/Circle parsing, backfill patch)
- [x] 3.3 Client script (`mobile_location.js`)
- [x] 3.4 Verification & API compatibility
- [x] Phase 2 Quality Gate (`flutter analyze`)

## Phase 3 — Sessions That Stay Alive
- [x] 4.1 Diagnosis of session termination (T1 through T6)
- [x] 4.2 Server fixes (TTL settings, sliding refresh, error codes)
- [x] 4.3 App fixes (silent single-flight refresh, lifecycle observer, definitive error flows)
- [x] Phase 3 Quality Gate (`flutter analyze`, commit `175ca29`, `docs/BACKEND_RUN_STEPS.md`)
- [x] GATE — User approved continuation to Phase 4 and polish

## Phase 4 — DocType Restructure & Simplification
- [x] P4.1 New child tables, `Mobile User Settings`, updated DocTypes with Arabic descriptions
- [x] P4.2 Backend refactor (`access.py`, `checkin.py`, `auth.py`, `notifications/*`, `admin.py`, `purge.py`, `hooks.py`, `tests/*`)
- [x] P4.3 Migration patch `patches/v1_1.py` and `create_default_configuration()` seed
- [x] P4.4 Merged workspace (`Primers Mobile`), permissions, Settings/Device JS buttons, `translations/ar.csv`
- [x] P4.5 Docs (`DOCTYPES_REFERENCE.md`, `ADMIN_ONBOARDING_AR.md`, `api_contract.md`, `BACKEND_RUN_STEPS.md`)
- [x] P4.6 Local verification (`py_compile`, JSON check, Python unit checks — `bench migrate` skipped locally due to host `sites/apps.txt` `dynamic_15primers_desk` outside app scope) & commit

## Phase 5 — Check-in, Login Audit & Flutter Polish
- [x] P5.1 Check-in/location audit (stale GPS re-fetch, accuracy chip, `NO_PROFILE`/`FEATURE_DISABLED`, ARB cleanup)
- [x] P5.2 Login audit (`platform` uppercase, flat response, `SESSION_REVOKED`/`DEVICE_LIMIT`/`NO_PROFILE` mapping, menu routing fix)
- [x] P5.3 Flutter polish (existing motion primitives, themed spinners via `AppLoadingView`, `app_theme.dart` contrast & gradient)
- [x] P5.4 Final Quality Gate (`flutter analyze`), final local commit & Arabic delivery report

## Notes & Conflict Resolutions
- **Arabic field descriptions in DocType JSON:** User requested Arabic help text directly under admin-facing fields in DocType JSONs. This overrides the earlier draft note of English JSON descriptions; field `label` stays English with Arabic translations in `translations/ar.csv`, while `description` in DocType JSON is concise Arabic (<= 90 chars) so admins see it regardless of Desk UI language.
- **`Mobile Doc Config` & `Mobile KPI`:** Verified `api/v1/modules.py` L47/88/92/153 actively queries them, so both DocTypes are kept intact and simply omitted from the Setup workspace shortcuts.

## Dynamic Read-Only DocType & Report Views
- [x] Upgraded `Mobile Doc Config` (DocType & Report toggle, Arabic field descriptions, `mobile_doc_config.js` auto-fill, workspace shortcut)
- [x] Permission-aware `bootstrap.doc_configs`, safe read-only `modules.list_docs`, `modules.get_doc`, and `modules.run_report`
- [x] Flutter `DynamicDocListScreen`, `DynamicDocDetailScreen`, `DynamicReportScreen`, Home section + module filter chips

## Phase 6 — Migrate Patch Fix & Preflight

- [x] P6.1 Audit `v1_1.py`: found `get_single_value` on 2 removed fields (`retention_days_sessions`, `retention_days_checkin_attempts`)
- [x] P6.2 Added `_legacy_single_value()` to read tabSingles via raw SQL (bypasses ORM meta check)
- [x] Added `_safe_set_single()` to guard writes with `meta.has_field()`
- [x] Removed destructive `frappe.delete_doc("DocType", ...)` → replaced with log-only (no DROP TABLE)
- [x] Added `print` progress lines to all 5 migration steps for observability
- [x] P6.3 Built `scripts/preflight.py` (pure stdlib, exit 1 on error): checks patches.txt, imports, ORM fields, module consistency, compileall
- [x] P6.4 Added `primer-preflight` local hook to `.pre-commit-config.yaml`
- [x] P6.5 Added `### Before deploy` section to `README.md`
- [x] P6.6 `python scripts/preflight.py` → PASSED — no errors; `compileall` OK
- [x] P6.7 Local commit

## Phase 7 & 8 — Persistent Login & Auto Location Check-in
- [x] Single-flight `SessionRefresher.shared`, startup `DioClient.configure` + `setDeviceId` in splash, `LoginScreen` mounted guards
- [x] Auto-location in `CheckinScreen.didChangeDependencies`, `deniedForever` dialog -> app settings, timeout -> last-known fallback, accuracy/mock client guard, Arabic error mapping + ARB regen
- [x] Appended Session Expiry Settings to `docs/BACKEND_RUN_STEPS.md`

## Phase 4 (Polish) & Phase 5 (Glass Side Drawer)
- [x] Optimized single logo `assets/branding/primers_logo.png` (320x320 transparent PNG, 166,200 bytes)
- [x] Created `PrimersLoader` (1.1s loop, reduce-motion support, replaces all `CircularProgressIndicator` & `SkeletonList`/`HomeScreen` loaders via `AppLoadingView` & `skeleton_box.dart`)
- [x] Updated `AppTheme` (dark & light WCAG AA logo-derived cyan/green palettes, unified ripple/pressed states, transparent `drawerTheme`) and `AppMotion` (`160–190ms` transitions)
- [x] Added `PrimersGlassDrawer` (`BackdropFilter` blur 14, low-RAM/API<29/reduce-motion solid fallback, project/profile details, search, Home, lazy Modules->DocTypes->Reports tree with `SharedPreferences` cache + refresh + `PrimersLoader` states, Settings, Logout)
