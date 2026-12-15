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

---

## 7. Notifications Pipeline Update — Local WSL & Cloud (`v15`) Commands

### A. Offline Unit Tests & Preflight (runs anywhere without bench)

```bash
cd apps/primer_mobile
python3 scripts/preflight.py
python3 -m unittest discover -s primer_mobile/tests -p "test_unit_*.py" -v
python3 -m compileall -q primer_mobile
```

### B. Local WSL Site Verification

```bash
# Replace <local-site> with your local bench site name (e.g., site1.local)
bench --site <local-site> backup --with-files
bench --site <local-site> migrate
bench --site <local-site> clear-cache
bench doctor
# Verify catalog seeding + FCM validation + inline test push:
bench --site <local-site> execute primer_mobile.api.v1.admin.fcm_test --kwargs "{'validate_only': 1}"
bench --site <local-site> execute primer_mobile.api.v1.admin.send_test_push --kwargs "{'user': 'Administrator'}"
```

### C. Cloud Server (`v15`) Deployment

```bash
cd ~/frappev15
bench --site v15 backup
cd apps/primer_mobile
git pull
cd ../..
bench --site v15 migrate
bench --site v15 clear-cache
bench restart
bench --site v15 execute primer_mobile.api.v1.admin.fcm_health
```

---

## 8. Health Audit & Server Doctor (`primer_mobile.health.doctor`)

Run these commands on your cloud bench after pulling to run the `v1_9_health_cleanup` patch, sync DocType permissions/`__init__.py` fixes, clear cached bootinfo, and generate the full live DB report:

```bash
cd ~/frappev15
bench --site v15 backup
cd apps/primer_mobile
git pull
cd ../..
bench --site v15 migrate
bench --site v15 clear-cache
bench restart

# Read-only Doctor diagnostics (prints report and saves to sites/v15/private/files/primer_mobile_health.md)
bench --site v15 execute primer_mobile.health.doctor.run
# Deep mode (checks eval: depends_on fields too):
bench --site v15 execute primer_mobile.health.doctor.run --args '[1]'
```

If `sites/v15/private/files/primer_mobile_health.md` shows `BOOTINFO_NO_MARKETPLACE` or an exception inside `get_bootinfo()`, paste that output back here so we can pinpoint the failing `boot_session` / `extend_bootinfo` app on the cloud server.


---

## 9. Auth, Multi-Device Hardening & Cleanup (`v2_0` on site `v15`)

Follow these commands in order on the cloud server (`hamdy@primer.com` / `v15`):

```bash
cd ~/frappev15
bench --site v15 backup --with-files
cd apps/primer_mobile
git pull
cd ../..

# Run DB migration + v2_0_auth_device_hardening (merges duplicate (user, device_id),
# resolves duplicate FCM hashes, backfills status, adds unique & hash indexes while
# preserving active session tokens)
bench --site v15 migrate
bench --site v15 clear-cache
bench restart

# Read-only diagnostics including hamdy@primer.com readiness check
bench --site v15 execute primer_mobile.health.doctor.run --args '["hamdy@primer.com"]'

# Cleanup audit (dry_run=1 first, then dry_run=0 only after reviewing counts)
bench --site v15 execute primer_mobile.health.cleanup.run
# If counts look right:
# bench --site v15 execute primer_mobile.health.cleanup.run --args '[0]'

# Non-destructive login -> issue_session -> bootstrap smoke check (zero secrets logged)
PRIMERS_URL="https://primers.cloud" PRIMERS_USER="hamdy@primer.com" PRIMERS_PASS="<password>" \
  bash apps/primer_mobile/scripts/smoke_login.sh

# Offline / CI unit test check
cd apps/primer_mobile
python3 -m unittest discover -s primer_mobile/tests -p "test_unit_*.py" -v
```
