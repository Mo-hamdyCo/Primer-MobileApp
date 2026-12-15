# Phase 4 Migration Notes (`v1_1`)

1. **Menu Items → Features (`Mobile Feature`):**
   - `Mobile App Menu Item` rows with `required_feature` merge their UI metadata (`label_en`, `label_ar`, `module_key`, `parent_menu_item`, `sort_order`, `icon`, `route_key`, `badge_source`) into the matching `Mobile Feature`.
   - Core menu items without `required_feature` (`home`, `notifications`) become `Mobile Feature` records with `always_allowed = 1`.
   - Duplicate/orphan menu items whose key wasn't in `UNIFIED_FEATURES` are preserved as `Mobile Feature` entries with `always_allowed = 1`.

2. **Profiles, Rules & Check-in Policies → `Mobile Access Profile`:**
   - Legacy `allowed_features` lines map to `Mobile Profile Feature` rows; unknown feature keys are skipped cleanly.
   - `Mobile Profile Rule` rows and `is_default = 1` map to `Mobile Profile Assignment` child rows (`EVERYONE` / `is_default` → `Everyone`).
   - `Mobile Checkin Policy` validation/scope maps to `checkin_mode`:
     - `GEOFENCE_STRICT` → `GEOFENCE`
     - `ANY_WITH_REASON` → `ANYWHERE_WITH_REASON`
     - `ANY_WITH_LOCATION` or legacy `FIELD` → `ANYWHERE_WITH_GPS`

3. **Sessions → `Mobile Device`:**
   - Active `Mobile Session` rows copy `access_token_hash`, `refresh_token_hash`, expiries, and `last_used_at` onto their `Mobile Device` so active mobile users stay logged in after upgrade.

4. **`Mobile Doc Config` & `Mobile KPI`:**
   - Verified `api/v1/modules.py` still exposes `get_kpis`, `list_docs`, and `get_doc` querying these two DocTypes, so both DocTypes are preserved and simply removed from the Setup workspace links.

---

# Auth & Multi-Device Hardening Migration (`v2_0_auth_device_hardening`)

1. **Duplicate `(user, device_id)` Merge:**
   - Groups `Mobile Device` rows by `(user, device_id)` and keeps the row with active/valid `access_token_hash` and most recent activity (`last_seen_at`, `modified`).
   - Preserves valid `access_token_hash`, `refresh_token_hash`, `previous_refresh_token_hash`, and `fcm_token_hash` so active mobile installs remain logged in.
2. **Duplicate FCM Token Resolution:**
   - Ensures each non-empty `fcm_token_hash` appears on at most one `Mobile Device` row (the most recently updated row keeps it; older duplicates are cleared).
3. **Database Constraints & Indexes:**
   - Adds unique index `uq_pm_mobile_device_user_dev` on `(user, device_id)` and non-unique indexes on `fcm_token_hash`, `access_token_hash`, `refresh_token_hash`, and `previous_refresh_token_hash`.
   - Backfills missing `status` values (`ACTIVE` when `access_token_hash` exists, `REVOKED` when disabled, otherwise `SIGNED_OUT`) and logs before/after row counts to `logs/primer_mobile_auth.log`.
