"""Notification service layer — storage, Mobile User Settings overrides, inbox management."""

from __future__ import annotations

import hashlib
import json

import frappe
from frappe import _
from frappe.utils import cint, get_system_timezone, now_datetime


# ---------------------------------------------------------------------------
# FCM token registration
# ---------------------------------------------------------------------------


def _clear_fcm_on_device_doc(device_name: str) -> None:
	"""Clear encrypted FCM token and hash on a Mobile Device without altering tokens."""
	try:
		from frappe.utils.password import remove_encrypted_password

		remove_encrypted_password("Mobile Device", device_name, "fcm_token")
	except Exception:
		pass
	frappe.db.set_value(
		"Mobile Device",
		device_name,
		{"fcm_token_hash": "", "fcm_token_updated_at": None},
		update_modified=False,
	)


def register_fcm_token(user: str, device_id: str, token: str) -> dict:
	if not token or not isinstance(token, str) or len(token) > 4096:
		frappe.throw(_("Invalid FCM token."), frappe.ValidationError)

	# Invariant I4: if authenticated via mobile bearer session, verify device ownership
	session_meta = getattr(frappe.local, "mobile_session", None)
	if isinstance(session_meta, dict) and session_meta.get("device_id"):
		if session_meta["device_id"] != device_id:
			frappe.throw(
				_("Authenticated device does not match registration target."),
				frappe.PermissionError,
			)

	device = _owned_device(user, device_id)
	token_hash = hashlib.sha256(token.encode()).hexdigest()

	# Invariant I4: an FCM token belongs to exactly one Mobile Device row at a time.
	# Clear the same token hash from all other rows in the same transaction first.
	other_rows = frappe.get_all(
		"Mobile Device",
		filters={"fcm_token_hash": token_hash, "name": ["!=", device.name]},
		pluck="name",
		limit_page_length=100,
	)
	for other_name in other_rows:
		_clear_fcm_on_device_doc(other_name)

	from frappe.utils.password import set_encrypted_password

	set_encrypted_password("Mobile Device", device.name, token, "fcm_token")
	now = now_datetime()
	updates: dict = {
		"fcm_token_hash": token_hash,
		"fcm_token_updated_at": now,
		"last_seen_at": now,
	}
	try:
		accept_lang = frappe.get_request_header("Accept-Language") or ""
		if accept_lang:
			updates["app_language"] = accept_lang.split(",")[0].split("-")[0].strip().lower()[:10]
	except Exception:
		pass
	frappe.db.set_value(
		"Mobile Device",
		device.name,
		updates,
		update_modified=False,
	)
	return {"registered": True, "registered_at": now.isoformat()}


def unregister_fcm_token(user: str, device_id: str) -> dict:
	session_meta = getattr(frappe.local, "mobile_session", None)
	if isinstance(session_meta, dict) and session_meta.get("device_id"):
		if session_meta["device_id"] != device_id:
			frappe.throw(
				_("Authenticated device does not match unregistration target."),
				frappe.PermissionError,
			)
	device = _owned_device(user, device_id)
	_clear_fcm_on_device_doc(device.name)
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
			"description",
			"description_en",
			"description_ar",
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
				"description_en": getattr(category, "description_en", None) or getattr(category, "description", None) or "",
				"description_ar": getattr(category, "description_ar", None) or getattr(category, "description", None) or "",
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


def _caller_lang(user: str) -> str:
	try:
		accept = (frappe.get_request_header("Accept-Language") or "").strip().lower()
		if accept.startswith("ar"):
			return "ar"
		if accept.startswith("en"):
			return "en"
	except Exception:
		pass
	try:
		u_lang = frappe.db.get_value("User", user, "language") or ""
		if str(u_lang).lower().startswith("ar"):
			return "ar"
	except Exception:
		pass
	return "en"


def list_notifications(
	user: str,
	page: int = 1,
	page_size: int = 20,
	unread_only: bool = False,
	*,
	cursor: str | None = None,
	limit: int | None = None,
	category: str | None = None,
) -> dict:
	eff_limit = min(max(cint(limit if limit is not None else page_size) or 30, 1), 50)
	eff_page = max(cint(page) or 1, 1)

	offset = 0
	if cursor:
		try:
			offset = max(0, int(str(cursor)))
		except ValueError:
			offset = 0
	elif page and cint(page) > 1 and limit is None:
		offset = (eff_page - 1) * eff_limit

	filters: dict = {"user": user}
	if unread_only:
		filters["read_at"] = ["is", "not set"]
	if category:
		filters["category"] = category

	rows = frappe.get_list(
		"Mobile Notification",
		filters=filters,
		fields=[
			"name",
			"category",
			"event_key",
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
		start=offset,
		page_length=eff_limit + 1,
	)

	has_more = len(rows) > eff_limit
	page_rows = rows[:eff_limit]
	lang = _caller_lang(user)
	is_ar = lang == "ar"

	enriched = []
	for r in page_rows:
		title = (r.get("title_ar") if is_ar else r.get("title_en")) or r.get("title_en") or r.get("title_ar") or ""
		body = (r.get("body_ar") if is_ar else r.get("body_en")) or r.get("body_en") or r.get("body_ar") or ""
		created_at = str(r.get("sent_at") or r.get("creation") or "")
		read_at = str(r.get("read_at")) if r.get("read_at") else None
		enriched.append(
			{
				**r,
				"id": r.get("name"),
				"event": r.get("event_key") or r.get("notification_type") or "system",
				"title": title,
				"body": body,
				"ref_doctype": r.get("reference_doctype"),
				"ref_name": r.get("reference_name"),
				"created_at": created_at,
				"is_read": bool(read_at),
			}
		)

	next_cursor = str(offset + eff_limit) if has_more else None
	unreads = unread_count(user)["count"]
	return {
		"items": enriched,
		"next_cursor": next_cursor,
		"unread_count": unreads,
		"page": eff_page,
		"page_size": eff_limit,
		"has_more": has_more,
	}


def mark_read_bulk(user: str, ids: list[str] | str | None = None, mark_all: bool = False) -> dict:
	"""Mark specified notifications or all unread notifications read and return remaining unread_count."""
	if mark_all:
		res = mark_all_read(user)
		return {"updated": res["updated"], "unread_count": unread_count(user)["count"]}

	parsed_ids: list[str] = []
	if isinstance(ids, str):
		raw = ids.strip()
		if raw.startswith("["):
			try:
				parsed_ids = [str(x).strip() for x in json.loads(raw) if x]
			except Exception:
				parsed_ids = []
		elif raw:
			parsed_ids = [raw]
	elif isinstance(ids, (list, tuple)):
		parsed_ids = [str(x).strip() for x in ids if x]

	updated = 0
	for nid in parsed_ids:
		try:
			mark_read(user, nid)
			updated += 1
		except frappe.DoesNotExistError:
			pass

	return {"updated": updated, "unread_count": unread_count(user)["count"]}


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
