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


def _delete_in_batches(doctype: str, filters: dict, chunk_size: int = 5000) -> int:
	"""Delete expired rows in chunks of 5,000 with explicit commits to avoid table locks."""
	if not frappe.db.table_exists(doctype):
		return 0
	total = 0
	while True:
		names = frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=chunk_size)
		if not names:
			break
		frappe.db.delete(doctype, {"name": ["in", names]})
		frappe.db.commit()
		total += len(names)
		if len(names) < chunk_size:
			break
	return total


def purge_expired_mobile_data() -> None:
	"""Delete old operational logs in batches of 5,000 per log_retention_days. Runs daily."""
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	now = now_datetime()
	retention_days = cint(getattr(settings, "log_retention_days", None)) or 90
	cutoff = add_days(now, -retention_days)

	_delete_in_batches("Mobile Log", {"modified": ["<", cutoff]})
	_delete_in_batches("Mobile Checkin Attempt", {"modified": ["<", cutoff]})
	_delete_in_batches(
		"Mobile Push Log",
		{"status": ["in", ["SENT", "SKIPPED", "FAILED"]], "modified": ["<", cutoff]},
	)
	_delete_in_batches("Mobile Notification", {"modified": ["<", cutoff]})
	_delete_in_batches("Mobile Idempotency Record", {"expires_at": ["<", now]})
	_delete_in_batches("Mobile Temporary Upload", {"expires_at": ["<", now]})
