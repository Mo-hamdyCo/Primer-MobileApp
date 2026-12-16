# Investigation: Empty Desk Error Log & `RuntimeError: object is not bound`

## 1. Is `primer_mobile` Causing `RuntimeError: object is not bound`?

**Verdict: NO — proven by inspection of hooks, auth middleware, and Frappe v15 core.**

### Evidence in `primer_mobile`
- `primer_mobile/hooks.py`:
  - `before_request`: not defined (commented out at line 255).
  - `after_request`: not defined (commented out at line 256).
  - `auth_hooks`: only `primer_mobile.core.auth.authenticate_mobile_bearer` (line 290).
- `primer_mobile/core/auth.py` (`authenticate_mobile_bearer`):
  - Exits immediately if no `Authorization: Bearer ...` header (`line 206`) or if path does not start with `/api/method/primer_mobile.api.v1.` (`line 209`).
  - Runs inside `frappe.auth.validate_auth()` (`apps/frappe/frappe/app.py:144`), strictly **after** `init_request(request)` (`app.py:142`) has initialized `frappe.local` and connected `frappe.db`.
  - Preserves `frappe.local.form_dict` across `frappe.set_user(dev.user)` (lines 341–343), mirroring Frappe's own `validate_oauth` (`apps/frappe/frappe/auth.py:657-678`).
- Across the entire `primer_mobile/` codebase, there are zero calls to `frappe.destroy()` or `frappe.init()` at request time, and zero `del frappe.local.*` operations.

---

## 2. Actual Cause of `RuntimeError: object is not bound` (`web.error.log`)

Observed in Frappe core (`apps/frappe/frappe/app.py` & `apps/frappe/frappe/__init__.py`):

1. `frappe.db` is a Werkzeug `LocalProxy("db")` (`frappe/__init__.py:182`).
2. Inside `application(request)` -> `init_request(request)` (`app.py:214-246`), `frappe.init()` binds `local.conf`, `local.session`, `local.response`, `local.flags`, **while `local.db` is NOT bound until `frappe.connect()` (`frappe/__init__.py:288`)**.
3. If `init_request(request)` raises **before** `frappe.connect()` completes — for example:
   - An unrecognized/malformed HTTP `Host` header causing `ValueError("Invalid site name ...")` at `frappe/__init__.py:206`, or
   - A transient MariaDB connection failure in `frappe.connect()`,
   execution jumps to `handle_exception(e)` (`app.py:180-181`).
4. `handle_exception(e)` evaluates `allow_traceback = frappe.get_system_settings("allow_error_traceback") if frappe.db else False` (`app.py:370`) and `log_error_snapshot(e)` (`app.py:439`). Evaluating truthiness (`bool(frappe.db)`) on an unbound `LocalProxy` raises `RuntimeError: object is not bound` directly in `web.error.log`.
5. This typically comes from bots/scanners hitting the raw server IP or unmapped `Host` headers, unrelated to `primer_mobile` API requests.

---

## 3. Why `register_push_token` 500s Appeared in `web.log` / Nginx but Desk `Error Log` Was Empty

Observed in Frappe core (`apps/frappe/frappe/app.py:438-439`, `apps/frappe/frappe/utils/error.py:73-87`, `apps/frappe/frappe/deferred_insert.py:15-51`):

1. When an unhandled HTTP 500 occurs in an API call, `frappe/app.py:438-439` calls `log_error_snapshot(e)`.
2. `log_error_snapshot(e)` calls `log_error(title=str(exception), defer_insert=True)` (`frappe/utils/error.py:86`).
3. Because `defer_insert=True`, Frappe does **NOT** insert a row into MariaDB `tabError Log` during the request; instead `error_log.deferred_insert()` (`frappe/model/document.py:1841-1853`) pushes the record into Redis list `insert_queue_for_Error Log` (`frappe/deferred_insert.py:22`).
4. Queued `Error Log` records are only written to MariaDB periodically by `frappe.deferred_insert.save_to_db` via the scheduler/background worker (`frappe/deferred_insert.py:28-44`).
5. **Therefore**, if the site scheduler is disabled/paused, workers are stalled, or Redis was flushed before `save_to_db` ran, Desk **Error Log** remains empty even though Nginx logged HTTP 500 and `web.log` recorded the traceback.

### Live Verification Commands on `v15`
```bash
# Check scheduler status & worker queues
bench --site v15 doctor
# Inspect pending deferred Error Log items in Redis
bench --site v15 console <<< 'import frappe; print("queued:", frappe.cache.llen("insert_queue_for_Error Log"))'
# Flush queued Error Logs into Desk immediately
bench --site v15 execute frappe.deferred_insert.save_to_db
```
