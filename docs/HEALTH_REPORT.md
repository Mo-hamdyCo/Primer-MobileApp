# Primers Mobile — Health, ERPNext Safety & Global Search Audit Report

---

## 1. Symptoms & Root Causes Summary

| Symptom | Root Cause Found (Evidence) | `primer_mobile` Suspect? | Resolution Implemented |
|---|---|---|---|
| **S1:** `Page mobile-log not found` / DocTypes failing to open | 1) **18 DocType directories** (including `mobile_log`, `primers_mobile_settings`, `mobile_device`, `mobile_access_profile`, `mobile_notification`, `mobile_doc_config`, etc.) were missing `__init__.py`.<br>2) Legacy DBs may retain stale duplicate Workspace (`Mobile Primers`) or plural targets (`Mobile Logs` / `mobile-logs`).<br>3) Several DocTypes lacked aligned Task 2 Desk permissions or had conflicting `read_only`/`in_create` flags (`Mobile Notification`, `Mobile Approval Source`, `Mobile Mission`). | **Yes** | Created all 18 `__init__.py` files, aligned all 20 top-level DocType JSON permissions/flags, added idempotent patch `primer_mobile.patches.v1_9_health_cleanup` (`patches.txt`), and kept `frappe.re_route` plural redirects in `primer_mobile/public/js/primer_mobile.js:3-25`. |
| **S2:** Global Search (AwesomeBar) fails in browser (`frappe.boot.marketplace_apps` undefined) | Core `frappe/boot.py:121` assigns `bootinfo.marketplace_apps = get_marketplace_apps()` near the end of `get_bootinfo()`. `primer_mobile` has **0** `boot_session`, `extend_bootinfo`, `before_request`, `after_request`, or `override_whitelisted_methods` hooks and **0** references to `bootinfo`, `frappe.boot`, or `marketplace_apps`. | **No (Confirmed innocent)** | Built Section E in `primer_mobile/health/doctor.py` to inspect `get_marketplace_apps()`, Redis `"frappe_marketplace_apps"`, `frappe.__version__`, and live `get_bootinfo()` on the cloud server. |
| **S3:** Proof of zero ERPNext side effects | `core/auth.py:64` previously threw HTTP `403` when any non-mobile request carried an `Authorization: Bearer` header (e.g. OAuth2 ERPNext integrations). Also `handlers.py` on `"*"` needed explicit `in_migrate`/`in_install`/`in_import`/`in_patch`/`in_test` + app-disabled short-circuits. | **Fixed proactively** | Fixed `core/auth.py:63-66` so non-mobile paths return immediately (`return`) untouched; added `_should_skip_hook()` to every handler in `handlers.py` + install/migrate guards in `config.py`, `deductions.py`, `checkin_hooks.py`. |

---

## 2. Task 2 & Task 3 — DocType Permissions, Flags, Global Search & Dead Routes

### 2.1 DocType Package & Metadata Audit
- Added missing `__init__.py` in all 18 DocType packages (`mobile_access_profile`, `mobile_approval_source`, `mobile_checkin_attempt`, `mobile_device`, `mobile_doc_config`, `mobile_feature`, `mobile_idempotency_record`, `mobile_kpi`, `mobile_log`, `mobile_notification`, `mobile_notification_category`, `mobile_profile_category`, `mobile_profile_doc_config`, `mobile_push_log`, `mobile_settings_category`, `mobile_settings_profile_rule`, `mobile_temporary_upload`, `primers_mobile_settings`).
- Verified all 29 DocTypes in `primer_mobile_app/doctype/`:
  - Folder name == JSON stem == controller `.py` filename.
  - Valid `module: "Primer Mobile App"`.
  - Every `Link`, `Table`, and `Table MultiSelect` `options` resolves to a valid DocType (and all Table targets are `istable = 1`).
  - Zero `in_global_search = 1` flags remain on technical DocTypes (`Mobile Push Log`, `Mobile Idempotency Record`, `Mobile Temporary Upload`, `Mobile Checkin Attempt`, `Mobile Log`) or token/hash fields (`Mobile Device`).

### 2.2 Standardized Permission Matrix (`primer_mobile_app/doctype/*.json`)
- **Settings (Single)** (`Primers Mobile Settings`, `Attendance Deduction Settings`):
  - `System Manager`: `create, read, write` · `Mobile Admin`: `read, write` · `HR Manager`: `read`.
- **Config** (`Mobile Access Profile`, `Mobile Location`, `Mobile Feature`, `Mobile Approval Source`, `Mobile Notification Category`, `Mobile Announcement`, `Mobile Mission`, `Mobile Mission Type`, `Mobile Doc Config`, `Mobile User Settings`):
  - `System Manager` & `Mobile Admin`: `create, read, write, delete, report, export, print, email, share`.
  - `HR Manager`: `create, read, write, report, export`.
  - Removed `Employee` / `All` Desk permissions from `Mobile Mission` and `Employee` from `Mobile Mission Type` so employees cannot read others' records in Desk (mobile API executes server-side with user scoping).
  - Cleared stale `read_only=1, in_create=1` from `Mobile Approval Source`.
- **Device** (`Mobile Device`):
  - `System Manager` & `Mobile Admin`: full (`create, read, write, delete, report, export, print, email, share`) · `HR Manager`: `read, write, report`.
- **Logs** (`Mobile Log`, `Mobile Checkin Attempt`, `Mobile Push Log`, `Mobile Notification`):
  - `read_only: 1`, `in_create: 1` · `System Manager`: `read, report, export, delete` · `Mobile Admin`: `read, report, export` · `HR Manager`: `read, report`.
- **System** (`Mobile Temporary Upload`, `Mobile Idempotency Record`):
  - `read_only: 1`, `in_create: 1` · `System Manager`: `read, delete` · `Mobile Admin`: `read` · `HR Manager`: none.
- **Child Tables (13):** `permissions: []`.

### 2.3 Workspaces & Dead Routes Cleanup (`v1_9_health_cleanup`)
- Confirmed only **1 Workspace JSON** exists in the repo: `primer_mobile/primer_mobile_app/workspace/primers_mobile/primers_mobile.json` (`label: "Primers Mobile"`, does not collide with core `Home`, `HR`, `Payroll`, etc.).
- Every shortcut (`Primers Mobile Settings`, `Mobile Mission`, `Mobile Location`, `Mobile Doc Config`) and every link (`Primers Mobile Settings`, `Mobile Access Profile`, `Mobile Location`, `Attendance Deduction Settings`, `Employee Checkin`, `Mobile Mission`, `Mobile Mission Type`, `Mobile Doc Config`, `Mobile Approval Source`, `Mobile Notification Category`, `Mobile Device`, `Mobile Log`, `Mobile Notification`, `Mobile Announcement`, `Mobile User Settings`, `Mobile Feature`) resolves to an existing DocType readable by both `System Manager` and `HR Manager`.
- Added idempotent `primer_mobile/patches/v1_9_health_cleanup.py` (under `[post_model_sync]`) to delete any stale `Mobile Primers` / `mobile_primers` DB workspace owned by module `Primer Mobile App`, repair plural/slug links (`Mobile Logs`/`mobile-logs`/`mobile-log` -> `Mobile Log`), and force-reload DocTypes + canonical `primers_mobile` workspace.

---

## 3. Task 4 — Proof of Non-Interference & Core Tampering Audit

### 3.1 Hooks Audit (`primer_mobile/hooks.py`)
| Hook Category | Line / Value | Verdict | Evidence / Assessment |
|---|---|---|---|
| `override_whitelisted_methods` | None (commented) | **OK** | Zero overrides of Frappe/ERPNext APIs. |
| `override_doctype_class` | None (commented) | **OK** | Zero controller overrides. |
| `doctype_js` | `L141`: `{"Shift Type": "public/js/shift_type.js"}` | **OK** | Adds `"Copy Rules From..."` Desk button on `Shift Type` only. |
| `doctype_list_js`, `doctype_tree_js` | None | **OK** | Uses `frappe.listview_settings` in `primer_mobile.js` for our app's DocTypes only. |
| `permission_query_conditions`, `has_permission` | `L292–298`: `"Mobile Mission"` only | **OK** | Scoped strictly to `Mobile Mission`. |
| `extend_bootinfo`, `boot_session` | None | **OK** | Does NOT touch bootinfo. |
| `before_request`, `after_request`, `before_job`, `after_job` | None | **OK** | Does NOT intercept general HTTP requests or jobs. |
| `auth_hooks` | `L290`: `primer_mobile.core.auth.authenticate_mobile_bearer` | **OK (Fixed BUG)** | `core/auth.py:60-66`: returns immediately unless BOTH `Authorization: Bearer ...` header is present AND request path starts with `/api/method/primer_mobile.api.v1.`. Never touches `frappe.session`, `frappe.local.response`, or cookies on any other path. |
| `app_include_js` | `L29`: `/assets/primer_mobile/js/primer_mobile.js` | **OK** | Sets `frappe.re_route` aliases for plural mobile routes (`L3-25`) and `listview_settings` banners for 14 `Mobile *` DocTypes (`L27-63`). |
| `app_include_css`, `web_include_*`, `notification_config`, `fixtures`, `before_install`, `before_tests` | None | **OK** | Unused / none defined. |
| `after_install`, `after_migrate` | `L86–87`: `primer_mobile.install.after_install`, `after_migrate` | **OK** | Idempotent setup; `clear_cache()` is NOT called inside loops anywhere in `install.py` or `patches/*.py`. |
| `doc_events` (`*` wildcard + specific DocTypes) | `L166–223` | **OK** | Every notification handler (`handlers.py`) wraps in `try/except` + `frappe.log_error`, checks `_should_skip_hook()` (`in_install`/`in_migrate`/`in_import`/`in_patch`/`in_test` or `Primers Mobile Settings.enabled == 0`), never mutates the saved doc, and enqueues work after commit (`enqueue=True`). Config handlers (`config.py`) and HR hooks (`deductions.py`, `checkin_hooks.py`) skip when `in_install`/`in_migrate`/`in_patch` and only mutate app-owned custom fields (`Employee Checkin`, `Attendance`, `Salary Slip` draft). |

### 3.2 Core Tampering Audit (DB Entities Touched by `primer_mobile`)
- **Property Setters:** `0` created by `primer_mobile` (`install.py` & all `patches/*.py` create **zero** Property Setters).
- **Custom Fields (all EXPECTED, HRMS-guarded in `install.py`):**
  - `Employee Checkin`: `pm_mobile_section`, `pm_source`, `pm_mobile_device`, `pm_mobile_location`, `pm_accuracy_m`, `pm_distance_m`, `pm_reason`, `pm_selfie_file`, `pm_client_time_utc`, `pm_is_mock_reported`, `pm_geolocation`, `pm_maps_link`, `pm_mission`, `location_status`, `late_minutes`.
  - `Attendance`: `pm_deduction_facts_section`, `late_minutes`, `early_exit_minutes`, `missing_punch`, `mission`.
  - `Shift Type`: `pm_deduction_section`, `enable_deduction_rules`, `reset_period`, `deduction_rules`.
  - `Salary Slip`: `pm_deduction_section`, `attendance_deduction_days`, `attendance_deduction_amount`, `attendance_deduction_details`.
- **Custom DocPerms / Server Scripts / Client Scripts / Workflows / Print Formats:** `0` created via fixtures or `install.py`.
- **Role:** `Mobile Admin` (`desk_access=1`, `install.py:423-424`) — Expected.
- **Salary Component:** `Attendance Deduction` (type `Deduction`, `v1_8_attendance_deductions.py:13-23`) — Expected.

---

## 4. Task 5 — Global Search / AwesomeBar (`frappe.boot.marketplace_apps` undefined) Audit

### 4.1 Proof `primer_mobile` is NOT the Cause
1. `primer_mobile/hooks.py` defines **no** `boot_session`, **no** `extend_bootinfo`, **no** `before_request`, **no** `after_request`, and **no** `override_whitelisted_methods`.
2. Grep across all `.py` and `.js` files in `primer_mobile/` confirms **0 matches** for `bootinfo`, `frappe.boot`, `marketplace_apps`, or `session.data`.
3. `primer_mobile/public/js/primer_mobile.js` (`L1–64`) contains only `frappe.re_route` plural keys and `frappe.listview_settings[...]` banners for `Mobile *` DocTypes; it never touches `frappe.boot`, `AwesomeBar`, or global search.
4. None of `primer_mobile`'s `doc_events` or `auth_hooks` alter Desk `bootinfo` or session payloads.

### 4.2 Read-Only Bench Audit of Other Installed Apps
Apps in `z:/home/hamdy/frappe-bench/frappe-bench-v15/apps` defining `boot_session`, `extend_bootinfo`, `before_request`, `after_request`, `override_whitelisted_methods`, or `app_include_js`:

| App | Hook Type | Definition (Evidence from `hooks.py`) |
|---|---|---|
| `primers_desk` | `boot_session`, `app_include_js`, `override_whitelisted_methods` | `boot_session = "primers_desk.boot.add_boot_data"` (`L65`); overrides `get_notification_logs` (`L72`); loads 21 JS files (`L41-62`, incl. `white_label.js`, `command_palette.js`). |
| `raven` | `extend_bootinfo`, `app_include_js` | `extend_bootinfo = "raven.boot.boot_session"` (`L41`); reads `Raven Settings` / `Raven User`. |
| `primer_theme` | `app_include_js`, `override_whitelisted_methods` | `app_include_js = "/assets/primer_theme/js/primer_main.js"` (`hooks.py:29`); `override_whitelisted_methods = {"frappe.core.doctype.user.user.switch_theme": "primer_theme.overrides.user.user.switch_theme"}` (`hooks.py:177-179`). `primer_main.js` only reads `frappe.boot.user` (`L47-51`), adds theme CSS classes, and overrides `frappe.ui.ThemeSwitcher`. **No `boot_session`/`extend_bootinfo`.** |
| `primer_webpage` | `home_page` only | `home_page = "primers"` (`hooks.py:60`). **Defines zero `boot_session`, zero `extend_bootinfo`, and zero `app_include_js`.** |
| `tekton_theme` | `app_include_js`, `override_whitelisted_methods` | `app_include_js = ["tekton.bundle.js"]` (`L20`); overrides `switch_theme` (`L152`). |
| `frappe_assistant_core` | `before_request`, `override_whitelisted_methods` | CORS preflight on OAuth endpoints (`L230`); overrides OAuth2 discovery/token (`L164`). |
| `print_designer` | `before_request`, `after_request` | Request hooks only. |
| `payments` | `override_whitelisted_methods` | `web_form.accept` (`payments.overrides.payment_webform.accept`). |
| `builder`, `changemakers`, `datavalue_theme_15`, `dynamic_15`, `frappe_whatsapp`, `posawesome`, `posnext`, `primer_account`, `primer_software_imp`, `ury`, `ury_mosaic`, `utility_billing`, `v15custom` | `app_include_js` | Desk JS includes only. |

**Suspects / Root Mechanism (Core `frappe/boot.py:95–121`):**
- In `frappe/boot.py`, `for method in hooks.boot_session` runs at `L95–96` and `bootinfo.marketplace_apps = get_marketplace_apps()` runs near the end at `L121`. Note `extend_bootinfo` runs later inside `frappe/sessions.py` or `boot.py` depending on minor version, OR if any exception happens during `boot_session` (or if Redis has a stale `bootinfo` entry or stale gunicorn worker after a Frappe update), `bootinfo.marketplace_apps` is missing in the browser.
- Notice `primers_desk.boot.add_boot_data` (wraps sections in `try/except`) and `raven.boot.boot_session` (unwrapped `frappe.get_single("Raven Settings")` + `frappe.db.get_value("Raven User", ...)` at `raven/boot.py:6-15`) are the two active custom boot hooks on the bench. Run `doctor.py` Section E on the cloud server (`bench --site <site> execute primer_mobile.health.doctor.run --args '[1]'`) to see the live traceback / `get_bootinfo()` keys directly.
