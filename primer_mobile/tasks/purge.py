"""Scheduled maintenance tasks — device session expiry, push retry, data purge."""

from __future__ import annotations

import frappe
from frappe.utils import add_days, cint, now_datetime


def expire_mobile_sessions() -> None:
	"""Revoke Mobile Device sessions whose refresh token has explicitly expired. Runs hourly."""
	now = now_datetime()
	expired = frappe.get_all(
		"Mobile Device",
		filters={"status": "ACTIVE", "refresh_expires_at": ["<", now]},
		pluck="name",
	)
	for name in expired:
		frappe.db.set_value(
			"Mobile Device",
			name,
			{
				"status": "REVOKED",
				"status_reason": "REFRESH_EXPIRED",
				"revoked_at": now,
				"access_token_hash": "",
				"refresh_token_hash": "",
			},
			update_modified=False,
		)


def retry_failed_pushes() -> None:
	"""Retry FAILED push log entries that are past their next_retry_at. Runs every 15 min."""
	try:
		from primer_mobile.notifications.dispatcher import retry_pending_pushes

		retry_pending_pushes()
	except Exception:
		frappe.log_error(title="Primers Mobile: push retry job failed")


def purge_expired_mobile_data() -> None:
	"""Delete old operational logs per log_retention_days. Runs daily."""
	settings = frappe.get_single("Primers Mobile Settings")
	now = now_datetime()
	retention_days = cint(getattr(settings, "log_retention_days", None)) or 90
	cutoff = add_days(now, -retention_days)

	frappe.db.delete("Mobile Checkin Attempt", {"modified": ["<", cutoff]})
	frappe.db.delete(
		"Mobile Push Log",
		{"status": ["in", ["SENT", "SKIPPED", "FAILED"]], "modified": ["<", cutoff]},
	)
	frappe.db.delete("Mobile Notification", {"modified": ["<", cutoff]})
	frappe.db.delete("Mobile Idempotency Record", {"expires_at": ["<", now]})
	frappe.db.delete("Mobile Temporary Upload", {"expires_at": ["<", now]})
