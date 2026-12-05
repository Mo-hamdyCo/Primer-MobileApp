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

	settings = frappe.get_single("Primers Mobile Settings")
	if not settings.firebase_project_id:
		return {"ok": False, "message": _("Firebase Project ID is not configured in Primers Mobile Settings.")}

	sa_json_raw = settings.get_password("firebase_service_account")
	if not sa_json_raw:
		return {"ok": False, "message": _("Firebase Service Account JSON is not configured.")}

	try:
		sa_info = json.loads(sa_json_raw)
	except (json.JSONDecodeError, TypeError):
		return {"ok": False, "message": _("Firebase Service Account JSON is invalid or malformed JSON.")}

	required_keys = {"type", "project_id", "private_key", "client_email"}
	missing = required_keys - set(sa_info.keys())
	if missing:
		return {
			"ok": False,
			"message": _("Service Account JSON is missing required fields: {0}").format(", ".join(missing)),
		}

	try:
		import google.auth.transport.requests
		import google.oauth2.service_account

		scopes = ["https://www.googleapis.com/auth/firebase.messaging"]
		credentials = google.oauth2.service_account.Credentials.from_service_account_info(sa_info, scopes=scopes)
		auth_req = google.auth.transport.requests.Request()
		credentials.refresh(auth_req)
		return {
			"ok": True,
			"message": _("Firebase authentication successful. Project: {0}, Client Email: {1}").format(
				sa_info.get("project_id"), sa_info.get("client_email")
			),
		}
	except Exception as exc:
		return {
			"ok": False,
			"message": _("Firebase authentication failed: {0}").format(str(exc)),
		}


@frappe.whitelist(methods=["POST"])
def send_test_push(device_name: str | None = None, user: str | None = None) -> dict:
	"""Send an immediate test push notification to a device or all devices of a user."""
	_require_admin(allow_hr=True)

	from primer_mobile.notifications.builder import send_notification

	target_user = user
	if not target_user and device_name:
		target_user = frappe.db.get_value("Mobile Device", device_name, "user")

	if not target_user:
		frappe.throw(_("Target User or Device Name is required."), frappe.ValidationError)

	notif_name = send_notification(
		user=target_user,
		category_key="system",
		notification_type="test",
		title_en="Test Push Notification",
		title_ar="إشعار اختباري تجريبي",
		body_en=f"This is a test notification from Desk sent at {frappe.utils.now()}.",
		body_ar=f"هذا إشعار تجريبي من لوحة التحكم أُرسل في {frappe.utils.now()}.",
		route="notifications",
		enqueue=False,
	)

	logs = frappe.get_all(
		"Mobile Push Log",
		filters={"notification": notif_name},
		fields=["name", "device", "status", "error_code", "provider_message_id"],
	)

	return {
		"ok": True,
		"notification": notif_name,
		"logs": logs,
		"message": _("Test notification dispatched to {0} device(s).").format(len(logs)),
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


@frappe.whitelist(methods=["POST"])
def force_relogin(device: str | None = None, user: str | None = None) -> dict:
	"""Force re-login on one device, list of devices, or all devices of a user."""
	_require_admin(allow_hr=True)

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

	devices = frappe.get_all("Mobile Device", filters=filters, fields=["name", "access_token_hash"])
	now = now_datetime()
	for d in devices:
		invalidate_token_cache(d.get("access_token_hash"))
		frappe.db.set_value(
			"Mobile Device",
			d.name,
			{
				"status": "REVOKED",
				"status_reason": "ADMIN_FORCED",
				"revoked_at": now,
				"access_token_hash": "",
				"refresh_token_hash": "",
				"previous_refresh_token_hash": "",
				"previous_refresh_valid_until": None,
			},
			update_modified=False,
		)
	return {"ok": True, "revoked_count": len(devices)}


@frappe.whitelist(methods=["POST"])
def block_device(device: str) -> dict:
	"""Disable/block a Mobile Device and clear its session tokens."""
	_require_admin(allow_hr=True)
	if not frappe.db.exists("Mobile Device", device):
		frappe.throw(_("Device not found."), frappe.DoesNotExistError)
	old_hash = frappe.db.get_value("Mobile Device", device, "access_token_hash")
	invalidate_token_cache(old_hash)
	frappe.db.set_value(
		"Mobile Device",
		device,
		{
			"enabled": 0,
			"status": "REVOKED",
			"status_reason": "DEVICE_BLOCKED",
			"revoked_at": now_datetime(),
			"access_token_hash": "",
			"refresh_token_hash": "",
			"previous_refresh_token_hash": "",
			"previous_refresh_valid_until": None,
		},
		update_modified=False,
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
		fcm_sa = bool(settings.get_password("firebase_service_account"))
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
