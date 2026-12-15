"""Device-bound bearer and refresh-session support stored on Mobile Device."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from typing import Any

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, cint, get_datetime, now_datetime

from primer_mobile.core.auth_log import log_auth_event
from primer_mobile.core.errors import make_error_response, raise_domain_error

MOBILE_PREFIX = "/api/method/primer_mobile.api.v1."
REFRESH_GRACE_SECONDS = 120
DEVICE_ACTIVE_WINDOW_DAYS = 30
_USER_CHECK_CACHE_TTL = 60


def _digest(token: str) -> str:
	return hashlib.sha256(token.encode()).hexdigest()


def _bearer_token() -> str | None:
	authorization = frappe.get_request_header("Authorization") or ""
	if authorization.startswith("Bearer "):
		return authorization.removeprefix("Bearer ").strip()
	return None


def _client_ip() -> str:
	try:
		ip = getattr(frappe.local, "request_ip", None)
		if ip:
			return str(ip)
		hdr = frappe.get_request_header("X-Forwarded-For") or frappe.get_request_header("X-Real-IP")
		if hdr:
			return hdr.split(",")[0].strip()
	except Exception:
		pass
	return "unknown"


def _clear_fcm_fields_on_device(device_name: str, *, clear_tokens: bool = True) -> None:
	"""Clear push token hash (and Password encrypted value if present) on a Mobile Device."""
	updates: dict[str, Any] = {"fcm_token_hash": "", "fcm_token_updated_at": None}
	if clear_tokens:
		updates.update(
			{
				"access_token_hash": "",
				"refresh_token_hash": "",
				"previous_refresh_token_hash": "",
				"previous_refresh_valid_until": None,
			}
		)
	try:
		frappe.db.set_value("Mobile Device", device_name, updates, update_modified=False)
	except Exception:
		pass
	try:
		if frappe.db.exists("Mobile Device", device_name):
			doc = frappe.get_doc("Mobile Device", device_name)
			if hasattr(doc, "set_password"):
				doc.set_password("fcm_token", "")
	except Exception:
		pass


@contextmanager
def _device_lock(user: str, device_id: str):
	"""Serialize concurrent logins / refreshes for the same (user, device_id) without swallowing body errors."""
	if callable(getattr(getattr(frappe, "db", None), "sql", None)):
		try:
			frappe.db.sql(
				"SELECT name FROM `tabMobile Device` WHERE user=%s AND device_id=%s FOR UPDATE",
				(user, device_id),
			)
		except Exception:
			pass
	cm = None
	try:
		from frappe.utils.synchronization import filelock

		lock_key = f"pm_dev_{hashlib.sha256(f'{user}:{device_id}'.encode()).hexdigest()[:16]}"
		candidate = filelock(lock_key, timeout=5)
		candidate.__enter__()
		cm = candidate
	except Exception:
		cm = None
	try:
		yield
	finally:
		if cm is not None:
			try:
				cm.__exit__(None, None, None)
			except Exception:
				pass


def check_login_rate_limit(ip: str, username: str, limit: int = 20, window_seconds: int = 60) -> None:
	"""I9: Count ONLY failed logins keyed by (IP, username); raise structured 429 on excess."""
	try:
		key = f"pm_fail:{ip}:{username}"
		count = cint(frappe.cache.get_value(key) or 0)
		if count >= max(1, cint(limit)):
			log_auth_event(step="login", outcome="rejected", code="LOGIN_RATE_LIMITED", user=username)
			raise_domain_error(
				"LOGIN_RATE_LIMITED",
				http_status_code=429,
				exc_cls=frappe.TooManyRequestsError,
				details={"retry_after_seconds": window_seconds},
				retry_after_seconds=window_seconds,
			)
	except frappe.TooManyRequestsError:
		raise
	except Exception:
		pass


def record_login_failure(ip: str, username: str, window_seconds: int = 60) -> int:
	"""Record one failed login attempt for (ip, username)."""
	try:
		key = f"pm_fail:{ip}:{username}"
		count = cint(frappe.cache.get_value(key) or 0) + 1
		frappe.cache.set_value(key, count, expires_in_sec=window_seconds)
		return count
	except Exception:
		return 0


def clear_login_failures(ip: str, username: str) -> None:
	try:
		frappe.cache.delete_value(f"pm_fail:{ip}:{username}")
	except Exception:
		pass


def _rate_limit_check(bucket: str, key: str, limit: int = 30, window_seconds: int = 60) -> None:
	"""Best-effort generic cache rate limiter (for refresh / checkin / test_push)."""
	try:
		cache_key = f"pm_rl:{bucket}:{key}"
		count = cint(frappe.cache.get_value(cache_key) or 0) + 1
		frappe.cache.set_value(cache_key, count, expires_in_sec=window_seconds)
		if count > limit:
			raise_domain_error(
				"LOGIN_RATE_LIMITED",
				http_status_code=429,
				exc_cls=frappe.TooManyRequestsError,
				details={"retry_after_seconds": window_seconds},
				retry_after_seconds=window_seconds,
			)
	except frappe.TooManyRequestsError:
		raise
	except Exception:
		pass


def _revoked_message(status_reason: str | None) -> str:
	if status_reason == "DEVICE_LIMIT":
		return _("تم تسجيل الدخول من جهاز آخر")
	return _("Mobile session has been revoked.")


def invalidate_token_cache(token_hash: str | None) -> None:
	"""Invalidate cached session metadata for an access token hash."""
	if token_hash:
		try:
			frappe.cache.delete_value(f"pm:auth:{token_hash}")
		except Exception:
			pass


def _get_cached_user_state(user: str) -> dict[str, Any]:
	"""I8: Check user.enabled and Employee status with <= 60s Redis cache."""
	cache_key = f"pm:usrstate:{user}"
	try:
		cached = frappe.cache.get_value(cache_key)
		if isinstance(cached, dict) and "user_enabled" in cached:
			return cached
	except Exception:
		pass

	user_enabled = cint(frappe.db.get_value("User", user, "enabled") or 0)
	emp_status = None
	emp_name = None
	try:
		emp_rows = frappe.get_all(
			"Employee",
			filters={"user_id": user},
			fields=["name", "status"],
			order_by="modified desc",
			limit_page_length=1,
		)
		if emp_rows:
			emp_name = emp_rows[0].get("name")
			emp_status = emp_rows[0].get("status")
	except Exception:
		pass

	state = {"user_enabled": bool(user_enabled), "employee": emp_name, "employee_status": emp_status}
	try:
		frappe.cache.set_value(cache_key, state, expires_in_sec=_USER_CHECK_CACHE_TTL)
	except Exception:
		pass
	return state


def authenticate_mobile_bearer() -> None:
	"""Authenticate only our bearer tokens stored on Mobile Device (Redis hot-path cached)."""
	token = _bearer_token()
	if not token:
		return
	path = "/" + getattr(frappe.request, "path", "").lstrip("/")
	if not path.startswith(MOBILE_PREFIX):
		return
	if path.startswith(f"{MOBILE_PREFIX}admin."):
		raise_domain_error("DEVICE_BLOCKED", http_status_code=403, exc_cls=frappe.PermissionError)
	if path.endswith(("auth.issue_session", "auth.refresh")):
		return

	device_id = frappe.get_request_header("X-Device-Id")
	if not device_id:
		raise_domain_error("ACCESS_TOKEN_EXPIRED", http_status_code=401, exc_cls=frappe.AuthenticationError)

	token_hash = _digest(token)
	cache_key = f"pm:auth:{token_hash}"
	dev = None
	cache_hit = False
	try:
		cached = frappe.cache.get_value(cache_key)
		if isinstance(cached, dict) and cached.get("name"):
			dev = frappe._dict(cached)
			cache_hit = True
	except Exception:
		dev = None

	if not dev:
		devices = frappe.get_all(
			"Mobile Device",
			filters={"access_token_hash": token_hash},
			fields=[
				"name",
				"user",
				"employee",
				"device_id",
				"enabled",
				"status",
				"status_reason",
				"access_expires_at",
				"session_epoch",
				"last_seen_at",
			],
			limit_page_length=1,
		)
		if not devices:
			raise_domain_error("ACCESS_TOKEN_EXPIRED", http_status_code=401, exc_cls=frappe.AuthenticationError)
		dev = devices[0]

	if dev.device_id != device_id:
		raise_domain_error("ACCESS_TOKEN_EXPIRED", http_status_code=401, exc_cls=frappe.AuthenticationError)

	if not cint(dev.enabled):
		invalidate_token_cache(token_hash)
		raise_domain_error("DEVICE_BLOCKED", http_status_code=403, exc_cls=frappe.PermissionError)

	try:
		settings_doc = frappe.get_cached_doc("Primers Mobile Settings")
		site_epoch = cint(getattr(settings_doc, "session_epoch", None) or 1)
	except Exception:
		site_epoch = cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch") or 1)

	if dev.status != "ACTIVE" or cint(dev.session_epoch or 1) != site_epoch:
		invalidate_token_cache(token_hash)
		raise_domain_error(
			"SESSION_REVOKED",
			http_status_code=401,
			exc_cls=frappe.AuthenticationError,
			message_override_ar=_revoked_message(dev.get("status_reason")),
		)

	now = now_datetime()
	ttl_cache = 60
	if dev.access_expires_at:
		exp_dt = get_datetime(dev.access_expires_at)
		if exp_dt <= now:
			invalidate_token_cache(token_hash)
			raise_domain_error("ACCESS_TOKEN_EXPIRED", http_status_code=401, exc_cls=frappe.AuthenticationError)
		ttl_cache = max(1, min(int((exp_dt - now).total_seconds()), 60))

	# I8: Check User.enabled and Employee status (<= 60s cached); zero DB queries on bearer cache hit
	if cache_hit:
		usr_state = None
		try:
			cached_u = frappe.cache.get_value(f"pm:user_state:{dev.user}")
			if isinstance(cached_u, dict) and "user_enabled" in cached_u:
				usr_state = cached_u
		except Exception:
			pass
		if not usr_state:
			usr_state = {
				"user_enabled": bool(cint(dev.get("user_enabled", 1))),
				"employee": dev.get("employee"),
				"employee_status": dev.get("employee_status"),
			}
	else:
		usr_state = _get_cached_user_state(dev.user)

	if not usr_state.get("user_enabled"):
		invalidate_token_cache(token_hash)
		raise_domain_error("USER_DISABLED", http_status_code=403, exc_cls=frappe.PermissionError)

	if usr_state.get("employee") and usr_state.get("employee_status") == "Left":
		invalidate_token_cache(token_hash)
		raise_domain_error("NO_EMPLOYEE", http_status_code=403, exc_cls=frappe.PermissionError)

	if not cache_hit:
		try:
			frappe.cache.set_value(
				cache_key,
				{
					"name": dev.name,
					"user": dev.user,
					"employee": dev.get("employee"),
					"user_enabled": bool(usr_state.get("user_enabled", True)),
					"employee_status": usr_state.get("employee_status"),
					"device_id": dev.device_id,
					"enabled": cint(dev.enabled),
					"status": dev.status,
					"status_reason": dev.status_reason,
					"access_expires_at": str(dev.access_expires_at or ""),
					"session_epoch": cint(dev.session_epoch or 1),
					"last_seen_at": str(dev.last_seen_at or ""),
				},
				expires_in_sec=ttl_cache,
			)
		except Exception:
			pass

	form_dict = frappe.local.form_dict
	frappe.set_user(dev.user)
	frappe.local.form_dict = form_dict
	frappe.local.mobile_session = frappe._dict(
		{
			"name": dev.name,
			"device": dev.name,
			"device_id": dev.device_id,
			"user": dev.user,
		}
	)

	# Throttle last_seen_at & app_language DB writes to at most once every 5 minutes (300s)
	if not dev.last_seen_at or (now - get_datetime(dev.last_seen_at)).total_seconds() >= 300:
		updates: dict[str, Any] = {"last_seen_at": now}
		try:
			accept_lang = frappe.get_request_header("Accept-Language") or ""
			if accept_lang:
				updates["app_language"] = accept_lang.split(",")[0].split("-")[0].strip().lower()[:10]
		except Exception:
			pass
		frappe.db.set_value("Mobile Device", dev.name, updates, update_modified=False)


def issue_session(
	user: str,
	device_id: str,
	platform: str,
	app_version_code: int | None,
	device_name: str | None = None,
) -> dict[str, Any]:
	"""Exchange an authenticated native session for device-bound mobile tokens (I1–I6, I9)."""
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	ip = _client_ip()
	rate_limit = cint(getattr(settings, "login_rate_limit_per_minute", 20) or 20)
	check_login_rate_limit(ip, user, limit=rate_limit)

	# L1: Settings gates
	if not cint(getattr(settings, "enabled", 1)):
		log_auth_event(step="issue_session", outcome="rejected", code="SERVICE_DISABLED", user=user, device_id=device_id)
		raise_domain_error("SERVICE_DISABLED", http_status_code=403, exc_cls=frappe.PermissionError)

	if cint(getattr(settings, "maintenance_mode", 0)):
		log_auth_event(step="issue_session", outcome="rejected", code="MAINTENANCE", user=user, device_id=device_id)
		raise_domain_error(
			"MAINTENANCE",
			http_status_code=503,
			exc_cls=frappe.PermissionError,
			message_override_ar=getattr(settings, "maintenance_message_ar", None) or None,
			message_override_en=getattr(settings, "maintenance_message_en", None) or None,
		)

	parsed_ver = cint(app_version_code) if app_version_code not in (None, "") else None
	min_ver = cint(getattr(settings, "min_version_code", 1) or 1)
	if parsed_ver is not None and parsed_ver > 0 and parsed_ver < min_ver:
		log_auth_event(step="issue_session", outcome="rejected", code="UPDATE_REQUIRED", user=user, device_id=device_id)
		raise_domain_error(
			"UPDATE_REQUIRED",
			http_status_code=426,
			exc_cls=frappe.ValidationError,
			details={"min_version_code": min_ver, "app_version_code": parsed_ver},
		)

	# L5: User & Profile gates
	if not cint(frappe.db.get_value("User", user, "enabled") or 0):
		record_login_failure(ip, user)
		log_auth_event(step="issue_session", outcome="rejected", code="USER_DISABLED", user=user, device_id=device_id)
		raise_domain_error("USER_DISABLED", http_status_code=403, exc_cls=frappe.PermissionError)

	from primer_mobile.core.access import get_employee, resolve_profile

	profile = resolve_profile(user)
	if not profile:
		log_auth_event(step="issue_session", outcome="rejected", code="NO_PROFILE", user=user, device_id=device_id)
		raise_domain_error("NO_PROFILE", http_status_code=403, exc_cls=frappe.PermissionError)

	employee = get_employee(user)
	if not device_id or len(str(device_id)) > 140:
		log_auth_event(step="issue_session", outcome="rejected", code="INVALID_DEVICE_ID", user=user, device_id=device_id)
		raise_domain_error("INVALID_DEVICE_ID", http_status_code=400, exc_cls=frappe.ValidationError)

	norm_platform = (platform or "ANDROID").strip().upper()
	if norm_platform not in {"ANDROID", "IOS"}:
		log_auth_event(step="issue_session", outcome="rejected", code="INVALID_PLATFORM", user=user, device_id=device_id)
		raise_domain_error("INVALID_PLATFORM", http_status_code=400, exc_cls=frappe.ValidationError)

	device_name = (device_name or "")[:140]
	now = now_datetime()
	site_epoch = cint(settings.session_epoch or 1)

	access_token = frappe.generate_hash(length=64)
	refresh_token = frappe.generate_hash(length=64)

	ttl_min = cint(settings.access_token_ttl_minutes) or 60
	access_expires = add_to_date(now, minutes=ttl_min)

	session_policy = getattr(settings, "session_policy", None) or "Until revoked"
	ttl_days = cint(settings.refresh_token_ttl_days)
	refresh_expires = (
		add_to_date(now, days=ttl_days)
		if (session_policy == "Expire after N days" and ttl_days > 0) or (session_policy != "Until revoked" and ttl_days > 0)
		else None
	)

	accept_lang = ""
	try:
		accept_lang = (frappe.get_request_header("Accept-Language") or "").split(",")[0].split("-")[0].strip().lower()[:10]
	except Exception:
		accept_lang = ""

	# I1 & I2: Serialized upsert per (user, device_id) BEFORE device limit check
	with _device_lock(user, device_id):
		device = frappe.db.get_value(
			"Mobile Device",
			{"user": user, "device_id": device_id},
			["name", "enabled", "access_token_hash", "app_language"],
			as_dict=True,
		)
		if device and not cint(device.enabled):
			log_auth_event(step="issue_session", outcome="rejected", code="DEVICE_BLOCKED", user=user, device_id=device_id)
			raise_domain_error("DEVICE_BLOCKED", http_status_code=403, exc_cls=frappe.PermissionError)

		# I5 & I6: Device limit counts ONLY OTHER enabled, ACTIVE devices seen within DEVICE_ACTIVE_WINDOW_DAYS (30d)
		max_devices = cint(getattr(settings, "max_active_devices_per_user", 2))
		limit_policy = (getattr(settings, "device_limit_policy", None) or "Revoke oldest").strip()
		if max_devices > 0 and limit_policy.lower() != "unlimited":
			active_cutoff = add_days(now, -DEVICE_ACTIVE_WINDOW_DAYS)
			other_active = frappe.get_all(
				"Mobile Device",
				filters={
					"user": user,
					"enabled": 1,
					"status": "ACTIVE",
					"device_id": ["!=", device_id],
					"last_seen_at": [">=", active_cutoff],
				},
				fields=["name", "device_name", "access_token_hash"],
				order_by="last_seen_at asc, creation asc",
			)
			if limit_policy == "Block new" and len(other_active) >= max_devices:
				active_names = [d.get("device_name") or d.get("name") for d in other_active]
				log_auth_event(step="issue_session", outcome="rejected", code="DEVICE_LIMIT_REACHED", user=user, device_id=device_id)
				raise_domain_error(
					"DEVICE_LIMIT_REACHED",
					http_status_code=403,
					exc_cls=frappe.PermissionError,
					details={"active_devices": active_names, "max_active_devices_per_user": max_devices},
				)
			while len(other_active) >= max_devices:
				oldest = other_active.pop(0)
				try:
					from primer_mobile.notifications.emitter import emit

					emit(
						"session.revoked_elsewhere",
						user,
						target_device=oldest.name,
						enqueue=False,
						inline_timeout=3,
					)
				except Exception:
					frappe.log_error(title="Primers Mobile: session.revoked_elsewhere push failed")
				invalidate_token_cache(oldest.get("access_token_hash"))
				frappe.db.set_value(
					"Mobile Device",
					oldest.name,
					{
						"status": "REVOKED",
						"status_reason": "DEVICE_LIMIT",
						"revoked_at": now,
					},
					update_modified=False,
				)
				_clear_fcm_fields_on_device(oldest.name, clear_tokens=False)

		token_fields = {
			"employee": employee["name"] if employee else None,
			"platform": norm_platform,
			"app_version_code": parsed_ver,
			"device_name": device_name,
			"app_language": accept_lang or (device.get("app_language") if device else None) or "en",
			"status": "ACTIVE",
			"status_reason": "",
			"access_token_hash": _digest(access_token),
			"refresh_token_hash": _digest(refresh_token),
			"access_expires_at": access_expires,
			"refresh_expires_at": refresh_expires,
			"previous_refresh_token_hash": "",
			"previous_refresh_valid_until": None,
			"session_epoch": site_epoch,
			"session_started_at": now,
			"last_seen_at": now,
			"last_refresh_at": now,
			"revoked_at": None,
		}

		if not device:
			device_doc = frappe.get_doc(
				{
					"doctype": "Mobile Device",
					"user": user,
					"device_id": device_id,
					"enabled": 1,
					**token_fields,
				}
			)
			device_doc.insert(ignore_permissions=True)
		else:
			invalidate_token_cache(device.get("access_token_hash"))
			frappe.db.set_value("Mobile Device", device.name, token_fields, update_modified=False)

	clear_login_failures(ip, user)
	log_auth_event(step="issue_session", outcome="ok", code="OK", user=user, device_id=device_id)
	return {
		"access_token": access_token,
		"refresh_token": refresh_token,
		"access_expires_at": access_expires.isoformat() + "Z" if hasattr(access_expires, "isoformat") else str(access_expires),
		"refresh_expires_at": (
			refresh_expires.isoformat() + "Z"
			if (refresh_expires and hasattr(refresh_expires, "isoformat"))
			else (str(refresh_expires) if refresh_expires else None)
		),
		"device_id": device_id,
	}


def rotate_refresh_session(refresh_token: str, device_id: str) -> dict[str, Any]:
	"""I7: Rotate tokens per device with 120s grace window & REUSE_DETECTED revocation."""
	if not refresh_token or not device_id:
		log_auth_event(step="refresh", outcome="rejected", code="REFRESH_INVALID", device_id=device_id)
		raise_domain_error("REFRESH_INVALID", http_status_code=401, exc_cls=frappe.AuthenticationError)

	_rate_limit_check("refresh", device_id)
	token_hash = _digest(refresh_token)
	now = now_datetime()

	fields = [
		"name",
		"user",
		"device_id",
		"enabled",
		"status",
		"status_reason",
		"access_token_hash",
		"refresh_token_hash",
		"refresh_expires_at",
		"previous_refresh_token_hash",
		"previous_refresh_valid_until",
		"session_epoch",
	]

	devices = frappe.get_all("Mobile Device", filters={"refresh_token_hash": token_hash}, fields=fields, limit_page_length=1)
	used_previous = False
	if not devices:
		devices = frappe.get_all(
			"Mobile Device",
			filters={"previous_refresh_token_hash": token_hash},
			fields=fields,
			limit_page_length=1,
		)
		used_previous = bool(devices)

	if not devices:
		log_auth_event(step="refresh", outcome="rejected", code="REFRESH_INVALID", device_id=device_id)
		raise_domain_error("REFRESH_INVALID", http_status_code=401, exc_cls=frappe.AuthenticationError)

	dev = devices[0]
	if dev.device_id != device_id:
		log_auth_event(step="refresh", outcome="rejected", code="REFRESH_INVALID", user=dev.user, device_id=device_id)
		raise_domain_error("REFRESH_INVALID", http_status_code=401, exc_cls=frappe.AuthenticationError)

	with _device_lock(dev.user, dev.device_id):
		if not cint(dev.enabled):
			log_auth_event(step="refresh", outcome="rejected", code="DEVICE_BLOCKED", user=dev.user, device_id=device_id)
			raise_domain_error("DEVICE_BLOCKED", http_status_code=403, exc_cls=frappe.PermissionError)

		site_epoch = cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch") or 1)
		if dev.status != "ACTIVE" or cint(dev.session_epoch or 1) != site_epoch:
			log_auth_event(step="refresh", outcome="rejected", code="SESSION_REVOKED", user=dev.user, device_id=device_id)
			raise_domain_error(
				"SESSION_REVOKED",
				http_status_code=401,
				exc_cls=frappe.AuthenticationError,
				message_override_ar=_revoked_message(dev.get("status_reason")),
			)

		usr_state = _get_cached_user_state(dev.user)
		if not usr_state.get("user_enabled"):
			log_auth_event(step="refresh", outcome="rejected", code="USER_DISABLED", user=dev.user, device_id=device_id)
			raise_domain_error("USER_DISABLED", http_status_code=403, exc_cls=frappe.PermissionError)
		if usr_state.get("employee") and usr_state.get("employee_status") == "Left":
			log_auth_event(step="refresh", outcome="rejected", code="NO_EMPLOYEE", user=dev.user, device_id=device_id)
			raise_domain_error("NO_EMPLOYEE", http_status_code=403, exc_cls=frappe.PermissionError)

		if used_previous:
			if not dev.previous_refresh_valid_until or get_datetime(dev.previous_refresh_valid_until) < now:
				invalidate_token_cache(dev.get("access_token_hash"))
				frappe.db.set_value(
					"Mobile Device",
					dev.name,
					{
						"status": "REVOKED",
						"status_reason": "REUSE_DETECTED",
						"revoked_at": now,
					},
					update_modified=False,
				)
				_clear_fcm_fields_on_device(dev.name, clear_tokens=False)
				log_auth_event(step="refresh", outcome="rejected", code="SESSION_REVOKED", user=dev.user, device_id=device_id)
				raise_domain_error("SESSION_REVOKED", http_status_code=401, exc_cls=frappe.AuthenticationError)

		if dev.refresh_expires_at and get_datetime(dev.refresh_expires_at) <= now:
			invalidate_token_cache(dev.get("access_token_hash"))
			frappe.db.set_value(
				"Mobile Device",
				dev.name,
				{
					"status": "REVOKED",
					"status_reason": "REFRESH_EXPIRED",
					"revoked_at": now,
				},
				update_modified=False,
			)
			_clear_fcm_fields_on_device(dev.name, clear_tokens=True)
			log_auth_event(step="refresh", outcome="rejected", code="REFRESH_INVALID", user=dev.user, device_id=device_id)
			raise_domain_error("REFRESH_INVALID", http_status_code=401, exc_cls=frappe.AuthenticationError)

		invalidate_token_cache(dev.get("access_token_hash"))
		settings = frappe.get_cached_doc("Primers Mobile Settings")
		new_access = frappe.generate_hash(length=64)
		new_refresh = frappe.generate_hash(length=64)

		ttl_min = cint(settings.access_token_ttl_minutes) or 60
		access_expires = add_to_date(now, minutes=ttl_min)

		ttl_days = cint(settings.refresh_token_ttl_days)
		refresh_expires = add_to_date(now, days=ttl_days) if ttl_days > 0 else None

		frappe.db.set_value(
			"Mobile Device",
			dev.name,
			{
				"access_token_hash": _digest(new_access),
				"access_expires_at": access_expires,
				"refresh_token_hash": _digest(new_refresh),
				"refresh_expires_at": refresh_expires,
				"previous_refresh_token_hash": dev.refresh_token_hash,
				"previous_refresh_valid_until": add_to_date(now, seconds=REFRESH_GRACE_SECONDS),
				"last_seen_at": now,
				"last_refresh_at": now,
			},
			update_modified=False,
		)

	log_auth_event(step="refresh", outcome="ok", code="OK", user=dev.user, device_id=device_id)
	return {
		"access_token": new_access,
		"refresh_token": new_refresh,
		"access_expires_at": access_expires.isoformat() + "Z" if hasattr(access_expires, "isoformat") else str(access_expires),
		"refresh_expires_at": (
			refresh_expires.isoformat() + "Z"
			if (refresh_expires and hasattr(refresh_expires, "isoformat"))
			else (str(refresh_expires) if refresh_expires else None)
		),
		"device_id": device_id,
	}


def revoke_current_session() -> None:
	"""I3 & I4: Log out ONLY this device, clearing its session hashes and FCM token."""
	session = getattr(frappe.local, "mobile_session", None)
	target = (session.get("device") or session.get("name")) if session else None
	if target and frappe.db.exists("Mobile Device", target):
		old_hash = frappe.db.get_value("Mobile Device", target, "access_token_hash")
		invalidate_token_cache(old_hash)
		frappe.db.set_value(
			"Mobile Device",
			target,
			{
				"status": "SIGNED_OUT",
				"status_reason": "USER_LOGOUT",
				"revoked_at": now_datetime(),
			},
			update_modified=False,
		)
		_clear_fcm_fields_on_device(target, clear_tokens=True)
		log_auth_event(
			step="logout",
			outcome="ok",
			code="OK",
			user=session.get("user"),
			device_id=session.get("device_id"),
		)
