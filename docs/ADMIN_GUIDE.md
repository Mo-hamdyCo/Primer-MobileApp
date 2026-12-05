# Primers Mobile — Admin Guide

## Core Consolidated DocTypes (6 + Mission DocTypes)
| DocType | Purpose | System Manager | Mobile Admin | HR Manager |
|---|---|---|---|---|
| **Primers Mobile Settings** | Single tabbed control center (General, Connection, Rules, Check-in, Notifications, Maps, Payroll, Missions) | Full (R/W) | R/W | — |
| **Mobile Access Profile** | Employee feature checkboxes, check-in policy, allowed locations/views | Full | Full | R/W/Create |
| **Mobile Location** | OpenStreetMap geofences + assignment scope (`All / Branch / Department / Employees`) | Full | Full | R/W/Create |
| **Mobile Doc Config** | Dynamic read-only Lists, Reports, Number Cards & Approval tabs | Full | Full | — |
| **Mobile Device** | Active phones, hashed session/refresh tokens, per-device push prefs, Revoke button | Full | Full | Read/Write |
| **Mobile Log** | Read-only audit trail (`Push / Check-in / Auth / Config`) with distance & accuracy | Read | Read | Read |
| **Mobile Mission / Type** | Field mission workflow, stops, expenses & Expense Claim generation | Full | Full | Full (Read/Write) |

*Legacy DocTypes (`Mobile Checkin Attempt`, `Mobile Push Log`, `Mobile KPI`, `Mobile Approval Source`) remain read-only for backward compatibility.*

## Key Field Reference (Settings Tabs)
- **General:** `enabled` (kill switch), `maintenance_mode` + AR/EN messages, `min_version_code` (hard floor), `latest_version_code`, `force_update`, `update_url`.
- **Connection & Security:** `server_url_display` & `deep_link_display`, `session_policy` (`Until revoked` keeps phone logged in permanently), `access_token_ttl_minutes` (60m), `max_active_devices_per_user` (0=unlimited), `device_limit_policy`, `login_rate_limit_per_minute`, `default_lock_timeout_min`, `session_epoch`.
- **Access Rules:** `default_profile` fallback + ordered `profile_rules` table (`priority`, `match_type`, `match_value`, `profile`).
- **Check-in Defaults:** `default_radius_m` (500m), `max_accuracy_m` (50m), `block_mock_default`, `min_interval_seconds`, `max_client_skew_seconds`, `require_selfie_default`.
- **Notifications:** `push_enabled`, `fcm_transport` (`DIRECT`/`RELAY`), Firebase credentials (encrypted), `log_successful_pushes` (off by default), `push_concurrency` (10), `categories` table.
- **Maps & Branding:** `map_tile_url` (OSM default), `map_attribution`, zoom bounds, `company_name`, `app_display_name`, `brand_logo`, `accent_color`, support contact.
- **Payroll & Leave:** `payslip_print_format`, `payslip_require_submitted`, `default_salary_visibility`, `payslip_pdf_enabled`, `allow_leave_cancel_default`.

## Production Scale & Worker Topology (Phase 3)
- **Gunicorn workers:** set `gunicorn_workers = (2 * CPU) + 1` (minimum 4 for 1,000+ active devices) in `sites/common_site_config.json`.
- **Dedicated push worker:** add a supervisor program or run `bench worker --queue mobile_push` alongside `default/short/long` workers so 200-user broadcast chunks never delay interactive ERP jobs.
- **Redis sizing:** allocate `maxmemory >= 512mb` with `allkeys-lru` on `redis_cache`; hot-path auth keys (`pm:auth:*`) use `<= 300s` TTL and bootstrap keys (`pm:bootstrap:*`) auto-version on `config_version`.
- **Diagnostics:** open **Primers Mobile Settings -> Preview / Tools -> Health Check** (or call `primer_mobile.api.v1.admin.get_health`) to verify Redis, FCM, profiles, and 24h error rates.
