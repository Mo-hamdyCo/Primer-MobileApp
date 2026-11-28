"""Notification service layer — storage, Mobile User Settings overrides, inbox management."""

from __future__ import annotations

import hashlib

import frappe
from frappe import _
from frappe.utils import cint, get_system_timezone, now_datetime


# ---------------------------------------------------------------------------
# FCM token registration
# ---------------------------------------------------------------------------


def register_fcm_token(user: str, device_id: str, token: str) -> dict:
	if not token or not isinstance(token, str) or len(token) > 4096:
		frappe.throw(_("Invalid FCM token."), frappe.ValidationError)

	device = _owned_device(user, device_id)
	device_doc = frappe.get_doc("Mobile Device", device.name)
	device_doc.set_password("fcm_token", token)
	device_doc.save(ignore_permissions=True)
	frappe.db.set_value(
		"Mobile Device",
		device.name,
		{
			"fcm_token_hash": hashlib.sha256(token.encode()).hexdigest(),
			"last_seen_at": now_datetime(),
		},
		update_modified=False,
	)
	return {"registered": True}


def unregister_fcm_token(user: str, device_id: str) -> dict:
	device = _owned_device(user, device_id)
	device_doc = frappe.get_doc("Mobile Device", device.name)
	device_doc.set_password("fcm_token", "")
	device_doc.save(ignore_permissions=True)
	frappe.db.set_value(
		"Mobile Device",
		device.name,
		{"fcm_token_hash": ""},
		update_modified=False,
	)
	return {"unregistered": True}


# ---------------------------------------------------------------------------
# Notification preferences (Mobile User Settings — overrides only)
# ---------------------------------------------------------------------------


def _get_or_init_user_settings(user: str):
	if frappe.db.exists("Mobile User Settings", user):
		return frappe.get_doc("Mobile User Settings", user)
	return None


def get_notification_prefs(user: str) -> dict:
	"""Return current notification preferences with version for optimistic locking."""
	categories = frappe.get_all(
		"Mobile Notification Category",
		filters={"enabled": 1},
		fields=[
			"name",
			"category_key",
			"category_name",
			"label_en",
			"label_ar",
			"mandatory",
			"default_enabled",
			"user_configurable",
			"importance",
			"bypass_quiet_hours",
			"action_set",
		],
		order_by="category_name",
	)

	settings_doc = _get_or_init_user_settings(user)
	overrides = {}
	if settings_doc:
		for row in settings_doc.get("categories") or []:
			overrides[row.category] = cint(row.enabled)

	version = cint(settings_doc.pref_version) if settings_doc else 1
	if version <= 0:
		version = 1

	categories_out = []
	for category in categories:
		if cint(category.mandatory):
			enabled = True
		elif category.name in overrides:
			enabled = bool(overrides[category.name])
		else:
			enabled = bool(cint(category.default_enabled))

		categories_out.append(
			{
				"key": category.category_key,
				"label_en": category.label_en or category.category_name,
				"label_ar": category.label_ar or category.category_name,
				"mandatory": bool(cint(category.mandatory)),
				"default_enabled": bool(cint(category.default_enabled)),
				"user_configurable": bool(cint(category.user_configurable)),
				"importance": category.importance or "default",
				"bypass_quiet_hours": bool(cint(category.bypass_quiet_hours)),
				"action_set": category.action_set or "none",
				"enabled": enabled,
			}
		)

	return {
		"version": version,
		"categories": {c["key"]: c["enabled"] for c in categories_out},
		"categories_detail": categories_out,
		"quiet_hours": {
			"enabled": bool(cint(settings_doc.quiet_hours_enabled)) if settings_doc else False,
			"start": str(settings_doc.quiet_hours_start or "22:00:00") if settings_doc else "22:00:00",
			"end": str(settings_doc.quiet_hours_end or "07:00:00") if settings_doc else "07:00:00",
			"timezone": (settings_doc.timezone or get_system_timezone()) if settings_doc else get_system_timezone(),
		},
	}


def update_notification_prefs(
	user: str,
	version: int,
	categories: dict,
	quiet_hours: dict,
) -> dict:
	"""Update preferences in Mobile User Settings with optimistic locking via version."""
	current = get_notification_prefs(user)
	current_version = current["version"]

	if cint(version) != current_version:
		frappe.local.response.http_status_code = 409
		return {
			"ok": False,
			"error": {"code": "CONFLICT", "message": _("Preferences were updated by another client. Please refresh.")},
			"data": current,
		}

	qh = quiet_hours or {}
	qh_enabled = cint(qh.get("enabled", 0))
	qh_start = qh.get("start", "22:00:00")
	qh_end = qh.get("end", "07:00:00")
	qh_tz = (qh.get("timezone") or get_system_timezone())[:100]

	_validate_time_string(qh_start)
	_validate_time_string(qh_end)

	if frappe.db.exists("Mobile User Settings", user):
		doc = frappe.get_doc("Mobile User Settings", user)
	else:
		doc = frappe.get_doc({"doctype": "Mobile User Settings", "user": user, "pref_version": 1})

	doc.quiet_hours_enabled = qh_enabled
	doc.quiet_hours_start = qh_start
	doc.quiet_hours_end = qh_end
	doc.timezone = qh_tz

	existing_map = {row.category: cint(row.enabled) for row in (doc.get("categories") or [])}
	for cat_key, enabled in (categories or {}).items():
		category = frappe.db.get_value(
			"Mobile Notification Category",
			{"category_key": cat_key, "enabled": 1},
			["name", "mandatory", "default_enabled"],
			as_dict=True,
		)
		if not category:
			continue
		if cint(category.mandatory) and not cint(enabled):
			continue
		existing_map[category.name] = cint(enabled)

	# Store ONLY overrides from category defaults
	all_cats = {
		c.name: cint(c.default_enabled)
		for c in frappe.get_all(
			"Mobile Notification Category",
			filters={"enabled": 1},
			fields=["name", "default_enabled", "mandatory"],
		)
		if not cint(c.mandatory)
	}
	doc.set("categories", [])
	for cat_name, val in existing_map.items():
		if cat_name in all_cats and val != all_cats[cat_name]:
			doc.append("categories", {"category": cat_name, "enabled": val})

	doc.pref_version = current_version + 1
	doc.save(ignore_permissions=True)

	return {"ok": True, "data": get_notification_prefs(user)}


def _validate_time_string(value: str) -> None:
	try:
		parts = str(value).split(":")
		h, m = int(parts[0]), int(parts[1])
		if not (0 <= h <= 23 and 0 <= m <= 59):
			raise ValueError
	except (ValueError, IndexError):
		frappe.throw(_(f"Invalid time format: '{value}'. Expected HH:MM or HH:MM:SS."), frappe.ValidationError)


def list_preferences(user: str) -> list[dict]:
	prefs = get_notification_prefs(user)
	return prefs["categories_detail"]


def set_preference(
	user: str,
	category_key: str,
	enabled: int,
	quiet_hours_enabled: int = 0,
	quiet_hours_start=None,
	quiet_hours_end=None,
	timezone=None,
) -> dict:
	category = frappe.db.get_value(
		"Mobile Notification Category",
		{"category_key": category_key, "enabled": 1},
		["name", "mandatory"],
		as_dict=True,
	)
	if not category:
		frappe.throw(_("Unknown notification category."), frappe.ValidationError)
	if cint(category.mandatory) and not cint(enabled):
		frappe.throw(_("This notification category is mandatory and cannot be disabled."), frappe.PermissionError)

	current = get_notification_prefs(user)
	qh = current["quiet_hours"]
	if quiet_hours_start or quiet_hours_end:
		qh = {
			"enabled": cint(quiet_hours_enabled),
			"start": quiet_hours_start or qh["start"],
			"end": quiet_hours_end or qh["end"],
			"timezone": timezone or qh["timezone"],
		}
	update_notification_prefs(user, current["version"], {category_key: cint(enabled)}, qh)
	return {"updated": True}


# ---------------------------------------------------------------------------
# Notification inbox
# ---------------------------------------------------------------------------


def list_notifications(user: str, page: int = 1, page_size: int = 20, unread_only: bool = False) -> dict:
	page = max(cint(page), 1)
	page_size = min(max(cint(page_size), 1), 50)
	filters = {"user": user}
	if unread_only:
		filters["read_at"] = ["is", "not set"]

	rows = frappe.get_list(
		"Mobile Notification",
		filters=filters,
		fields=[
			"name",
			"category",
			"title_ar",
			"title_en",
			"body_ar",
			"body_en",
			"notification_type",
			"reference_doctype",
			"reference_name",
			"route",
			"read_at",
			"sent_at",
			"creation",
		],
		order_by="creation desc",
		start=(page - 1) * page_size,
		page_length=page_size + 1,
	)
	return {
		"items": rows[:page_size],
		"page": page,
		"page_size": page_size,
		"has_more": len(rows) > page_size,
	}


def mark_read(user: str, notification_name: str) -> dict:
	_assert_owns_notification(user, notification_name)
	if not frappe.db.get_value("Mobile Notification", notification_name, "read_at"):
		frappe.db.set_value("Mobile Notification", notification_name, "read_at", now_datetime(), update_modified=False)
	return {"read": True}


def mark_all_read(user: str) -> dict:
	unread = frappe.get_all(
		"Mobile Notification",
		filters={"user": user, "read_at": ["is", "not set"]},
		pluck="name",
		limit_page_length=1000,
	)
	now = now_datetime()
	for name in unread:
		frappe.db.set_value("Mobile Notification", name, "read_at", now, update_modified=False)
	return {"updated": len(unread)}


def unread_count(user: str) -> dict:
	count = frappe.db.count("Mobile Notification", filters={"user": user, "read_at": ["is", "not set"]})
	return {"count": cint(count)}


def _owned_device(user: str, device_id: str):
	device = frappe.db.get_value(
		"Mobile Device",
		{"device_id": device_id, "user": user, "enabled": 1},
		["name"],
		as_dict=True,
	)
	if not device:
		frappe.throw(_("Active device not found for the current user."), frappe.AuthenticationError)
	return device


def _assert_owns_notification(user: str, notification_name: str) -> None:
	if not frappe.db.exists("Mobile Notification", {"name": notification_name, "user": user}):
		frappe.throw(_("Notification not found."), frappe.DoesNotExistError)
