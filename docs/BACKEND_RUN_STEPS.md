# Backend Deployment & Run Steps

Follow these exact steps on the cloud server (`primers.cloud`) to apply all updates (Phases 1–4):

---

## 1. Pull Latest Code

```bash
cd /home/frappe/frappe-bench
cd apps/primer_mobile
git pull origin <your-branch>
cd ../..
```

---

## 2. Run Database Migration & Patches

Run `bench migrate` to sync the consolidated Phase 4 DocTypes, run `backfill_mobile_location_geolocation`, and run `v1_1` data migration:

```bash
bench --site primers.cloud migrate
```

*What this does:*
1. Creates child tables (`Mobile Profile Assignment`, `Mobile Profile Feature`, `Mobile Profile Location`, `Mobile User Category Pref`) and `Mobile User Settings`.
2. Migrates existing rules, features, checkin policies, user preferences, and active sessions into the simplified schema.
3. Backfills `Mobile Location` map coordinates and Google Maps links.
4. Seeds default configuration if no Access Profile exists yet.
5. Removes the 5 obsolete DocTypes cleanly once counts match.

---

## 3. Clear Cache & Restart Bench Services

```bash
bench --site primers.cloud clear-cache
bench restart
```

*(Or if using supervisor directly: `sudo supervisorctl restart all`)*

---

## 4. Desk Quick Setup (First-Time / Verification)

1. Log in to Desk (`https://primers.cloud`) and open the **Primers Mobile** workspace.
2. Open **Primers Mobile Settings**:
   - Ensure **Enabled** is checked.
   - Click **Actions → Create default configuration** to verify all Features, Notification Categories, and the **`All Employees`** profile are created.
   - If Firebase is configured, click **Actions → Test Firebase**.
3. Open **Mobile Location** and verify your office pin on the map (`Open in Google Maps`).

---

## 5. Automated Smoke Test

```bash
bash apps/primer_mobile/scripts/smoke_api.sh https://primers.cloud "<user>" "<password>"
```

---

## 6. Session Expiry Settings (Persistent Login)

Configured in **Primers Mobile Settings** and Frappe core:

- **Primers Mobile Settings → `access_token_ttl_minutes`**: Short-lived bearer lifetime (default `60` min). The Flutter client refreshes silently via `POST primer_mobile.api.v1.auth.refresh` on HTTP `401` (single-flight).
- **Primers Mobile Settings → `refresh_token_ttl_days`**: Refresh lifetime in days (`0` = never expires while the device stays active; set to `0` by `v1_1` migration). Rotating refresh tokens keep a short grace window (`REFRESH_GRACE_SECONDS`) and revoke on replay.
- **Primers Mobile Settings → `session_epoch`**: Incrementing this integer immediately invalidates all mobile sessions across all devices.
- **Mobile Device (`enabled` / `status`)**: Revoke or block a single phone from Desk using `primer_mobile.api.v1.admin.block_device` or `force_relogin`.
- **Frappe System Settings → `session_expiry`**: Affects only the short-lived `sid` cookie during native `/api/method/login` + `issue_session` exchange; it does NOT expire mobile bearer/refresh tokens.
- **User (`enabled`)**: Checked on every bearer and refresh call (`SESSION_REVOKED` if disabled).
