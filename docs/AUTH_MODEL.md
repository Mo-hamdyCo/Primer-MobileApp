# Primers Mobile — Multi-Device Auth Invariants & Error Catalog

## Invariants (`I1–I10`)

- **I1 (Upsert by `(user, device_id)`):** One `Mobile Device` row per `(user, device_id)`. `issue_session` reuses an existing row, resets `status="ACTIVE"`, clears `status_reason`, and rotates tokens without creating duplicates.
- **I2 (Serialized Login Lock):** Concurrent logins for the same `(user, device_id)` are serialized via DB row lock (`SELECT ... FOR UPDATE`) / `filelock`. Double taps are safe.
- **I3 (Per-Device Token Isolation):** Refreshing, revoking, or logging out on device A modifies ONLY device A and leaves device B untouched.
- **I4 (Single Owner for FCM Token):** `fcm_token` / `fcm_token_hash` belongs to at most one `Mobile Device` row. `register_push_token` verifies session ownership and clears the matching `fcm_token_hash` from all other rows in the same transaction. Logout, session end, and admin revocation clear the token on that row.
- **I5 (Active-Window Device Limit):** Evaluated AFTER upsert against OTHER `enabled=1, status="ACTIVE"` devices of the user seen within `DEVICE_ACTIVE_WINDOW_DAYS = 30`. Policies: `Revoke oldest` (evicts oldest by activity with push `session.revoked_elsewhere`), `Block new` (`DEVICE_LIMIT_REACHED` with active device names), or `Unlimited` (`max_active_devices_per_user == 0`).
- **I6 (Ghost & Stale Handling):** Unseen rows older than 30 days do not consume active device quota, are marked `STALE` by daily purge (keeping valid session hashes until revoked), and purged after `log_retention_days` once `REVOKED`/`SIGNED_OUT`/`STALE`.
- **I7 (Refresh Grace & Replay Detection):** `REFRESH_GRACE_SECONDS = 120`. Presenting `previous_refresh_token_hash` within 120s succeeds; reuse after 120s revokes ONLY that device with `status_reason="REUSE_DETECTED"` and clears its FCM token.
- **I8 (Per-Request Verification):** Authenticated requests re-verify `device.enabled`, `status == "ACTIVE"`, `session_epoch`, `User.enabled` (`<= 60s` cache), and Employee active status (`NO_EMPLOYEE` when `Left` and profile requires Employee).
- **I9 (Failed-Only Rate Limit):** `LOGIN_RATE_LIMITED` (`429`, `retry_after_seconds`) counts ONLY failed attempts, keyed by `(ip, username)`. A valid password from another IP is never locked out by failures elsewhere.
- **I10 (Desk Admin Controls):** Force re-login (1 device / user's devices / all users), Block/Unblock device, and Mark Stale all invalidate token caches and clear push tokens where applicable.

## Shared Error Code Catalog (AR / EN)

| Code | HTTP | Usage |
|---|---:|---|
| `SERVICE_DISABLED` | 403 | Mobile app globally disabled |
| `MAINTENANCE` | 503 | Maintenance mode active |
| `UPDATE_REQUIRED` | 426 | `app_version_code < min_version_code` |
| `INVALID_CREDENTIALS` | 401 | Wrong username or password |
| `TWO_FACTOR_REQUIRED` | 401 | 2FA verification required |
| `USER_DISABLED` | 403 | User disabled in Frappe |
| `NO_EMPLOYEE` | 403 | No active Employee linked |
| `NO_PROFILE` | 403 | No matching `Mobile Access Profile` |
| `DEVICE_BLOCKED` | 403 | Device disabled by admin |
| `DEVICE_LIMIT_REACHED` | 403 | `Block new` limit exceeded (includes active devices) |
| `LOGIN_RATE_LIMITED` | 429 | Failed login limit exceeded (`retry_after_seconds`) |
| `SESSION_REVOKED` | 401 | Revoked by admin / new device / epoch bump / replay |
| `REFRESH_INVALID` | 401 | Refresh token invalid / expired |
| `ACCESS_TOKEN_EXPIRED` | 401 | Short-lived bearer token expired |
| `INTERNAL_ERROR` | 500 | Unexpected server error with `request_id` |
