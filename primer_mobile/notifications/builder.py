"""High-level notification builder (kept backwards-compatible on top of hardened FCM)."""

from __future__ import annotations

import frappe
from frappe.utils import now_datetime


def send_notification(
	user: str,
	category_key: str,
	notification_type: str,
	title_en: str,
	title_ar: str,
	*,
	body_en: str = "",
	body_ar: str = "",
	source_doctype: str | None = None,
	source_name: str | None = None,
	route: str | None = None,
	event_key: str | None = None,
	enqueue: bool = True,
) -> str | None:
	"""Create a Mobile Notification and dispatch hardened hybrid FCM to active devices."""
	category_name = frappe.db.get_value(
		"Mobile Notification Category",
		{"category_key": category_key, "enabled": 1},
		"name",
	)
	if not category_name:
		frappe.log_error(title=f"send_notification: unknown or disabled category '{category_key}'")
		return None

	notif_doc = frappe.get_doc(
		{
			"doctype": "Mobile Notification",
			"user": user,
			"category": category_name,
			"notification_type": notification_type,
			"event_key": event_key or "",
			"title_en": (title_en or "")[:255],
			"title_ar": (title_ar or "")[:255],
			"body_en": (body_en or "")[:1000],
			"body_ar": (body_ar or "")[:1000],
			"reference_doctype": source_doctype,
			"reference_name": source_name,
			"route": (route or "")[:500],
			"sent_at": now_datetime(),
		}
	)
	notif_doc.insert(ignore_permissions=True)
	notification_name = notif_doc.name

	if enqueue:
		frappe.enqueue(
			"primer_mobile.notifications.builder._dispatch_to_user_devices",
			notification_name=notification_name,
			user=user,
			queue="short",
			enqueue_after_commit=True,
		)
	else:
		_dispatch_to_user_devices(notification_name, user)

	return notification_name


def _dispatch_to_user_devices(notification_name: str, user: str) -> None:
	from primer_mobile.notifications.dispatcher import dispatch_push

	devices = frappe.get_all(
		"Mobile Device",
		filters={"user": user, "enabled": 1, "status": "ACTIVE", "fcm_token_hash": ["!=", ""]},
		pluck="name",
	)
	for device_name in devices:
		try:
			dispatch_push(notification_name, device_name)
		except Exception:
			frappe.log_error(title=f"dispatch_push failed for notification {notification_name} device {device_name}")
