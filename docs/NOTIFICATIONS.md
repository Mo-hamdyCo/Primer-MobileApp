# Primers Mobile — Notifications Architecture & Operations Guide

## 1. Curated Event Catalog (`primer_mobile/notifications/events.py`)

| Event Key | Category | Trigger | Route | Tier | Default |
|---|---|---|---|---|---|
| `leave.requested` | `approvals` | Leave Application Open / approver changed | `/approvals` | P0 | ON |
| `leave.decided` | `requests` | Leave Application Approved / Rejected / Cancelled | `/leave/<name>` | P0 | ON |
| `payslip.ready` | `payroll` | Salary Slip submitted (NO amounts in push) | `/payslips/<name>` | P0 | ON |
| `workflow.action_required` | `approvals` | `Workflow Action` inserted (Open), any DocType | `/approvals` | P0 | ON |
| `workflow.decided` | `requests` | `workflow_state` changed on any DocType | `/notification/<nid>` | P0 | ON |
| `announcement.broadcast` | `announcements` | `Mobile Announcement` sent / scheduled | Custom or `/notification/<nid>` | P0 | ON |
| `test.push` | `system` | Diagnostics / Desk inline test push | `/notifications` | P0 | ON |
| `attendance_request.requested` | `approvals` | Attendance Request inserted | `/approvals` | P1 | ON |
| `attendance_request.decided` | `requests` | Attendance Request approved / rejected / cancelled | `/notification/<nid>` | P1 | ON |
| `expense_claim.requested` | `approvals` | Expense Claim awaiting approval | `/approvals` | P1 | ON |
| `expense_claim.decided` | `requests` | Expense Claim approved / rejected / cancelled | `/notification/<nid>` | P1 | ON |
| `shift.assigned` | `attendance` | Shift Assignment created / updated | `/checkin` | P1 | ON |
| `checkin.reminder_start` | `attendance` | Cron 5m: shift starting in N min, no checkin, not on leave/holiday | `/checkin` | P1 | ON |
| `checkin.missed_out` | `attendance` | Cron 5m: shift ended M min ago, last log is IN | `/checkin` | P1 | ON |
| `frappe.assignment` / `.mention` / `.share` / `.alert` | `tasks` / `system` | Frappe `Notification Log` bridge (HTML stripped) | `/notification/<nid>` | P1 | ON |
| `session.revoked_elsewhere` | `system` | Device limit eviction or Admin force re-login (before token wipe) | `/notifications` | P1 | ON |
| `approvals.digest` | `approvals` | Cron around `digest_time`: pending approvals summary | `/approvals` | P2 | OFF |
| `holiday.upcoming` | `attendance` | Daily: Holiday tomorrow in employee's Holiday List | `/home` | P2 | OFF |
| `employee.birthday` / `.anniversary` | `announcements` | Daily: matching DOB / DOJ | `/notifications` | P2 | OFF |
| `employee.contract_ending` / `.probation_ending` | `hr_alerts` | Daily: `contract_end_date` / `final_confirmation_date` within 14d | `/notification/<nid>` | P2 | OFF |
| `checkin.security_alert` | `hr_alerts` | >= 3 `MOCK_LOCATION_REPORTED` / `OUTSIDE_GEOFENCE` rejections in 1 day | `/notification/<nid>` | P2 | OFF |
| `leave.balance_allocated` | `requests` | Leave Allocation submitted | `/leave` | P2 | OFF |
| `mission.assigned` / `.approved` / `.rejected` / `.expense_decided` | `missions` | Mobile Mission lifecycle transitions | `/missions/<name>` | P2 | OFF |

> **60-second Bridge Suppression:** If a specific HR event (e.g. `leave.requested` or `leave.decided`) fires for `(ref_doctype, ref_name, recipient)`, any `workflow.*`, `frappe.*`, or `PWA Notification` bridge event for that same reference & recipient within 60 seconds is suppressed so users never get duplicate notifications.

---

## 2. Hybrid Push Payload & Channel Contract

- **FCM Endpoint:** `POST https://fcm.googleapis.com/v1/projects/{project_id}/messages:send`
- **Message envelope (< 4096 bytes total):**
  ```json
  {
    "message": {
      "token": "<device_fcm_token>",
      "notification": { "title": "<localized title>", "body": "<localized body>" },
      "data": {
        "v": "1",
        "nid": "MN-00012",
        "event": "leave.requested",
        "cat": "approvals",
        "route": "/approvals",
        "ref_dt": "Leave Application",
        "ref_dn": "HR-LAP-0001",
        "ts": "2026-12-06T12:00:00"
      },
      "android": {
        "priority": "HIGH",
        "ttl": "86400s",
        "notification": {
          "channel_id": "primers_approvals",
          "tag": "<sha1(ref_dt:ref_dn)[:16]>",
          "icon": "ic_notification",
          "color": "#00BFFF",
          "sound": "default"
        }
      }
    }
  }
  ```
- **Android Channels:** `primers_default` (startup), plus one channel per category (`primers_approvals`, `primers_requests`, `primers_payroll`, `primers_attendance`, `primers_announcements`, `primers_tasks`, `primers_hr_alerts`, `primers_system`, `primers_missions`) created immediately after bootstrap before pushes arrive.

---

## 3. Firebase Setup Checklist (Per Client)

1. In Firebase Console, register the Android app with the exact `applicationId`: **`com.primers.hr`**.
2. Copy the 4 public client values into **Primers Mobile Settings -> Notifications**:
   - `Firebase Project ID`
   - `Firebase App ID`
   - `Firebase Sender ID`
   - `Firebase API Key`
3. In Google Cloud Console (for that **exact same** Firebase project), enable **"Firebase Cloud Messaging API (V1)"**.
4. Create a Service Account with role **Firebase Cloud Messaging Admin** (or **Firebase Admin SDK Administrator Service Agent**), generate a JSON key, and paste the full JSON into **Firebase Service Account JSON** in **Primers Mobile Settings**.
5. Ensure the server clock is NTP-synced (JWT signing fails with clock skew) and outbound HTTPS is allowed to `oauth2.googleapis.com` and `fcm.googleapis.com`.
6. Verify Frappe workers & scheduler are running (`bench doctor`).
7. Click **Notifications -> Validate configuration** in **Primers Mobile Settings**, then test with **Send test to my devices**.

---

## 4. Troubleshooting Error Codes

| Error Code | Meaning | Action / Fix |
|---|---|---|
| `CONFIG_MISSING` / `CONFIG_INVALID` | Project ID or Service Account JSON missing or malformed | Check Settings -> Notifications tab fields and re-paste Service Account JSON |
| `SENDER_ID_MISMATCH` | Service Account / Project ID does not match the client app's Firebase project | Ensure all 4 public fields (`project_id`, `app_id`, `api_key`, `sender_id`) belong to the same project as the Service Account JSON |
| `PERMISSION_DENIED` | FCM v1 API disabled or Service Account lacks FCM role | Enable "Firebase Cloud Messaging API (V1)" in GCP and grant Firebase Cloud Messaging Admin role |
| `UNAUTHENTICATED` | OAuth2 token rejected / expired / server clock skew | Sync server time (`timedatectl status`) and re-verify Service Account key wasn't revoked |
| `UNREGISTERED` | Device token uninstalled or stale | Automatically cleared from `Mobile Device`; app re-registers a fresh token on next launch |
| `INVALID_ARGUMENT` | Either invalid token (auto-cleared) or malformed payload | Check Mobile Log / Error Log if payload field failed |
| `QUOTA_EXCEEDED` | Temporary FCM rate limit (HTTP 429) | Retried automatically honoring `Retry-After` header |

---

## 5. Xiaomi / MIUI / HyperOS & Aggressive OEM Guide

On Xiaomi/Redmi/Poco, Oppo/Realme, Vivo, and Huawei/Honor devices, OS battery savers often kill background push receivers unless the user enables:
1. **Autostart:** `Settings -> Apps -> Manage apps -> Primers Mobile -> Autostart -> ON`
2. **Battery saver:** `Battery saver -> No restrictions`
3. **Notifications:** `Notifications -> Show notifications ON`, plus **Allow floating notifications** and **Allow lock screen notifications**.
The mobile app automatically detects these manufacturers via `device_info_plus` and displays localized step-by-step instructions with a direct **"Open app settings"** button.
