# Primers Mobile — Inventory & Cleanup Plan

All repository objects owned by `primer_mobile` audited against live API endpoints, hooks, scheduler jobs, Flutter screens, and DocType schemas.

## 1. Classification Summary

| Category | Item(s) | Status | Decision & Evidence |
|---|---|---|---|
| **Core Single Settings (2)** | `Primers Mobile Settings`, `Attendance Deduction Settings` | **USED** | Read by `core/auth.py`, `core/access.py`, `api/v1/*`, `hr/deductions.py` |
| **Access & Setup DocTypes (5)** | `Mobile Access Profile`, `Mobile Feature`, `Mobile Location`, `Mobile Doc Config`, `Mobile Approval Source` | **USED** | Queried by `core/access.py`, `core/checkin.py`, `api/v1/modules.py`, `api/v1/approvals.py` |
| **KPI & Config Reporting (1)** | `Mobile KPI` | **USED** | Queried by `core/access.py:434` & `api/v1/modules.py` |
| **Operations DocTypes (4)** | `Mobile Device`, `Mobile Mission`, `Mobile Mission Type`, `Mobile Announcement` | **USED** | Core runtime auth, geofence/mission tracking, FCM broadcasts |
| **Notifications & User Prefs (3)** | `Mobile Notification`, `Mobile Notification Category`, `Mobile User Settings` | **USED** | Inbox (`notifications/service.py`), event catalog (`notifications/events.py`), per-user prefs |
| **Audit & Diagnostics Logs (3)** | `Mobile Log`, `Mobile Checkin Attempt`, `Mobile Push Log` | **USED** | Written by `core/checkin.py`, `notifications/fcm.py`, `api/v1/admin.py`; purged on `log_retention_days` |
| **Internal Runtime System Tables (2)** | `Mobile Idempotency Record`, `Mobile Temporary Upload` | **USED (INTERNAL)** | Written by `mobile_api.py` / `app.py` and purged by `tasks/purge.py`; intentionally hidden from Desk Workspace |
| **Child Tables (18)** | `Attendance Deduction Detail`, `Attendance Deduction Status`, `Mobile Announcement Audience`, `Mobile Doc Field`, `Mobile Location Employee`, `Mobile Mission Expense`, `Mobile Mission Stop`, `Mobile Notification Event`, `Mobile Profile Assignment`, `Mobile Profile Category`, `Mobile Profile Doc Config`, `Mobile Profile Feature`, `Mobile Profile Location`, `Mobile Report Filter`, `Mobile Settings Category`, `Mobile Settings Profile Rule`, `Mobile User Category Pref`, `Shift Deduction Rule` | **USED** | Each attached as a `Table` / `Table MultiSelect` inside its active parent DocType or Custom Field (`Salary Slip`, `Shift Type`) |
| **Workspace (1 canonical + stale DB)** | `Primers Mobile` (`workspace/primers_mobile`) | **USED** | Canonical Desk workspace with 5 organized Card Breaks (Setup, Attendance/Locations, Missions, Screens/Approvals, Devices/Logs) |
| **Stale Workspaces (DB only)** | `Mobile Primers`, `mobile_primers`, `mobile-primers`, plus broken `mobile-logs` shortcuts/links | **UNUSED** | Removed by `patches/v1_9_health_cleanup.py` and `health/cleanup.py` |
| **Legacy Removed DocTypes (DB orphans)** | `Mobile Profile Rule`, `Mobile Checkin Policy`, `Mobile Checkin Policy Location`, `Mobile App Menu Item`, `Mobile Session`, `Mobile Notification Preference` | **ORPHAN_DB** | Data already migrated to `Primers Mobile Settings`, `Mobile Access Profile`, `Mobile Feature`, `Mobile Device`; removed cleanly by `health/cleanup.py` only after row-count check |
| **Custom Fields (HRMS & Core)** | Fields on `Employee Checkin`, `Attendance`, `Shift Type`, `Salary Slip`, `User` (installed in `install.py` / `v1_8_attendance_deductions`) | **USED** | Used by mobile check-in, mission sync, attendance deduction closing, and access gating (`User.has_mobile_access` / `User.mobile_device`) |
| **Role (1)** | `Mobile Admin` | **USED** | Assigned to Desk permissions & `Primers Mobile` workspace |
| **Client Scripts & Hooks** | `public/js/primer_mobile.js`, `public/js/shift_type.js`, `hooks.py` handlers & schedulers | **USED** | Route aliases (`mobile-logs` -> `mobile-log`), `Shift Type` copy-rules button, doc_events & cron jobs |
| **Notification Categories** | Active seeded keys in `notifications/events.py` & `install.py` (`approvals`, `requests`, `payroll`, `attendance`, `announcements`, `tasks`, `hr_alerts`, `system`, `missions`, plus legacy compatibility keys `leave_status`, `attendance_reminder`, `attendance_alert`, `config`, `security`) | **USED** | Legacy compatibility keys kept for installed mobile builds & notification handlers; only unreferenced extra keys with 0 historical rows are candidates for cleanup |
| **Translations (`ar.csv`)** | 166 rows | **USED** | Arabic labels for Settings, DocTypes, and errors |

## 2. Explicit Cleanup Execution (`primer_mobile.health.cleanup`)

All destructive DB cleanup is gated behind `bench --site <site> execute primer_mobile.health.cleanup.run`:
- **Default (`dry_run=1`):** prints exact DB counts of orphan tables, stale workspaces, broken `mobile-logs` links, orphan custom fields/property setters, and unused categories without deleting anything.
- **Explicit execution (`--args '[0]'`):** deletes only verified unused/orphan records belonging strictly to module `Primer Mobile App`.
