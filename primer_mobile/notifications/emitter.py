"""Unified notification pipeline — single emit() entry point for all events and bridges."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

import frappe
from frappe.utils import cint, now_datetime

from primer_mobile.notifications.dispatcher import (
	_in_quiet_hours,
	_user_has_enabled,
	dispatch_push,
	notify_users,
)
from primer_mobile.notifications.events import EVENTS, render_event_text, resolve_event_route

logger = logging.getLogger(__name__)

_BRIDGE_PREFIXES = ("workflow.", "frappe.", "pwa.")
_RATE_WINDOW_SECONDS = 60
_MAX_PUSHES_PER_MINUTE = 5


def _get_event_config(settings, event_key: str) -> tuple[bool, bool, dict[str, Any]]:
	"""Return (enabled, send_push, override_dict) from Settings.notification_events."""
	spec = EVENTS.get(event_key)
	if not spec:
		return False, False, {}

	for row in getattr(settings, "notification_events", None) or []:
		if getattr(row, "event_key", None) == event_key:
			ov = {
				"title_ar": getattr(row, "title_ar", None),
				"title_en": getattr(row, "title_en", None),
				"body_ar": getattr(row, "body_ar", None),
				"body_en": getattr(row, "body_en", None),
			}
			return bool(cint(getattr(row, "enabled", 1))), bool(cint(getattr(row, "send_push", 1))), ov

	# Fallback to catalog defaults if settings child row hasn't been seeded yet
	return bool(spec.get("default_enabled", True)), bool(spec.get("send_push", True)), {}


def resolve_recipients(
	recipients: str | list[str] | tuple[str, ...] | set[str] | None,
	*,
	actor: str | None = None,
	allow_actor: bool = False,
	explicit_system_target: bool = False,
) -> list[str]:
	"""Resolve candidate user IDs / Employee IDs to distinct enabled User IDs."""
	if recipients is None:
		items: list[str] = []
	elif isinstance(recipients, str):
		items = [recipients]
	else:
		items = list(recipients)

	resolved: list[str] = []
	seen: set[str] = set()
	for raw in items:
		if not raw or not isinstance(raw, str):
			continue
		candidate = raw.strip()
		if not candidate or candidate == "Guest":
			continue

		# Support passing Employee ID seamlessly
		if not frappe.db.exists("User", candidate) and frappe.db.exists("Employee", candidate):
			emp_user = frappe.db.get_value("Employee", candidate, "user_id")
			if emp_user:
				candidate = emp_user
			else:
				continue

		if candidate in seen:
			continue
		if candidate == "Guest":
			continue
		if candidate == "Administrator" and not explicit_system_target:
			# Allow Administrator only if explicitly targeted (e.g. test push or active user)
			pass

		if not frappe.db.get_value("User", candidate, "enabled"):
			continue

		# Skip inactive employees if linked to an Employee record
		emp_status = frappe.db.get_value("Employee", {"user_id": candidate}, "status")
		if emp_status and emp_status != "Active":
			continue

		if not allow_actor and actor and candidate == actor:
			continue

		seen.add(candidate)
		resolved.append(candidate)

	return resolved


def _is_bridge_event(event_key: str, context: dict[str, Any] | None = None) -> bool:
	if context and context.get("_is_bridge"):
		return True
	return any(event_key.startswith(p) for p in _BRIDGE_PREFIXES)


def _specific_cache_key(ref_doctype: str, ref_name: str, user: str) -> str:
	raw = f"{ref_doctype}|{ref_name}|{user}"
	return f"pm:notif:specific:{hashlib.sha1(raw.encode()).hexdigest()[:20]}"


def _dedup_cache_key(event_key: str, ref_doctype: str, ref_name: str, user: str, state: str) -> str:
	raw = f"{event_key}|{ref_doctype}|{ref_name}|{user}|{state}"
	return f"pm:notif:dedup:{hashlib.sha1(raw.encode()).hexdigest()}"


def _check_and_mark_dedup(
	event_key: str,
	ref_doctype: str,
	ref_name: str,
	user: str,
	state: str,
	is_bridge: bool,
	*,
	bypass_dedup: bool = False,
) -> str | None:
	"""Return skip reason ('BRIDGE_SUPPRESSED' or 'DUPLICATE') or None if allowed."""
	if bypass_dedup:
		return None

	if ref_doctype and ref_name:
		spec_key = _specific_cache_key(ref_doctype, ref_name, user)
		try:
			if is_bridge:
				if frappe.cache.get_value(spec_key):
					return "BRIDGE_SUPPRESSED"
			else:
				frappe.cache.set_value(spec_key, event_key, expires_in_sec=60)
		except Exception:
			pass

	d_key = _dedup_cache_key(event_key, ref_doctype, ref_name, user, state)
	try:
		if frappe.cache.get_value(d_key):
			return "DUPLICATE"
		frappe.cache.set_value(d_key, "1", expires_in_sec=600)
	except Exception:
		pass
	return None


def _check_rate_throttle(user: str, event_key: str) -> tuple[bool, int]:
	"""Track per-minute push count per recipient.

	Returns (is_throttled, count_in_window).
	When count exceeds _MAX_PUSHES_PER_MINUTE, send one summary notification instead.
	"""
	if event_key in ("test.push", "session.revoked_elsewhere", "announcement.broadcast"):
		return False, 1

	rate_key = f"pm:notif:rate:{user}"
	try:
		cur = cint(frappe.cache.get_value(rate_key) or 0) + 1
		frappe.cache.set_value(rate_key, cur, expires_in_sec=_RATE_WINDOW_SECONDS)
		return cur > _MAX_PUSHES_PER_MINUTE, cur
	except Exception:
		return False, 1


def emit(
	event_key: str,
	recipients: str | list[str] | tuple[str, ...] | set[str] | None,
	doc: Any = None,
	context: dict[str, Any] | None = None,
	*,
	actor: str | None = None,
	target_device: str | None = None,
	state: str | None = None,
	enqueue: bool = True,
	inline_timeout: int | None = None,
) -> dict[str, Any]:
	"""Single unified pipeline for creating inbox rows and dispatching FCM pushes.

	Never raises to callers unless explicitly unhandled; all doc_event callers remain safe.
	"""
	spec = EVENTS.get(event_key)
	if not spec:
		return {"created": 0, "notification_ids": [], "skipped_reason": "UNKNOWN_EVENT"}

	settings = frappe.get_cached_doc("Primers Mobile Settings")
	if not cint(getattr(settings, "enabled", 1)):
		return {"created": 0, "notification_ids": [], "skipped_reason": "MODULE_DISABLED"}

	event_enabled, event_send_push, override = _get_event_config(settings, event_key)
	if not event_enabled:
		return {"created": 0, "notification_ids": [], "skipped_reason": "EVENT_DISABLED"}

	cat_key = spec["category"]
	cat_doc = None
	if frappe.db.exists("Mobile Notification Category", {"category_key": cat_key, "enabled": 1}):
		cat_doc = frappe.get_cached_doc("Mobile Notification Category", cat_key)
	elif frappe.db.exists("Mobile Notification Category", {"category_key": "system", "enabled": 1}):
		cat_doc = frappe.get_cached_doc("Mobile Notification Category", "system")

	if not cat_doc:
		return {"created": 0, "notification_ids": [], "skipped_reason": "CATEGORY_DISABLED"}

	ref_doctype = (context or {}).get("ref_doctype") or (doc.get("doctype") if isinstance(doc, dict) else getattr(doc, "doctype", None)) or ""
	ref_name = (context or {}).get("ref_name") or (doc.get("name") if isinstance(doc, dict) else getattr(doc, "name", None)) or ""

	# Workflow Action holds reference_doctype / reference_name
	if ref_doctype == "Workflow Action":
		wa_dt = doc.get("reference_doctype") if isinstance(doc, dict) else getattr(doc, "reference_doctype", None)
		wa_dn = doc.get("reference_name") if isinstance(doc, dict) else getattr(doc, "reference_name", None)
		if wa_dt and wa_dn:
			ref_doctype, ref_name = wa_dt, wa_dn

	current_actor = actor if actor is not None else getattr(frappe.session, "user", None)
	users = resolve_recipients(
		recipients,
		actor=current_actor,
		allow_actor=bool(spec.get("allow_actor", False)),
		explicit_system_target=(event_key in ("test.push", "session.revoked_elsewhere")),
	)
	if not users:
		return {"created": 0, "notification_ids": [], "skipped_reason": "NO_RECIPIENTS"}

	rendered_initial = render_event_text(event_key, doc=doc, context=context, override=override)
	state_val = state or str((context or {}).get("state") or (doc.get("status") if isinstance(doc, dict) else getattr(doc, "status", "")) or "")
	is_bridge = _is_bridge_event(event_key, context)
	bypass_dedup = event_key == "test.push"

	notification_ids: list[str] = []
	push_results: list[dict[str, Any]] = []
	push_globally_enabled = bool(cint(getattr(settings, "push_enabled", 1))) and event_send_push and not spec.get("in_app_only", False)

	for user in users:
		skip_reason = _check_and_mark_dedup(
			event_key,
			ref_doctype,
			ref_name,
			user,
			state_val,
			is_bridge,
			bypass_dedup=bypass_dedup,
		)
		if skip_reason:
			continue

		notif_doc = frappe.get_doc(
			{
				"doctype": "Mobile Notification",
				"user": user,
				"category": cat_doc.name,
				"notification_type": spec.get("notification_type", "system"),
				"event_key": event_key,
				"title_ar": rendered_initial["title_ar"],
				"title_en": rendered_initial["title_en"],
				"body_ar": rendered_initial["body_ar"],
				"body_en": rendered_initial["body_en"],
				"reference_doctype": ref_doctype or None,
				"reference_name": ref_name or None,
				"route": "/notifications",
				"sent_at": now_datetime(),
			}
		)
		notif_doc.insert(ignore_permissions=True)
		route = resolve_event_route(event_key, doc=doc, context=context, notification_id=notif_doc.name)
		if route != notif_doc.route:
			frappe.db.set_value("Mobile Notification", notif_doc.name, "route", route, update_modified=False)
		notification_ids.append(notif_doc.name)

		if not push_globally_enabled:
			continue

		# Check user category preference and quiet hours before even enqueueing
		bypass_user_gates = event_key in ("test.push", "session.revoked_elsewhere")
		if not bypass_user_gates:
			if not _user_has_enabled(user, cat_doc):
				continue
			if not cint(cat_doc.bypass_quiet_hours) and _in_quiet_hours(user, ""):
				continue

		throttled, count_in_win = _check_rate_throttle(user, event_key)
		if throttled:
			# Send at most one summary push per minute window while extra inbox rows remain recorded
			summary_sent_key = f"pm:notif:summary_sent:{user}"
			try:
				if not frappe.cache.get_value(summary_sent_key):
					frappe.cache.set_value(summary_sent_key, "1", expires_in_sec=_RATE_WINDOW_SECONDS)
					_dispatch_summary_push(user, count_in_win, cat_doc.name, enqueue=enqueue)
			except Exception:
				pass
			continue

		if enqueue and not target_device:
			frappe.enqueue(
				"primer_mobile.notifications.emitter._dispatch_notification_job",
				queue="short",
				enqueue_after_commit=True,
				notification_name=notif_doc.name,
				user=user,
				target_device=target_device,
				bypass_gates=bypass_user_gates,
			)
		else:
			res = _dispatch_notification_job(
				notif_doc.name,
				user,
				target_device=target_device,
				bypass_gates=bypass_user_gates,
				timeout=inline_timeout or 10,
			)
			push_results.extend(res)

	return {
		"created": len(notification_ids),
		"notification_ids": notification_ids,
		"push_results": push_results,
	}


def _dispatch_summary_push(user: str, count: int, category_name: str, *, enqueue: bool = True) -> None:
	"""Create/dispatch one merged summary push when per-minute throttle threshold is exceeded."""
	extra = max(1, count - _MAX_PUSHES_PER_MINUTE + 1)
	notif = frappe.get_doc(
		{
			"doctype": "Mobile Notification",
			"user": user,
			"category": category_name,
			"notification_type": "system",
			"event_key": "summary.throttled",
			"title_ar": f"لديك {extra} إشعارات جديدة",
			"title_en": f"You have {extra} new notifications",
			"body_ar": "اضغط لعرض جميع الإشعارات في التطبيق.",
			"body_en": "Tap to open your notification inbox.",
			"route": "/notifications",
			"sent_at": now_datetime(),
		}
	)
	notif.insert(ignore_permissions=True)
	if enqueue:
		frappe.enqueue(
			"primer_mobile.notifications.emitter._dispatch_notification_job",
			queue="short",
			enqueue_after_commit=True,
			notification_name=notif.name,
			user=user,
			tag_override=f"summary:{user[:24]}",
		)
	else:
		_dispatch_notification_job(notif.name, user, tag_override=f"summary:{user[:24]}")


def _dispatch_notification_job(
	notification_name: str,
	user: str,
	*,
	target_device: str | None = None,
	bypass_gates: bool = False,
	tag_override: str | None = None,
	timeout: int = 10,
) -> list[dict[str, Any]]:
	"""Worker job: deliver hybrid FCM push to active devices for user (or specific device)."""
	filters: dict[str, Any] = {"user": user, "enabled": 1, "status": "ACTIVE"}
	if target_device:
		filters = {"name": target_device}

	devices = frappe.get_all("Mobile Device", filters=filters, pluck="name")
	if not devices and target_device:
		return [{"device": target_device, "status": "SKIPPED", "error_code": "DEVICE_NOT_FOUND", "error_message": "Target device not found."}]
	if not devices:
		return [{"device": None, "status": "SKIPPED", "error_code": "NO_ACTIVE_DEVICE", "error_message": "No active device found."}]

	results: list[dict[str, Any]] = []
	for dev_name in devices:
		try:
			res = dispatch_push(
				notification_name,
				dev_name,
				tag_override=tag_override,
				bypass_gates=bypass_gates,
				timeout=timeout,
			)
			res["device"] = dev_name
			results.append(res)
		except Exception as exc:
			frappe.log_error(title=f"dispatch_push failed for {notification_name} on {dev_name}")
			results.append({"device": dev_name, "status": "FAILED", "error_code": "UNEXPECTED", "error_message": str(exc)})
	return results


def enqueue_announcement_broadcast(doc, users: list[str]) -> dict[str, Any]:
	"""Dispatch Mobile Announcement in 200-user chunks on queue 'long' (3.4 F7)."""
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	if not cint(getattr(settings, "enabled", 1)):
		return {"queued_chunks": 0, "total_users": 0}
	event_enabled, event_send_push, _ = _get_event_config(settings, "announcement.broadcast")
	if not event_enabled:
		return {"queued_chunks": 0, "total_users": 0}

	cat_name = frappe.db.get_value("Mobile Notification Category", {"category_key": "announcements", "enabled": 1}, "name")
	return notify_users(
		users=users,
		title_en=doc.title_en,
		body_en=doc.body_en,
		title_ar=doc.title_ar,
		body_ar=doc.body_ar,
		category=cat_name,
		notification_type="announcement",
		event_key="announcement.broadcast",
		route=getattr(doc, "route", None) or None,
		reference_doctype="Mobile Announcement",
		reference_name=doc.name,
		ttl_seconds=604800,
		announcement_name=doc.name,
	)
