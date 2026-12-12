# Primers Mobile API v1 Contract

**Version:** `api_version = 1` (Additive-only — never rename, remove, or change meaning of existing endpoints, response keys, or enums).

Base URL: `https://<site>/api/method/primer_mobile.api.v1.<module>.<function>`

Required authenticated headers:
- `Authorization: Bearer <access_token>`
- `X-Device-Id: <device_uuid>`
- `X-App-Version-Code: <integer>`
- `Accept-Language: ar | en`

---

## Endpoints Summary

### 1. Public & Auth
- `GET public.handshake(app_version_code=None)` — returns `{api_version, status, min_version_code, latest_version_code, latest_version_name, force_update, message, canonical_url, company_name, logo_url}` (`status`: `OK | DISABLED | MAINTENANCE | UPDATE_REQUIRED`).
- `POST auth.issue_session(device_id, platform="ANDROID", app_version_code=None, device_name=None)` — requires native Frappe login; returns `{access_token, refresh_token, expires_in_seconds, access_expires_at, refresh_expires_at, device, status}`.
- `POST auth.refresh(refresh_token, device_id)` — guest-allowed rotating refresh; returns new token pair; honors grace window; rejects revoked/blocked/expired devices.
- `POST auth.logout()` — revokes current device session.

### 2. Core App & Device
- `GET/POST app.get_config_version()` — `{config_version}`.
- `GET/POST app.bootstrap()` — `{access_granted, config_version, server_timezone, currency, week_start, user, employee, profile, features, feature_availability, modules, menu, checkin_policy, locations, maps, ui, branding, firebase, support, notification_categories, notification_prefs, approval_sources, doc_configs, unread_notifications, badges: {unread_count}}`. Error `NO_PROFILE` (HTTP 403) when user has no profile.
- `POST app.upload_file(purpose="checkin_photo")` — max 5 MB temporary upload.
- `POST device.register_push_token(token)` / `POST device.unregister_push_token()` / `POST device.send_test_push()` (inline 8s test push to calling device, rate-limited 3/min; returns `{notification_id, push_log_id, status, error_code, error_message}`).

### 3. HR & Attendance
- `GET/POST hr.get_home()`, `hr.get_checkin_state()` (each `today_logs` row also exposes `source`, `is_mission`, `mission`, `location_status`, `late_minutes`), `hr.get_attendance(month=None)` (days also expose `late_minutes`, `early_exit_minutes`, `missing_punch`, `mission`, `logs`, and `deduction_preview`), `hr.get_my_attendance_summary(period_date=None)` (logged-in employee only; returns period facts, synthetic mission logs, and estimated `deduction_rows`), `hr.get_holidays(year=None)`.
- `POST hr.checkin(...)` — validates policy, mock GPS, accuracy, geofence (`GEOFENCE_STRICT`, `ANY_WITH_LOCATION`, `ANY_WITH_REASON`, etc.), `Mobile Location.applies_to`, or effective covering outdoor `Mobile Mission`; returns `{ok, log_name, employee_checkin, time, time_utc, log_type, shift, late_minutes, location_status, matched_location, distance_m, radius_m, maps_link, location_map_link, mission, mission_info, expected_deduction: {estimated, percent, days, rule_applied, period_total_days}, message, flags}` or HTTP 400 structured domain error.
- Leave & Payslips: `hr.get_leave_balance`, `hr.get_leave_types`, `hr.get_leave_approver`, `hr.validate_leave`, `hr.apply_leave`, `hr.list_leaves`, `hr.get_leave`, `hr.cancel_leave`, `hr.list_payslips`, `hr.get_payslip`, `hr.download_payslip_pdf`.

### 4. Approvals, Modules & Notifications
- `GET/POST approvals.list`, `approvals.get`, `POST approvals.action` (supports `Leave Application` and `Mobile Mission`, plus `doctype_target`/`docname`/`action` aliases).
- `POST modules.get_kpis`, `GET/POST modules.list_docs` (applies default-deny technical field hiding + `Mobile Doc Config` overrides + Link title resolution), `modules.get_doc` (returns resolved sections, Link titles, omits unchecked `Check` and empty read-only fields unless `force_show`), `modules.get_pdf(doc_key, name)`, `modules.run_report` (200-row cap, 10s timeout guard `REPORT_TOO_HEAVY`), `POST modules.search_items`, `modules.item_stock`. Supports `Mobile Doc Config` `view_type` `DocType | Report | Number Card`.
- `GET notifications.get_prefs`, `POST notifications.update_prefs`, `GET/POST notifications.list(cursor=None, limit=30, category=None, unread_only=0, page=1, page_size=30)` -> `{items: [{id, event, category, title, body, route, ref_doctype, ref_name, created_at, read_at, ...}], next_cursor, unread_count, has_more}`, `POST notifications.mark_read(ids=None, all=0)` -> `{updated, unread_count}`, `mark_as_read`, `mark_all_read_endpoint`, `GET unread_count_endpoint`.
- Hybrid FCM push payload: `notification: {title, body}` + `data: {v:"1", nid, event, cat, route, ref_dt, ref_dn, ts}` + `android: {priority, ttl, notification: {channel_id: "primers_<category>", tag, icon: "ic_notification", color, sound: "default"}}` (< 4096 bytes).

### 5. Missions
- `GET/POST missions.list_missions(status=None, approval_status=None, scope="mine", page=1, page_size=20)` — returns assigned/requested `Mobile Mission` summary list (`{missions, page, page_size, has_more, pending_approval_count}`).
- `GET/POST missions.get_mission(name)` — returns mission detail (`request_source`, `approval_status`, `from_time`, `to_time`, `approver`, `rejection_reason`, `is_locked_for_employee`, `can_edit`, `can_approve`, `can_toggle_outdoor_checkin`) + `stops` + `expenses`.
- `POST missions.create_mission_request(title, mission_date, from_time, to_time, notes=None, mission_type=None, destination=None, expenses=None, allow_outdoor_checkin=None)` — employee submits a `Pending Approval` mission request (`from_time` & `to_time` required, `to_time > from_time`; `allow_outdoor_checkin` editable only by HR/Admin).
- `POST missions.update_mission_request(name, title=None, mission_date=None, from_time=None, to_time=None, notes=None, destination=None, expenses=None, allow_outdoor_checkin=None)` — owner can edit only while `Pending Approval`; rejected (403) once approved.
- `POST missions.approve_mission(name, comment=None)` / `POST missions.reject_mission(name, reason)` — approver/manager approves (self-approval always blocked; locks core request for employee and syncs synthetic IN/OUT logs) or rejects (removes synthetic logs).
- `POST missions.start_mission(name, latitude=None, longitude=None)` — moves approved `Planned` mission to `In Progress`.
- `POST missions.arrive_stop(mission, stop_name, latitude, longitude)` — records stop arrival coordinates/timestamp (`Arrived`).
- `POST missions.complete_stop(mission, stop_name, notes=None, photo_file=None)` — completes stop (`Completed`).
- `POST missions.add_expense(mission, expense_type, amount, description=None, receipt_file=None)` — adds `Mobile Mission Expense`, recalculates `total_expenses`, optionally drafts `Expense Claim`.
- `POST missions.complete_mission(name, notes=None)` — completes mission (`Completed`).

### 6. Admin (Desk Only)
- `admin.test_fcm_configuration`, `admin.fcm_health`, `admin.fcm_test`, `admin.send_test_push`, `admin.preview_bootstrap`, `admin.create_default_configuration`, `admin.force_relogin`, `admin.block_device`, `admin.unblock_device`, `admin.force_relogin_all`, `admin.get_health`, `hr.deductions.run_setup_check`.
