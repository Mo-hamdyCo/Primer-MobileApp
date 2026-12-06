"""Idempotent patch: seed notification categories, event table rows, and Settings defaults."""

from __future__ import annotations

import frappe
from frappe.utils import cint

from primer_mobile.notifications.events import CATEGORIES_CATALOG, EVENTS


def seed_notifications_catalog() -> dict[str, int]:
	"""Idempotently seed categories, notification_events child rows, and notification settings.

	Never overwrites existing admin edits on Mobile Notification Category or notification_events.
	"""
	cats_created = 0
	events_created = 0

	if frappe.db.table_exists("Mobile Notification Category"):
		has_missions = frappe.db.table_exists("Mobile Mission")
		for cat in CATEGORIES_CATALOG:
			key = cat["category_key"]
			if key == "missions" and not has_missions:
				continue
			if not frappe.db.exists("Mobile Notification Category", key):
				frappe.get_doc(
					{
						"doctype": "Mobile Notification Category",
						"description": cat.get("description_ar") or cat.get("description_en") or "",
						**cat,
					}
				).insert(ignore_permissions=True)
				cats_created += 1
			else:
				updates = {}
				for field in ("description_en", "description_ar", "label_en", "label_ar"):
					val = frappe.db.get_value("Mobile Notification Category", key, field)
					if val is None or val == "":
						updates[field] = cat.get(field, "")
				if updates:
					frappe.db.set_value("Mobile Notification Category", key, updates, update_modified=False)

	settings = frappe.get_single("Primers Mobile Settings")
	changed = False

	if not getattr(settings, "hr_alert_roles", None):
		settings.hr_alert_roles = "HR Manager"
		changed = True
	if cint(getattr(settings, "reminder_checkin_minutes_before", 0)) <= 0:
		settings.reminder_checkin_minutes_before = 15
		changed = True
	if cint(getattr(settings, "reminder_checkout_minutes_after", 0)) <= 0:
		settings.reminder_checkout_minutes_after = 30
		changed = True
	if not getattr(settings, "digest_time", None):
		settings.digest_time = "09:00:00"
		changed = True

	if frappe.db.table_exists("Mobile Notification Event"):
		existing_keys = {
			row.event_key
			for row in (getattr(settings, "notification_events", None) or [])
			if getattr(row, "event_key", None)
		}
		for key, spec in EVENTS.items():
			if key.startswith("mission.") and not frappe.db.table_exists("Mobile Mission"):
				continue
			if key in existing_keys:
				continue
			settings.append(
				"notification_events",
				{
					"event_key": key,
					"category": spec["category"],
					"tier": spec["tier"],
					"enabled": 1 if spec.get("default_enabled", True) else 0,
					"send_push": 1 if spec.get("send_push", True) else 0,
				},
			)
			events_created += 1
			changed = True

	if changed:
		settings.save(ignore_permissions=True)

	return {"categories_created": cats_created, "events_created": events_created}


def execute() -> None:
	seed_notifications_catalog()
