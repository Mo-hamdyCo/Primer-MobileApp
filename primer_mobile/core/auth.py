"""Device-bound bearer and refresh-session support stored on Mobile Device."""

from __future__ import annotations

import hashlib
from typing import Any

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime


MOBILE_PREFIX = "/api/method/primer_mobile.api.v1."
REFRESH_GRACE_SECONDS = 300


def _digest(token: str) -> str:
	return hashlib.sha256(token.encode()).hexdigest()


def _bearer_token() -> str | None:
	authorization = frappe.get_request_header("Authorization") or ""
	if authorization.startswith("Bearer "):
		return authorization.removeprefix("Bearer ").strip()
	return None


def _rate_limit_check(bucket: str, key: str, limit: int = 30, window_seconds: int = 60) -> None:
	"""Best-effort cache rate limiter for auth endpoints."""
	try:
		cache_key = f"pm_rl:{bucket}:{key}"
		count = cint(frappe.cache.get_value(cache_key) or 0) + 1
		frappe.cache.set_value(cache_key, count, expires_in_sec=window_seconds)
		if count > limit:
			frappe.local.response.http_status_code = 429
			frappe.throw(_("Too many authentication attempts. Try again shortly."), exc=frappe.TooManyRequestsError, title="RATE_LIMITED")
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


def authenticate_mobile_bearer() -> None:
	"""Authenticate only our bearer tokens stored on Mobile Device (Redis hot-path cached)."""
	token = _bearer_token()
	if not token:
		return
	path = "/" + getattr(frappe.request, "path", "").lstrip("/")
	if not path.startswith(MOBILE_PREFIX):
		return
	if path.startswith(f"{MOBILE_PREFIX}admin."):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Mobile tokens cannot access this endpoint."), exc=frappe.PermissionError, title="FORBIDDEN")
	if path.endswith(("auth.issue_session", "auth.refresh")):
		return

	device_id = frappe.get_request_header("X-Device-Id")
	if not device_id:
		frappe.local.response.http_status_code = 401
		frappe.throw(_("X-Device-Id header is required."), exc=frappe.AuthenticationError, title="DEVICE_ID_REQUIRED")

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
			frappe.local.response.http_status_code = 401
			frappe.throw(_("Invalid access token."), exc=frappe.AuthenticationError, title="ACCESS_TOKEN_EXPIRED")
		dev = devices[0]

	if dev.device_id != device_id:
		frappe.local.response.http_status_code = 401
		frappe.throw(_("Device mismatch."), exc=frappe.AuthenticationError, title="DEVICE_MISMATCH")

	if not cint(dev.enabled):
		invalidate_token_cache(token_hash)
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Mobile device is blocked or disabled."), exc=frappe.PermissionError, title="DEVICE_BLOCKED")

	try:
		settings_doc = frappe.get_cached_doc("Primers Mobile Settings")
		site_epoch = cint(getattr(settings_doc, "session_epoch", None) or 1)
	except Exception:
		site_epoch = cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch") or 1)
	if dev.status != "ACTIVE" or cint(dev.session_epoch or 1) != site_epoch:
		invalidate_token_cache(token_hash)
		frappe.local.response.http_status_code = 401
		frappe.throw(_revoked_message(dev.status_reason), exc=frappe.AuthenticationError, title="SESSION_REVOKED")

	now = now_datetime()
	ttl_cache = 300
	if dev.access_expires_at:
		exp_dt = get_datetime(dev.access_expires_at)
		if exp_dt <= now:
			invalidate_token_cache(token_hash)
			frappe.local.response.http_status_code = 401
			frappe.throw(_("Mobile session has expired."), exc=frappe.AuthenticationError, title="ACCESS_TOKEN_EXPIRED")
		ttl_cache = max(1, min(int((exp_dt - now).total_seconds()), 300))

	if not cache_hit:
		if not frappe.db.get_value("User", dev.user, "enabled"):
			invalidate_token_cache(token_hash)
			frappe.local.response.http_status_code = 401
			frappe.throw(_("User account is disabled."), exc=frappe.AuthenticationError, title="SESSION_REVOKED")

		# Populate Redis hot-path cache on miss
		try:
			frappe.cache.set_value(
				cache_key,
				{
					"name": dev.name,
					"user": dev.user,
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
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	_rate_limit_check(
		"issue",
		f"{user}:{device_id}",
		limit=cint(getattr(settings, "login_rate_limit_per_minute", 30) or 30),
	)
	if not settings.enabled:
		frappe.throw(_("Mobile access is not enabled."), exc=frappe.PermissionError, title="FEATURE_DISABLED")

	from primer_mobile.core.access import resolve_profile

	if not resolve_profile(user):
		frappe.throw(_("You do not have mobile access."), exc=frappe.PermissionError, title="NO_PROFILE")
	if not device_id or len(device_id) > 140:
		frappe.throw(_("A valid device identifier is required."), exc=frappe.ValidationError, title="INVALID_DEVICE_ID")
	if platform not in {"ANDROID", "IOS"}:
		frappe.throw(_("Unsupported mobile platform."), exc=frappe.ValidationError, title="INVALID_PLATFORM")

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

	# Enforce unique (user, device_id)
	device = frappe.db.get_value(
		"Mobile Device",
		{"user": user, "device_id": device_id},
		["name", "enabled", "access_token_hash"],
		as_dict=True,
	)
	if device and not cint(device.enabled):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("This device has been revoked or blocked."), exc=frappe.PermissionError, title="DEVICE_BLOCKED")

	# Enforce max active devices per user (0 = unlimited)
	max_devices = cint(getattr(settings, "max_active_devices_per_user", 2))
	if max_devices > 0:
		other_active = frappe.get_all(
			"Mobile Device",
			filters={"user": user, "enabled": 1, "status": "ACTIVE", "device_id": ["!=", device_id]},
			fields=["name", "access_token_hash"],
			order_by="last_seen_at asc, creation asc",
		)
		limit_policy = getattr(settings, "device_limit_policy", "Revoke oldest") or "Revoke oldest"
		if limit_policy == "Block new" and len(other_active) >= max_devices:
			frappe.local.response.http_status_code = 403
			frappe.throw(_("Maximum active devices reached for this account."), exc=frappe.PermissionError, title="DEVICE_LIMIT")
		while len(other_active) >= max_devices:
			oldest = other_active.pop(0)
			try:
				from primer_mobile.notifications.emitter import emit

				emit(
					"session.revoked_elsewhere",
					user,
					target_device=oldest.name,
					enqueue=False,
					inline_timeout=4,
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
					"access_token_hash": "",
					"refresh_token_hash": "",
					"previous_refresh_token_hash": "",
					"previous_refresh_valid_until": None,
				},
				update_modified=False,
			)

	accept_lang = ""
	try:
		accept_lang = (frappe.get_request_header("Accept-Language") or "").split(",")[0].split("-")[0].strip().lower()[:10]
	except Exception:
		accept_lang = ""

	token_fields = {
		"platform": platform,
		"app_version_code": app_version_code,
		"device_name": device_name,
		"app_language": accept_lang or getattr(device, "app_language", None) or "en",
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
	if not refresh_token or not device_id:
		frappe.local.response.http_status_code = 401
		frappe.throw(_("Refresh token and device identifier are required."), exc=frappe.AuthenticationError, title="REFRESH_INVALID")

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
		frappe.local.response.http_status_code = 401
		frappe.throw(_("Invalid refresh token."), exc=frappe.AuthenticationError, title="REFRESH_INVALID")

	dev = devices[0]
	if dev.device_id != device_id:
		frappe.local.response.http_status_code = 401
		frappe.throw(_("Device identifier mismatch."), exc=frappe.AuthenticationError, title="REFRESH_INVALID")

	if not cint(dev.enabled):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Mobile device has been disabled or blocked."), exc=frappe.PermissionError, title="DEVICE_BLOCKED")

	site_epoch = cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch") or 1)
	if dev.status != "ACTIVE" or cint(dev.session_epoch or 1) != site_epoch:
		frappe.local.response.http_status_code = 401
		frappe.throw(_revoked_message(dev.status_reason), exc=frappe.AuthenticationError, title="SESSION_REVOKED")

	if used_previous:
		if not dev.previous_refresh_valid_until or get_datetime(dev.previous_refresh_valid_until) < now:
			# Token presented after grace period -> suspected replay; revoke session
			frappe.db.set_value(
				"Mobile Device",
				dev.name,
				{
					"status": "REVOKED",
					"status_reason": "REUSE_DETECTED",
					"revoked_at": now,
					"access_token_hash": "",
					"refresh_token_hash": "",
					"previous_refresh_token_hash": "",
					"previous_refresh_valid_until": None,
				},
				update_modified=False,
			)
			frappe.local.response.http_status_code = 401
			frappe.throw(_("Refresh token reuse detected. Please log in again."), exc=frappe.AuthenticationError, title="SESSION_REVOKED")

	if dev.refresh_expires_at and get_datetime(dev.refresh_expires_at) <= now:
		frappe.db.set_value(
			"Mobile Device",
			dev.name,
			{
				"status": "REVOKED",
				"status_reason": "REFRESH_EXPIRED",
				"revoked_at": now,
				"access_token_hash": "",
				"refresh_token_hash": "",
			},
			update_modified=False,
		)
		frappe.local.response.http_status_code = 401
		frappe.throw(_("Refresh session has expired."), exc=frappe.AuthenticationError, title="REFRESH_INVALID")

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
	session = getattr(frappe.local, "mobile_session", None)
	if session and frappe.db.exists("Mobile Device", session.get("device") or session.get("name")):
		target = session.get("device") or session.get("name")
		old_hash = frappe.db.get_value("Mobile Device", target, "access_token_hash")
		invalidate_token_cache(old_hash)
		frappe.db.set_value(
			"Mobile Device",
			target,
			{
				"status": "SIGNED_OUT",
				"status_reason": "USER_LOGOUT",
				"revoked_at": now_datetime(),
				"access_token_hash": "",
				"refresh_token_hash": "",
				"previous_refresh_token_hash": "",
				"previous_refresh_valid_until": None,
			},
			update_modified=False,
		)
