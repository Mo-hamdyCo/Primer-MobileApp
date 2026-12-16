"""Desk-only administration and diagnostic endpoints.

SECURITY REQUIREMENT:
These endpoints are NEVER exposed to mobile Bearer tokens.
They require an active Frappe session with System Manager, Mobile Admin, or HR Manager role.
"""

from __future__ import annotations

import json
import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, now_datetime

from primer_mobile.core.auth import invalidate_token_cache


def _require_admin(*, allow_hr: bool = False) -> None:
	"""Enforce that the caller has System Manager, Mobile Admin, or (optionally) HR Manager role."""
	if frappe.session.user == "Guest":
		frappe.throw(_("Authentication is required."), frappe.AuthenticationError)

	roles = set(frappe.get_roles())
	allowed = {"System Manager", "Mobile Admin"}
	if allow_hr:
		allowed.add("HR Manager")
	if not (roles & allowed):
		frappe.throw(_("Administrator permissions required."), frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def test_fcm_configuration() -> dict:
	"""Validate that Firebase credentials can be parsed and authenticated."""
	_require_admin()
	from primer_mobile.notifications.fcm import validate_fcm_credentials

	res = validate_fcm_credentials()
	return {"ok": bool(res.get("ok")), "code": res.get("code"), "message": res.get("message")}


@frappe.whitelist(methods=["POST"])
def parse_google_services_file(file_url: str, preferred_package: str = "com.primers.hr") -> dict:
	"""Parse an attached Firebase google-services.json file and return client settings."""
	_require_admin()
	from primer_mobile.notifications.fcm import load_google_services_from_file_url

	parsed = load_google_services_from_file_url(file_url, preferred_package=preferred_package)
	return {"ok": True, **parsed}


@frappe.whitelist(methods=["GET", "POST"])
def fcm_health() -> dict:
	"""Return live FCM health stats computed from Mobile Push Log (F10)."""
	_require_admin(allow_hr=True)
	from primer_mobile.notifications.dispatcher import is_fcm_config_blocked

	since_24h = add_days(now_datetime(), -1)
	settings = frappe.get_single("Primers Mobile Settings")
	proj = (getattr(settings, "firebase_project_id", None) or "").strip()
	try:
		has_sa = bool(settings.get_password("firebase_service_account", raise_exception=False))
	except Exception:
		has_sa = False

	sent_24h = 0
	failed_24h = 0
	skipped_24h = 0
	last_success_at = None
	last_error_code = None
	last_error_at = None

	if frappe.db.table_exists("Mobile Push Log"):
		sent_24h = cint(frappe.db.count("Mobile Push Log", {"status": "SENT", "creation": [">=", since_24h]}))
		failed_24h = cint(frappe.db.count("Mobile Push Log", {"status": "FAILED", "creation": [">=", since_24h]}))
		skipped_24h = cint(frappe.db.count("Mobile Push Log", {"status": "SKIPPED", "creation": [">=", since_24h]}))

		last_ok = frappe.get_all(
			"Mobile Push Log",
			filters={"status": "SENT"},
			fields=["sent_at", "creation"],
			order_by="sent_at desc, creation desc",
			limit_page_length=1,
		)
		if last_ok:
			last_success_at = str(last_ok[0].get("sent_at") or last_ok[0].get("creation") or "")

		last_err = frappe.get_all(
			"Mobile Push Log",
			filters={"status": "FAILED"},
			fields=["error_code", "creation"],
			order_by="creation desc",
			limit_page_length=1,
		)
		if last_err:
			last_error_code = last_err[0].get("error_code")
			last_error_at = str(last_err[0].get("creation") or "")

	blocked = is_fcm_config_blocked()
	return {
		"ok": bool(proj and has_sa and not blocked),
		"push_enabled": bool(cint(getattr(settings, "push_enabled", 0))),
		"project_id": proj,
		"service_account_configured": has_sa,
		"config_blocked": blocked,
		"last_success_at": last_success_at,
		"last_error_code": last_error_code,
		"last_error_at": last_error_at,
		"sent_24h": sent_24h,
		"failed_24h": failed_24h,
		"skipped_24h": skipped_24h,
	}


@frappe.whitelist(methods=["POST"])
def fcm_test(device_name: str | None = None, user: str | None = None, validate_only: int = 0) -> dict:
	"""Validate FCM config/payload (validate_only=1) or send real test.push to device/user (F8)."""
	_require_admin(allow_hr=True)
	from primer_mobile.notifications.fcm import (
		FCMError,
		build_data_payload,
		readable_fcm_error,
		send_hybrid_message,
		validate_fcm_credentials,
	)

	if cint(validate_only):
		cred = validate_fcm_credentials()
		if not cred.get("ok"):
			return cred
		# If a sample device token exists, also run FCM HTTP v1 validate_only=True against API
		sample_dev = None
		if device_name and frappe.db.exists("Mobile Device", device_name):
			sample_dev = device_name
		else:
			devs = frappe.get_all(
				"Mobile Device",
				filters={"enabled": 1, "status": "ACTIVE", "fcm_token_hash": ["!=", ""]},
				pluck="name",
				limit_page_length=1,
			)
			sample_dev = devs[0] if devs else None
		if sample_dev:
			try:
				tok = frappe.get_doc("Mobile Device", sample_dev).get_password("fcm_token", raise_exception=False)
				if tok:
					send_hybrid_message(
						tok,
						title="Validate",
						body="Validate only check",
						data=build_data_payload(nid="VALIDATE", event="test.push", cat="system", route="/notifications", ts=str(now_datetime())),
						category_key="system",
						ttl_seconds=60,
						validate_only=True,
						timeout=8,
					)
					cred["message"] = f"{cred['message']} Dry-run API validate_only succeeded."
			except FCMError as exc:
				if exc.code in ("UNREGISTERED", "INVALID_ARGUMENT_TOKEN"):
					cred["message"] = f"{cred['message']} (Sample token on {sample_dev} was {exc.code}, auth itself passed)."
				else:
					return {"ok": False, "code": exc.code, "message": readable_fcm_error(exc.code, str(exc))}
		return cred

	return send_test_push(device_name=device_name, user=user)


@frappe.whitelist(methods=["POST"])
def send_test_push(device_name: str | None = None, user: str | None = None) -> dict:
	"""Send an immediate test push notification to a device or all active devices of a user."""
	_require_admin(allow_hr=True)

	from primer_mobile.notifications.emitter import emit

	target_user = user
	if not target_user and device_name:
		target_user = frappe.db.get_value("Mobile Device", device_name, "user")

	if not target_user:
		frappe.throw(_("Target User or Device Name is required."), frappe.ValidationError)

	res = emit(
		"test.push",
		target_user,
		context={"timestamp": str(now_datetime())[:19]},
		target_device=device_name,
		enqueue=False,
		inline_timeout=8,
	)
	logs = res.get("push_results") or []
	first_err = next((r.get("error_message") for r in logs if r.get("status") != "SENT" and r.get("error_message")), None)

	return {
		"ok": any(r.get("status") == "SENT" for r in logs) or bool(res.get("notification_ids")),
		"notification": (res.get("notification_ids") or [None])[0],
		"logs": logs,
		"message": first_err or _("Test notification dispatched to {0} device(s).").format(len(logs)),
	}


@frappe.whitelist(methods=["GET", "POST"])
def preview_bootstrap(user: str | None = None, employee: str | None = None) -> dict:
	"""Preview the effective bootstrap payload for a specified User or Employee."""
	_require_admin(allow_hr=True)

	target_user = user
	if not target_user and employee:
		target_user = frappe.db.get_value("Employee", employee, "user_id")

	if not target_user:
		frappe.throw(_("User or Employee is required to preview bootstrap."), frappe.ValidationError)

	from primer_mobile.core.access import bootstrap as resolve_bootstrap

	data = resolve_bootstrap(target_user)
	settings = frappe.get_single("Primers Mobile Settings")
	data["config_version"] = cint(settings.config_version)
	data["branding"] = {
		"app_name": settings.app_display_name,
		"accent_color": settings.accent_color,
		"support_email": settings.support_email,
		"support_phone": settings.support_phone,
	}
	return data


def _clear_device_auth_and_fcm(device_name: str, extra_updates: dict, clear_tokens: bool = True) -> None:
	"""Clear FCM token (plus session hashes when clear_tokens=True) and update a Mobile Device."""
	try:
		from frappe.utils.password import remove_encrypted_password

		remove_encrypted_password("Mobile Device", device_name, "fcm_token")
	except Exception:
		pass
	updates = dict(extra_updates)
	updates["fcm_token_hash"] = ""
	updates["fcm_token_updated_at"] = None
	if clear_tokens:
		updates.update(
			{
				"access_token_hash": "",
				"refresh_token_hash": "",
				"previous_refresh_token_hash": "",
				"previous_refresh_valid_until": None,
			}
		)
	frappe.db.set_value("Mobile Device", device_name, updates, update_modified=False)


@frappe.whitelist(methods=["POST"])
def force_relogin(device: str | None = None, user: str | None = None, all_users: int = 0) -> dict:
	"""Force re-login on one device, list of devices, all devices of a user, or everyone."""
	_require_admin(allow_hr=True)

	if cint(all_users):
		res = force_relogin_all()
		active_devices = frappe.get_all(
			"Mobile Device",
			filters={"status": "ACTIVE"},
			fields=["name", "access_token_hash"],
			limit_page_length=5000,
		)
		now = now_datetime()
		for d in active_devices:
			invalidate_token_cache(d.get("access_token_hash"))
			_clear_device_auth_and_fcm(
				d.name,
				{"status": "REVOKED", "status_reason": "ADMIN_FORCED_ALL", "revoked_at": now},
				clear_tokens=True,
			)
		return {"ok": True, "revoked_count": len(active_devices), "session_epoch": res["session_epoch"]}

	filters = {}
	if device:
		if isinstance(device, str) and device.startswith("["):
			names = json.loads(device)
			filters["name"] = ["in", names]
		else:
			filters["name"] = device
	elif user:
		filters["user"] = user
	else:
		frappe.throw(_("Device or User is required."), frappe.ValidationError)

	devices = frappe.get_all("Mobile Device", filters=filters, fields=["name", "user", "status", "access_token_hash"])
	now = now_datetime()
	for d in devices:
		if d.get("status") == "ACTIVE" and d.get("user"):
			try:
				from primer_mobile.notifications.emitter import emit

				emit(
					"session.revoked_elsewhere",
					d.user,
					target_device=d.name,
					enqueue=False,
					inline_timeout=4,
				)
			except Exception:
				frappe.log_error(title="Primers Mobile: force_relogin session push failed")
		invalidate_token_cache(d.get("access_token_hash"))
		_clear_device_auth_and_fcm(
			d.name,
			{"status": "REVOKED", "status_reason": "ADMIN_FORCED", "revoked_at": now},
			clear_tokens=True,
		)
	return {"ok": True, "revoked_count": len(devices)}


@frappe.whitelist(methods=["POST"])
def block_device(device: str) -> dict:
	"""Disable/block a Mobile Device and clear its session and FCM tokens."""
	_require_admin(allow_hr=True)
	if not frappe.db.exists("Mobile Device", device):
		frappe.throw(_("Device not found."), frappe.DoesNotExistError)
	old_hash = frappe.db.get_value("Mobile Device", device, "access_token_hash")
	invalidate_token_cache(old_hash)
	_clear_device_auth_and_fcm(
		device,
		{
			"enabled": 0,
			"status": "REVOKED",
			"status_reason": "DEVICE_BLOCKED",
			"revoked_at": now_datetime(),
		},
		clear_tokens=True,
	)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def unblock_device(device: str) -> dict:
	"""Re-enable a previously blocked Mobile Device (user must log in again)."""
	_require_admin(allow_hr=True)
	if not frappe.db.exists("Mobile Device", device):
		frappe.throw(_("Device not found."), frappe.DoesNotExistError)
	frappe.db.set_value(
		"Mobile Device",
		device,
		{"enabled": 1, "status": "SIGNED_OUT", "status_reason": "UNBLOCKED"},
		update_modified=False,
	)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def mark_device_stale(device: str) -> dict:
	"""Mark a Mobile Device STALE and clear its push token while leaving audit trail."""
	_require_admin(allow_hr=True)
	if not frappe.db.exists("Mobile Device", device):
		frappe.throw(_("Device not found."), frappe.DoesNotExistError)
	old_hash = frappe.db.get_value("Mobile Device", device, "access_token_hash")
	invalidate_token_cache(old_hash)
	_clear_device_auth_and_fcm(
		device,
		{"status": "STALE", "status_reason": "ADMIN_MARKED_STALE"},
		clear_tokens=False,
	)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def force_relogin_all() -> dict:
	"""Increment global session_epoch so every active device must re-authenticate."""
	_require_admin(allow_hr=True)
	current = cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch") or 1)
	new_epoch = current + 1
	frappe.db.set_single_value("Primers Mobile Settings", "session_epoch", new_epoch)
	return {"ok": True, "session_epoch": new_epoch}


@frappe.whitelist(methods=["POST"])
def create_default_configuration() -> dict:
	"""Seed default features, categories, and an 'All Employees' profile from Desk."""
	_require_admin(allow_hr=True)
	from primer_mobile.install import create_default_configuration as run_seed

	result = run_seed()
	return {"ok": True, **result}


@frappe.whitelist(methods=["GET", "POST"])
def get_health() -> dict:
	"""Return ordered backend health checks, cache status, and 24h mobile metrics."""
	_require_admin(allow_hr=True)

	settings = frappe.get_cached_doc("Primers Mobile Settings")
	checks: list[dict[str, str]] = []

	# 1. Settings enabled
	if cint(settings.enabled):
		checks.append(
			{
				"key": "settings_enabled",
				"title": "Mobile Access Enabled",
				"status": "OK",
				"message": "Primers Mobile Settings is enabled.",
				"fix": "",
			}
		)
	else:
		checks.append(
			{
				"key": "settings_enabled",
				"title": "Mobile Access Enabled",
				"status": "FAIL",
				"message": "Mobile access is currently disabled.",
				"fix": "Enable Mobile Access in Primers Mobile Settings -> Connection tab.",
			}
		)

	# 2. Profiles
	profile_count = cint(frappe.db.count("Mobile Access Profile", {"enabled": 1}))
	has_default = bool(getattr(settings, "default_profile", None))
	if profile_count > 0:
		checks.append(
			{
				"key": "access_profiles",
				"title": "Access Profiles",
				"status": "OK" if has_default else "WARNING",
				"message": f"{profile_count} active profile(s)" + ("" if has_default else "; no default fallback profile set"),
				"fix": "" if has_default else "Set Default Fallback Profile in Settings -> Access & Profiles tab.",
			}
		)
	else:
		checks.append(
			{
				"key": "access_profiles",
				"title": "Access Profiles",
				"status": "FAIL",
				"message": "No active Mobile Access Profile found.",
				"fix": "Run Create Default Configuration or enable a Mobile Access Profile.",
			}
		)

	# 3. Geofence locations
	loc_count = cint(frappe.db.count("Mobile Location", {"enabled": 1}))
	checks.append(
		{
			"key": "locations",
			"title": "Check-in Locations",
			"status": "OK" if loc_count > 0 else "WARNING",
			"message": f"{loc_count} active check-in location(s).",
			"fix": "" if loc_count > 0 else "Add at least one Mobile Location for geofenced check-ins.",
		}
	)

	# 4. Firebase FCM
	fcm_project = bool(getattr(settings, "firebase_project_id", None))
	try:
		fcm_sa = bool(settings.get_password("firebase_service_account", raise_exception=False))
	except Exception:
		fcm_sa = False
	if fcm_project and fcm_sa:
		checks.append(
			{
				"key": "fcm",
				"title": "Firebase Push (FCM)",
				"status": "OK",
				"message": "Project ID and service account credentials present.",
				"fix": "",
			}
		)
	else:
		checks.append(
			{
				"key": "fcm",
				"title": "Firebase Push (FCM)",
				"status": "WARNING",
				"message": "FCM project ID or service account JSON is missing.",
				"fix": "Configure Firebase credentials in Settings -> Notifications tab.",
			}
		)

	# 5. Redis hot-path cache roundtrip
	redis_ok = False
	try:
		probe_key = f"pm:health:{frappe.generate_hash(length=8)}"
		frappe.cache.set_value(probe_key, "1", expires_in_sec=10)
		redis_ok = frappe.cache.get_value(probe_key) == "1"
		frappe.cache.delete_value(probe_key)
	except Exception:
		redis_ok = False

	checks.append(
		{
			"key": "redis_cache",
			"title": "Redis Hot-Path Cache",
			"status": "OK" if redis_ok else "FAIL",
			"message": "Redis read/write check succeeded." if redis_ok else "Redis cache probe failed.",
			"fix": "" if redis_ok else "Verify bench redis_cache service is running.",
		}
	)

	# 6. Metrics & 24h Mobile Log error rate
	since_24h = add_days(now_datetime(), -1)
	active_devices = cint(frappe.db.count("Mobile Device", {"enabled": 1, "status": "ACTIVE"}))
	logs_24h_total = 0
	logs_24h_errors = 0
	if frappe.db.table_exists("Mobile Log"):
		logs_24h_total = cint(frappe.db.count("Mobile Log", {"creation": [">=", since_24h]}))
		logs_24h_errors = cint(
			frappe.db.count("Mobile Log", {"creation": [">=", since_24h], "status": ["in", ["FAILED", "REJECTED"]]})
		)
	error_rate_pct = round((logs_24h_errors / logs_24h_total) * 100.0, 2) if logs_24h_total else 0.0

	overall_status = "OK"
	if any(c["status"] == "FAIL" for c in checks):
		overall_status = "FAIL"
	elif any(c["status"] == "WARNING" for c in checks) or error_rate_pct >= 20.0:
		overall_status = "WARNING"

	return {
		"ok": overall_status != "FAIL",
		"status": overall_status,
		"checks": checks,
		"metrics": {
			"active_devices": active_devices,
			"logs_24h_total": logs_24h_total,
			"logs_24h_errors": logs_24h_errors,
			"error_rate_pct": error_rate_pct,
			"redis_ok": redis_ok,
		},
	}
