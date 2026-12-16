"""Push notification dispatcher — evaluates delivery gates and delegates to hardened FCM v1."""

from __future__ import annotations

import hashlib
import logging
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import time
from typing import Any

import frappe
from frappe.utils import add_to_date, cint, get_datetime, get_system_timezone, now_datetime

from primer_mobile.notifications.events import EVENTS

logger = logging.getLogger(__name__)

# Exponential backoff ladder per F6: ~10s, 30s, 2m, 10m, 1h
_RETRY_LADDER_SECONDS = (10, 30, 120, 600, 3600)
MAX_ATTEMPTS = len(_RETRY_LADDER_SECONDS)
PUSH_CHUNK_SIZE = 200


def resolve_recipient_language(user: str, device=None) -> str:
	"""Resolve recipient language: User.language ('ar*' -> 'ar'), else device.app_language, else 'en'."""
	try:
		user_lang = frappe.db.get_value("User", user, "language") if user else None
		if isinstance(user_lang, str) and user_lang.strip():
			if user_lang.strip().lower().startswith("ar"):
				return "ar"
			return "en"
	except Exception:
		pass
	dev_lang = getattr(device, "app_language", None) if device else None
	if isinstance(dev_lang, str) and dev_lang.strip().lower().startswith("ar"):
		return "ar"
	return "en"


def is_fcm_config_blocked() -> dict[str, Any] | None:
	"""Return active config circuit-breaker info unless Settings modified timestamp changed."""
	try:
		blocked = frappe.cache.get_value("pm:fcm:config_blocked")
		if not isinstance(blocked, dict):
			return None
		settings_mod = str(frappe.db.get_single_value("Primers Mobile Settings", "modified") or "")
		if blocked.get("settings_modified") and settings_mod and blocked["settings_modified"] != settings_mod:
			frappe.cache.delete_value("pm:fcm:config_blocked")
			return None
		return blocked
	except Exception:
		return None


def _record_fcm_config_error(code: str, message: str) -> None:
	"""Activate circuit breaker until Settings change and notify HR roles once per day."""
	try:
		settings_mod = str(frappe.db.get_single_value("Primers Mobile Settings", "modified") or "")
		frappe.cache.set_value(
			"pm:fcm:config_blocked",
			{
				"code": code,
				"message": message,
				"settings_modified": settings_mod,
				"at": str(now_datetime()),
			},
			expires_in_sec=86400,
		)
	except Exception:
		pass

	# Notify HR roles (in-app only) once per day
	try:
		day_key = f"pm:fcm:config_alert:{now_datetime().strftime('%Y-%m-%d')}:{code}"
		if frappe.cache.get_value(day_key):
			return
		frappe.cache.set_value(day_key, "1", expires_in_sec=86400)
		settings = frappe.get_cached_doc("Primers Mobile Settings")
		raw_roles = getattr(settings, "hr_alert_roles", None) or "HR Manager"
		roles = [r.strip() for r in raw_roles.split(",") if r.strip()]
		if not roles:
			return
		hr_users = frappe.get_all(
			"Has Role",
			filters={"role": ["in", roles], "parenttype": "User"},
			pluck="parent",
		)
		cat_name = frappe.db.get_value("Mobile Notification Category", {"category_key": "hr_alerts"}, "name") or frappe.db.get_value("Mobile Notification Category", {"category_key": "system"}, "name")
		if not cat_name:
			return
		for u in set(hr_users):
			if not u or u in ("Guest",) or not frappe.db.get_value("User", u, "enabled"):
				continue
			frappe.get_doc(
				{
					"doctype": "Mobile Notification",
					"user": u,
					"category": cat_name,
					"notification_type": "system",
					"event_key": "fcm.config_error",
					"title_en": f"Push Notifications Error ({code})",
					"title_ar": f"خطأ في إعدادات الإشعارات ({code})",
					"body_en": message[:500],
					"body_ar": message[:500],
					"route": "/notifications",
					"sent_at": now_datetime(),
				}
			).insert(ignore_permissions=True)
	except Exception:
		logger.exception("Failed recording HR config error notice")


def _compute_backoff_seconds(attempt: int) -> int:
	idx = max(0, min(attempt - 1, len(_RETRY_LADDER_SECONDS) - 1))
	base = _RETRY_LADDER_SECONDS[idx]
	jitter = random.uniform(0.8, 1.2)
	return max(5, int(base * jitter))


def _cap_retry_to_ttl(created_at, ttl_seconds: int, delay_seconds: int):
	now = now_datetime()
	next_dt = add_to_date(now, seconds=delay_seconds)
	base_created = get_datetime(created_at) if created_at else now
	deadline = add_to_date(base_created, seconds=max(60, int(ttl_seconds or 86400)))
	if next_dt > deadline:
		return None
	return next_dt


def _event_ttl(notif) -> int:
	ek = getattr(notif, "event_key", None) or ""
	if ek and ek in EVENTS:
		return int(EVENTS[ek].get("ttl_seconds") or 86400)
	if getattr(notif, "notification_type", "") == "test":
		return 60
	if getattr(notif, "notification_type", "") == "announcement":
		return 604800
	if getattr(notif, "notification_type", "") == "attendance_reminder":
		return 5400
	return 86400


def dispatch_push(
	notification_name: str,
	device_name: str,
	*,
	silent: bool = False,
	tag_override: str | None = None,
	bypass_gates: bool = False,
	timeout: int = 10,
) -> dict[str, Any]:
	"""Evaluate gates and send one hybrid push notification to one device.

	Returns dict {"status": "SENT"|"SKIPPED"|"FAILED", "push_log_id": ..., "error_code": ..., "error_message": ...}.
	"""
	try:
		notif = frappe.get_doc("Mobile Notification", notification_name)
		device = frappe.get_doc("Mobile Device", device_name)
	except frappe.DoesNotExistError:
		logger.warning("dispatch_push: missing notification %s or device %s", notification_name, device_name)
		return {"status": "FAILED", "push_log_id": None, "error_code": "DOC_MISSING", "error_message": "Notification or device missing."}

	if not cint(device.enabled) or device.user != notif.user:
		log_id = _write_log(notif, device, "SKIPPED", "DEVICE_INACTIVE_OR_MISMATCH")
		return {"status": "SKIPPED", "push_log_id": log_id, "error_code": "DEVICE_INACTIVE_OR_MISMATCH", "error_message": "Device is inactive or belongs to another user."}

	raw_token = _get_fcm_token(device)
	if not raw_token:
		log_id = _write_log(notif, device, "SKIPPED", "NO_FCM_TOKEN")
		return {"status": "SKIPPED", "push_log_id": log_id, "error_code": "NO_FCM_TOKEN", "error_message": "Device does not have a registered FCM push token."}

	if is_fcm_config_blocked():
		blocked = is_fcm_config_blocked() or {}
		code = blocked.get("code") or "SENDER_ID_MISMATCH"
		log_id = _write_log(notif, device, "SKIPPED", code)
		return {"status": "SKIPPED", "push_log_id": log_id, "error_code": code, "error_message": blocked.get("message") or code}

	category = frappe.get_doc("Mobile Notification Category", notif.category) if notif.category else None
	dedup_key = _build_dedup_key(device.name, notif)

	if not bypass_gates:
		if _already_sent(dedup_key):
			log_id = _write_log(notif, device, "SKIPPED", "DUPLICATE", dedup_key=dedup_key)
			return {"status": "SKIPPED", "push_log_id": log_id, "error_code": "DUPLICATE", "error_message": "Duplicate notification suppressed."}

		if category and not _user_has_enabled(notif.user, category):
			log_id = _write_log(notif, device, "SKIPPED", "PREFERENCE_DISABLED", dedup_key=dedup_key)
			return {"status": "SKIPPED", "push_log_id": log_id, "error_code": "PREFERENCE_DISABLED", "error_message": "Disabled by user category preference."}

		if category and not cint(category.bypass_quiet_hours) and _in_quiet_hours(notif.user, device.name):
			log_id = _write_log(notif, device, "SKIPPED", "QUIET_HOURS", dedup_key=dedup_key)
			return {"status": "SKIPPED", "push_log_id": log_id, "error_code": "QUIET_HOURS", "error_message": "Skipped due to user quiet hours."}

	log_name = _write_log(notif, device, "PENDING", dedup_key=dedup_key)
	return _attempt_send(
		log_name,
		notif,
		device,
		raw_token,
		category,
		silent=silent,
		tag_override=tag_override,
		timeout=timeout,
	)


def retry_pending_pushes() -> None:
	"""Called by cron every 15 min: retries transient FAILED logs within TTL."""
	if is_fcm_config_blocked():
		return
	now = now_datetime()
	pending = frappe.get_all(
		"Mobile Push Log",
		filters={"status": "FAILED", "attempt_count": ["<", MAX_ATTEMPTS], "next_retry_at": ["<=", now]},
		fields=["name", "notification", "device"],
		limit_page_length=200,
	)
	for row in pending:
		try:
			_retry_log(row.name, row.notification, row.device)
		except Exception:
			frappe.log_error(title=f"Push retry failed for log {row.name}")


def notify_users(
	users: list[str],
	title_en: str,
	body_en: str,
	*,
	title_ar: str | None = None,
	body_ar: str | None = None,
	category: str | None = None,
	notification_type: str = "system",
	event_key: str | None = None,
	route: str | None = None,
	reference_doctype: str | None = None,
	reference_name: str | None = None,
	collapse_key: str | None = None,  # kept optional for signature compatibility; never sent to FCM
	ttl_seconds: int | None = None,
	announcement_name: str | None = None,
) -> dict:
	"""Enqueue chunked broadcast notification delivery (200 users/job on queue 'long' per F7)."""
	unique_users: list[str] = []
	seen: set[str] = set()
	for u in users or []:
		if u and u not in seen:
			seen.add(u)
			unique_users.append(u)

	if not unique_users:
		return {"queued_chunks": 0, "total_users": 0}

	chunks = [unique_users[i : i + PUSH_CHUNK_SIZE] for i in range(0, len(unique_users), PUSH_CHUNK_SIZE)]
	for chunk in chunks:
		frappe.enqueue(
			"primer_mobile.notifications.dispatcher._process_push_chunk",
			queue="long",
			timeout=600,
			enqueue_after_commit=True,
			users=chunk,
			title_en=title_en,
			body_en=body_en,
			title_ar=title_ar or title_en,
			body_ar=body_ar or body_en,
			category=category,
			notification_type=notification_type,
			event_key=event_key,
			route=route,
			reference_doctype=reference_doctype,
			reference_name=reference_name,
			ttl_seconds=ttl_seconds,
			announcement_name=announcement_name,
		)
	return {"queued_chunks": len(chunks), "total_users": len(unique_users)}


def _process_push_chunk(
	users: list[str],
	title_en: str,
	body_en: str,
	*,
	title_ar: str | None = None,
	body_ar: str | None = None,
	category: str | None = None,
	notification_type: str = "system",
	event_key: str | None = None,
	route: str | None = None,
	reference_doctype: str | None = None,
	reference_name: str | None = None,
	ttl_seconds: int | None = None,
	announcement_name: str | None = None,
) -> dict[str, int]:
	"""Worker handler for one 200-user chunk: batch DB reads + ThreadPool FCM HTTP v1 calls."""
	from primer_mobile.notifications.fcm import (
		ConfigFCMError,
		FCMError,
		InvalidTokenError,
		build_data_payload,
		send_hybrid_message,
	)

	if not users:
		return {"sent": 0, "skipped": 0, "failed": 0}

	settings = frappe.get_cached_doc("Primers Mobile Settings")
	push_concurrency = max(10, min(cint(getattr(settings, "push_concurrency", 12) or 12), 20))
	log_success = cint(getattr(settings, "log_successful_pushes", 0))
	accent_color = getattr(settings, "accent_color", None) or "#00BFFF"
	cat_doc = frappe.get_cached_doc("Mobile Notification Category", category) if category else None
	high_priority = (cat_doc.importance == "high") if cat_doc else False
	effective_ttl = ttl_seconds or (604800 if notification_type == "announcement" else 86400)

	devices = frappe.get_all(
		"Mobile Device",
		filters={"user": ["in", users], "enabled": 1, "status": "ACTIVE"},
		fields=["name", "user", "app_language"],
	)
	devices_by_user: dict[str, list] = {}
	for d in devices:
		devices_by_user.setdefault(d.user, []).append(d)

	user_langs = {
		u["name"]: u.get("language")
		for u in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "language"])
	}

	disabled_users: set[str] = set()
	if cat_doc and not cint(cat_doc.mandatory):
		disabled_users.update(
			frappe.get_all(
				"Mobile User Category Pref",
				filters={"parent": ["in", users], "category": cat_doc.name, "enabled": 0},
				pluck="parent",
			)
		)
		if not cint(cat_doc.default_enabled):
			enabled_set = set(
				frappe.get_all(
					"Mobile User Category Pref",
					filters={"parent": ["in", users], "category": cat_doc.name, "enabled": 1},
					pluck="parent",
				)
			)
			for u in users:
				if u not in enabled_set:
					disabled_users.add(u)

	sent_count = 0
	skipped_count = 0
	failed_count = 0
	send_jobs: list[tuple[str, str, str, str, str, dict[str, str], str]] = []
	blocked = is_fcm_config_blocked()

	for u in users:
		notif = frappe.get_doc(
			{
				"doctype": "Mobile Notification",
				"user": u,
				"title_en": (title_en or "")[:255],
				"body_en": (body_en or "")[:1000],
				"title_ar": (title_ar or title_en or "")[:255],
				"body_ar": (body_ar or body_en or "")[:1000],
				"category": category,
				"notification_type": notification_type,
				"event_key": event_key or "",
				"reference_doctype": reference_doctype,
				"reference_name": reference_name,
				"route": route or "",
				"sent_at": now_datetime(),
			}
		)
		notif.insert(ignore_permissions=True)
		if not notif.route:
			notif_route = f"/notification/{notif.name}"
			frappe.db.set_value("Mobile Notification", notif.name, "route", notif_route, update_modified=False)
		else:
			notif_route = notif.route

		user_devs = devices_by_user.get(u, [])
		if not user_devs:
			continue

		if blocked:
			for d in user_devs:
				_write_log(notif, d, "SKIPPED", blocked.get("code") or "CONFIG_BLOCKED")
				skipped_count += 1
			continue

		if u in disabled_users:
			for d in user_devs:
				_write_log(notif, d, "SKIPPED", "PREFERENCE_DISABLED")
				skipped_count += 1
			continue

		for d in user_devs:
			raw_token = _get_fcm_token(d)
			if not raw_token:
				_write_log(notif, d, "SKIPPED", "NO_FCM_TOKEN")
				skipped_count += 1
				continue

			u_lang = user_langs.get(u) or getattr(d, "app_language", None) or "en"
			is_ar = str(u_lang).strip().lower().startswith("ar")
			vis_title = (notif.title_ar if is_ar else notif.title_en) or notif.title_en or notif.title_ar
			vis_body = (notif.body_ar if is_ar else notif.body_en) or notif.body_en or notif.body_ar

			payload = build_data_payload(
				nid=notif.name,
				event=event_key or notif.notification_type or "system",
				cat=cat_doc.category_key if cat_doc else "announcements",
				route=notif_route,
				ref_dt=reference_doctype or "",
				ref_dn=reference_name or "",
				ts=now_datetime().isoformat(),
			)
			dedup_key = _build_dedup_key(d.name, notif)
			log_name = _write_log(notif, d, "PENDING", dedup_key=dedup_key)
			send_jobs.append((log_name, raw_token, vis_title, vis_body, cat_doc.category_key if cat_doc else "announcements", payload, notif.name))

	if not send_jobs:
		return {"sent": 0, "skipped": skipped_count, "failed": 0}

	results: list[tuple[str, str, str, str | None, int | None, str | None, str | None]] = []
	with ThreadPoolExecutor(max_workers=push_concurrency) as pool:
		future_map = {
			pool.submit(
				send_hybrid_message,
				token,
				title=vis_title,
				body=vis_body,
				data=payload,
				category_key=cat_key,
				ref_doctype=reference_doctype,
				ref_name=reference_name,
				high_priority=high_priority,
				ttl_seconds=effective_ttl,
				accent_color=accent_color,
			): (log_name, token)
			for log_name, token, vis_title, vis_body, cat_key, payload, _nid in send_jobs
		}
		for fut in as_completed(future_map):
			log_name, token = future_map[fut]
			try:
				msg_id = fut.result()
				results.append(("SENT", log_name, token, msg_id, None, None, None))
			except InvalidTokenError as exc:
				results.append(("INVALID", log_name, token, None, None, exc.code, str(exc)))
			except ConfigFCMError as exc:
				results.append(("CONFIG_ERR", log_name, token, None, -1, exc.code, str(exc)))
			except FCMError as exc:
				results.append(("FAILED", log_name, token, None, exc.retry_after_seconds if exc.retryable else -1, exc.code, str(exc)))
			except Exception as exc:
				results.append(("FAILED", log_name, token, None, -1, "UNEXPECTED", str(exc)))

	for status_kind, log_name, token, msg_id, retry_secs, err_code, err_msg in results:
		if status_kind == "SENT":
			frappe.db.set_value(
				"Mobile Push Log",
				log_name,
				{
					"status": "SENT",
					"attempt_count": 1,
					"provider_message_id": (msg_id or "")[:255],
					"sent_at": now_datetime(),
					"error_code": None,
					"next_retry_at": None,
				},
				update_modified=False,
			)
			if log_success:
				_write_mobile_push_log(log_name, "SUCCESS", "SENT")
			sent_count += 1
		elif status_kind == "INVALID":
			_deactivate_fcm_token(token)
			frappe.db.set_value(
				"Mobile Push Log",
				log_name,
				{"status": "FAILED", "attempt_count": 1, "error_code": (err_code or "UNREGISTERED")[:100]},
				update_modified=False,
			)
			_write_mobile_push_log(log_name, "FAILED", (err_code or "UNREGISTERED")[:100])
			failed_count += 1
		elif status_kind == "CONFIG_ERR":
			_record_fcm_config_error(err_code or "PERMISSION_DENIED", err_msg or "FCM config error")
			frappe.db.set_value(
				"Mobile Push Log",
				log_name,
				{"status": "FAILED", "attempt_count": 1, "error_code": (err_code or "PERMISSION_DENIED")[:100], "next_retry_at": None},
				update_modified=False,
			)
			_write_mobile_push_log(log_name, "FAILED", (err_code or "PERMISSION_DENIED")[:100])
			failed_count += 1
		else:
			next_retry = None
			if retry_secs is None:
				next_retry = _cap_retry_to_ttl(now_datetime(), effective_ttl, _compute_backoff_seconds(1))
			elif retry_secs > 0:
				next_retry = _cap_retry_to_ttl(now_datetime(), effective_ttl, retry_secs)
			frappe.db.set_value(
				"Mobile Push Log",
				log_name,
				{
					"status": "FAILED",
					"attempt_count": 1,
					"error_code": (err_code or "FAILED")[:100],
					"next_retry_at": next_retry,
				},
				update_modified=False,
			)
			_write_mobile_push_log(log_name, "FAILED", (err_code or "FAILED")[:100])
			failed_count += 1

	if announcement_name and sent_count > 0 and frappe.db.exists("Mobile Announcement", announcement_name):
		try:
			cur = cint(frappe.db.get_value("Mobile Announcement", announcement_name, "pushed_count") or 0)
			frappe.db.set_value(
				"Mobile Announcement",
				announcement_name,
				"pushed_count",
				cur + sent_count,
				update_modified=False,
			)
		except Exception:
			pass

	return {"sent": sent_count, "skipped": skipped_count, "failed": failed_count}


# ---------------------------------------------------------------------------
# Payload builder
# ---------------------------------------------------------------------------


def _build_payload_for_device(notif, category, device, *, route_override: str | None = None) -> tuple[str, str, dict[str, str]]:
	"""Return (localized_title, localized_body, data_dict) per recipient language."""
	lang = resolve_recipient_language(notif.user, device)
	is_ar = lang == "ar"
	title = (notif.title_ar if is_ar else notif.title_en) or notif.title_en or notif.title_ar or "Primers Mobile"
	body = (notif.body_ar if is_ar else notif.body_en) or notif.body_en or notif.body_ar or ""

	from primer_mobile.notifications.fcm import build_data_payload

	extra: dict[str, Any] = {}
	if category and category.action_set == "approve_reject":
		extra["actions"] = "approve,reject"
	if notif.notification_type == "session_revoked" or notif.event_key == "session.revoked_elsewhere":
		extra["session_revoked"] = "1"
	if notif.notification_type == "config_changed":
		extra["config_changed"] = "1"
		extra["silent"] = "1"

	data = build_data_payload(
		nid=notif.name,
		event=getattr(notif, "event_key", None) or notif.notification_type or "system",
		cat=category.category_key if category else "system",
		route=route_override or notif.route or f"/notification/{notif.name}",
		ref_dt=notif.reference_doctype or "",
		ref_dn=notif.reference_name or "",
		ts=now_datetime().isoformat(),
		extra=extra,
	)
	return title, body, data


# ---------------------------------------------------------------------------
# Preference and quiet-hours checks
# ---------------------------------------------------------------------------


def _user_has_enabled(user: str, category) -> bool:
	if cint(category.mandatory):
		return True
	override = frappe.db.get_value(
		"Mobile User Category Pref",
		{"parent": user, "parenttype": "Mobile User Settings", "category": category.name},
		"enabled",
	)
	if override is None:
		return bool(cint(category.default_enabled))
	return bool(cint(override))


def _in_quiet_hours(user: str, device_name: str) -> bool:
	pref = frappe.db.get_value(
		"Mobile User Settings",
		user,
		["quiet_hours_enabled", "quiet_hours_start", "quiet_hours_end", "timezone"],
		as_dict=True,
	)
	if not pref or not cint(pref.quiet_hours_enabled) or not pref.quiet_hours_start or not pref.quiet_hours_end:
		return False

	now_dt = now_datetime()
	tz_name = pref.timezone or get_system_timezone()
	try:
		import pytz

		tz = pytz.timezone(tz_name)
		if getattr(now_dt, "tzinfo", None) is None:
			sys_tz = pytz.timezone(get_system_timezone())
			now_dt = sys_tz.localize(now_dt)
		local_now = now_dt.astimezone(tz)
	except Exception:
		local_now = now_dt

	current_time = local_now.time().replace(second=0, microsecond=0)
	start = _parse_time(pref.quiet_hours_start)
	end = _parse_time(pref.quiet_hours_end)
	if start is None or end is None:
		return False
	if start <= end:
		return start <= current_time <= end
	return current_time >= start or current_time <= end


def _parse_time(value) -> time | None:
	if not value:
		return None
	try:
		parts = str(value).split(":")
		return time(int(parts[0]), int(parts[1]))
	except (ValueError, IndexError):
		return None


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------


def _build_dedup_key(device_name: str, notif) -> str:
	raw = "|".join(
		[
			device_name,
			str(notif.name or ""),
			str(getattr(notif, "event_key", "") or notif.notification_type or ""),
		]
	)
	return hashlib.sha256(raw.encode()).hexdigest()


def _already_sent(dedup_key: str) -> bool:
	return bool(frappe.db.exists("Mobile Push Log", {"dedup_key": dedup_key, "status": "SENT"}))


# ---------------------------------------------------------------------------
# Sending helpers
# ---------------------------------------------------------------------------


def _attempt_send(
	log_name: str,
	notif,
	device,
	fcm_token: str,
	category,
	*,
	silent: bool = False,
	tag_override: str | None = None,
	timeout: int = 10,
) -> dict[str, Any]:
	from primer_mobile.notifications.fcm import (
		ConfigFCMError,
		FCMError,
		InvalidTokenError,
		readable_fcm_error,
		send_hybrid_message,
	)

	attempt_count = (frappe.db.get_value("Mobile Push Log", log_name, "attempt_count") or 0) + 1
	ttl_seconds = _event_ttl(notif)
	high_priority = ((category.importance == "high") if category else True) and not silent
	title, body, data = _build_payload_for_device(notif, category, device)

	try:
		settings = frappe.get_cached_doc("Primers Mobile Settings")
		accent = getattr(settings, "accent_color", None) or "#00BFFF"
	except Exception:
		accent = "#00BFFF"

	try:
		message_id = send_hybrid_message(
			fcm_token,
			title=title,
			body=body,
			data=data,
			category_key=category.category_key if category else "system",
			ref_doctype=notif.reference_doctype,
			ref_name=notif.reference_name,
			tag=tag_override,
			high_priority=high_priority,
			ttl_seconds=ttl_seconds,
			accent_color=accent,
			silent=silent or (notif.notification_type == "config_changed"),
			timeout=timeout,
		)
		frappe.db.set_value(
			"Mobile Push Log",
			log_name,
			{
				"status": "SENT",
				"attempt_count": attempt_count,
				"provider_message_id": (message_id or "")[:255],
				"sent_at": now_datetime(),
				"error_code": None,
				"next_retry_at": None,
			},
			update_modified=False,
		)
		try:
			if cint(frappe.db.get_single_value("Primers Mobile Settings", "log_successful_pushes")):
				_write_mobile_push_log(log_name, "SUCCESS", "SENT")
		except Exception:
			pass
		return {"status": "SENT", "push_log_id": log_name, "error_code": None, "error_message": None}
	except InvalidTokenError as exc:
		_deactivate_fcm_token(fcm_token)
		frappe.db.set_value(
			"Mobile Push Log",
			log_name,
			{"status": "FAILED", "attempt_count": attempt_count, "error_code": exc.code[:100], "next_retry_at": None},
			update_modified=False,
		)
		_write_mobile_push_log(log_name, "FAILED", exc.code[:100])
		return {"status": "FAILED", "push_log_id": log_name, "error_code": exc.code, "error_message": readable_fcm_error(exc.code, str(exc))}
	except ConfigFCMError as exc:
		_record_fcm_config_error(exc.code, str(exc))
		frappe.db.set_value(
			"Mobile Push Log",
			log_name,
			{"status": "FAILED", "attempt_count": attempt_count, "error_code": exc.code[:100], "next_retry_at": None},
			update_modified=False,
		)
		_write_mobile_push_log(log_name, "FAILED", exc.code[:100])
		return {"status": "FAILED", "push_log_id": log_name, "error_code": exc.code, "error_message": readable_fcm_error(exc.code, str(exc))}
	except FCMError as exc:
		next_retry = None
		if exc.retryable:
			delay = exc.retry_after_seconds if getattr(exc, "retry_after_seconds", None) else _compute_backoff_seconds(attempt_count)
			next_retry = _cap_retry_to_ttl(getattr(notif, "creation", None) or now_datetime(), ttl_seconds, delay)
		else:
			if exc.code == "INVALID_ARGUMENT":
				frappe.log_error(title=f"FCM payload bug ({log_name}): {exc}")
		frappe.db.set_value(
			"Mobile Push Log",
			log_name,
			{
				"status": "FAILED",
				"attempt_count": attempt_count,
				"error_code": exc.code[:100],
				"next_retry_at": next_retry,
			},
			update_modified=False,
		)
		_write_mobile_push_log(log_name, "FAILED", exc.code[:100])
		return {"status": "FAILED", "push_log_id": log_name, "error_code": exc.code, "error_message": readable_fcm_error(exc.code, str(exc))}
	except Exception as exc:
		frappe.log_error(title=f"Unexpected FCM error for push log {log_name}")
		frappe.db.set_value(
			"Mobile Push Log",
			log_name,
			{"status": "FAILED", "attempt_count": attempt_count, "error_code": "UNEXPECTED", "next_retry_at": None},
			update_modified=False,
		)
		_write_mobile_push_log(log_name, "FAILED", "UNEXPECTED")
		return {"status": "FAILED", "push_log_id": log_name, "error_code": "UNEXPECTED", "error_message": str(exc)}


def _retry_log(log_name: str, notification_name: str, device_name: str) -> None:
	try:
		notif = frappe.get_doc("Mobile Notification", notification_name)
		device = frappe.get_doc("Mobile Device", device_name)
	except frappe.DoesNotExistError:
		frappe.db.set_value("Mobile Push Log", log_name, {"status": "FAILED", "error_code": "DOC_MISSING", "next_retry_at": None})
		return

	raw_token = _get_fcm_token(device)
	if not raw_token or not cint(device.enabled):
		frappe.db.set_value("Mobile Push Log", log_name, {"status": "SKIPPED", "error_code": "NO_TOKEN_OR_DISABLED", "next_retry_at": None})
		return

	category = frappe.get_doc("Mobile Notification Category", notif.category) if notif.category else None
	_attempt_send(log_name, notif, device, raw_token, category)


def _get_fcm_token(device) -> str | None:
	try:
		token = frappe.get_doc("Mobile Device", device.name).get_password("fcm_token", raise_exception=False)
		return token if token else None
	except Exception:
		return None


def _deactivate_fcm_token(token: str) -> None:
	"""Clear the FCM token on any device that holds this exact token (by hash)."""
	token_hash = hashlib.sha256(token.encode()).hexdigest()
	devices = frappe.get_all(
		"Mobile Device",
		filters={"fcm_token_hash": token_hash},
		pluck="name",
	)
	for device_name in devices:
		try:
			from frappe.utils.password import remove_encrypted_password

			remove_encrypted_password("Mobile Device", device_name, "fcm_token")
			frappe.db.set_value(
				"Mobile Device",
				device_name,
				{"fcm_token_hash": "", "fcm_token_updated_at": None},
				update_modified=False,
			)
		except Exception:
			frappe.log_error(title=f"Failed to deactivate FCM token on device {device_name}")


def _write_mobile_push_log(push_log_name: str, status: str, code: str) -> None:
	try:
		if not frappe.db.table_exists("Mobile Log"):
			return
		row = frappe.db.get_value("Mobile Push Log", push_log_name, ["user", "device", "category"], as_dict=True) or {}
		frappe.get_doc(
			{
				"doctype": "Mobile Log",
				"log_type": "Push",
				"status": status,
				"code": code,
				"user": row.get("user"),
				"device": row.get("device"),
				"message": f"Push {row.get('category') or ''}: {code}",
				"request_id": push_log_name,
			}
		).insert(ignore_permissions=True)
	except Exception:
		pass


def _write_log(
	notif,
	device,
	status: str,
	error_code: str | None = None,
	dedup_key: str | None = None,
) -> str:
	log = frappe.get_doc(
		{
			"doctype": "Mobile Push Log",
			"notification": notif.name,
			"device": device.name,
			"user": notif.user,
			"category": notif.category,
			"notification_type": notif.notification_type,
			"source_doctype": notif.reference_doctype,
			"source_name": notif.reference_name,
			"dedup_key": dedup_key or "",
			"status": status,
			"error_code": (error_code or "")[:100],
			"attempt_count": 0,
			"sent_at": now_datetime() if status == "SENT" else None,
		}
	)
	log.insert(ignore_permissions=True)
	if status == "SKIPPED" and frappe.db.table_exists("Mobile Log"):
		try:
			frappe.get_doc(
				{
					"doctype": "Mobile Log",
					"log_type": "Push",
					"status": "SKIPPED",
					"code": (error_code or "SKIPPED")[:100],
					"user": notif.user,
					"device": device.name,
					"message": f"Push {notif.category or ''}: {error_code or 'SKIPPED'}",
					"request_id": log.name,
				}
			).insert(ignore_permissions=True)
		except Exception:
			pass
	return log.name
