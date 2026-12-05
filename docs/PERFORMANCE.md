# Primer Mobile Performance & Scale Engineering (v3)

This document details the Phase 3 optimizations built for high-concurrency deployments (1,000+ active mobile devices).

## Optimizations Implemented

1. **Redis Hot-Path Bearer Authentication (`primer_mobile/core/auth.py`)**
   - Valid `Mobile Device` sessions are cached under `pm:auth:<sha256_hash>` in Redis with TTL `min(access_expiry_seconds, 300)`.
   - `session_epoch` is checked against `frappe.get_cached_doc("Primers Mobile Settings")` so admin global force-logout (`force_relogin_all`) still takes effect immediately without scanning DB rows on every API request.
   - Cache keys are explicitly invalidated on token rotation, logout, device block, and admin revocation (`invalidate_token_cache`).
   - `last_seen_at` MariaDB writes are throttled to at most once per 300 seconds per device, eliminating hot write lock contention during bursts (e.g., 9:00 AM check-in rush).

2. **Redis Bootstrap & Home Caching (`core/access.py`, `api/v1/hr.py`)**
   - `bootstrap(user)` is cached under `pm:bootstrap:<user>:v<config_version>` for 300 seconds and auto-invalidates whenever `Primers Mobile Settings.config_version` increments.
   - `hr.get_home()` is cached under `pm:home:<user>:<yyyy-mm-dd>` for 30 seconds and invalidated immediately upon an accepted `hr.checkin`.

3. **FCM Connection Pooling & OAuth2 Token Cache (`notifications/fcm.py`)**
   - Uses a thread-safe persistent `requests.Session()` with `HTTPAdapter(pool_connections=16, pool_maxsize=32)` for HTTP keep-alive reuse.
   - Caches Firebase service account OAuth2 bearer tokens in Redis (`pm:fcm:oauth_token:<project_id>`) for 50 minutes (instead of refreshing from Google OAuth on every notification).
   - Supports `collapse_key`, `ttl_seconds`, and parses HTTP `429` `Retry-After` backoff headers.

4. **Chunked Push Queue & Batch DB Reads (`notifications/dispatcher.py`)**
   - `notify_users(users, ...)` deduplicates recipients and enqueues chunks of 200 users onto the dedicated `mobile_push` RQ queue.
   - `_process_push_chunk` executes batch queries (`Mobile Device`, `Mobile User Notification Setting`) per chunk rather than N+1 lookups, and fans out FCM HTTP requests across `ThreadPoolExecutor(max_workers=push_concurrency)` while keeping DB state updates on the main worker thread.

5. **Idempotency & Rate Limiting (`core/checkin.py`, `api/v1/app.py`, `api/v1/hr.py`)**
   - Check-in idempotency keys resolve via Redis (`pm:idem:<user>:<key>`, 24h TTL) before falling back to indexed `Mobile Log.idempotency_key`.
   - Fixed-window Redis rate limiters guard `issue_session` (configurable `login_rate_limit_per_minute`), `rotate_refresh_session`, `hr.checkin` (20/min), and `app.upload_file` (10/min).

6. **Batched Log Retention Purge (`tasks/purge.py`)**
   - Daily retention deletes rows in bounded batches (`chunk_size=5000`) with explicit `frappe.db.commit()` per batch to avoid MariaDB undo-log/lock stalls.

## Benchmark Script
Run `python scripts/loadtest.py --self-test --devices 1000 --concurrency 50` (in-process simulation) or `--base-url https://<site> --token <token>` against live staging.

Latest `--self-test` run (1,000 simulated devices, concurrency 50): `errors=0`, `auth_rps=22234/s`, `p50=0.009ms`, `p95=0.012ms`, `push_chunks=5 ([200, 200, 200, 200, 200])`, `push_enqueue_ms=0.29ms`.
