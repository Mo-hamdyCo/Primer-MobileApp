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
	_mark_ghost_devices_stale(now)
	_delete_in_batches(
		"Mobile Device",
		{"status": ["in", ["REVOKED", "SIGNED_OUT", "STALE"]], "modified": ["<", cutoff]},
	)
	_prune_stale_fcm_tokens(now)


def _mark_ghost_devices_stale(now=None, window_days: int = 30) -> int:
	"""Invariant I6: mark ACTIVE devices unseen for >30 days STALE without clearing session hashes."""
	if not frappe.db.table_exists("Mobile Device"):
		return 0
	now = now or now_datetime()
	ghost_cutoff = add_days(now, -cint(window_days or 30))
	rows = frappe.get_all(
		"Mobile Device",
		filters={"status": "ACTIVE"},
		fields=["name", "last_seen_at", "creation"],
		limit_page_length=5000,
	)
	marked = 0
	for d in rows:
		ref_dt = d.get("last_seen_at") or d.get("creation")
		if ref_dt and str(ref_dt) >= str(ghost_cutoff):
			continue
		frappe.db.set_value(
			"Mobile Device",
			d.name,
			{"status": "STALE", "status_reason": "GHOST_30D"},
			update_modified=False,
		)
		marked += 1
	return marked


def _prune_stale_fcm_tokens(now=None) -> int:
	"""Clear FCM tokens inactive for >= 270 days (FCM expires long-idle tokens)."""
	if not frappe.db.table_exists("Mobile Device"):
		return 0
	now = now or now_datetime()
	stale_cutoff = add_days(now, -270)
	stale_devices = frappe.get_all(
		"Mobile Device",
		filters={"fcm_token_hash": ["!=", ""], "modified": ["<", stale_cutoff]},
		fields=["name", "fcm_token_updated_at", "last_seen_at"],
		limit_page_length=500,
	)
	pruned = 0
	for d in stale_devices:
		ref_dt = d.get("fcm_token_updated_at") or d.get("last_seen_at")
		if ref_dt and ref_dt >= stale_cutoff:
			continue
		try:
			from frappe.utils.password import remove_encrypted_password

			remove_encrypted_password("Mobile Device", d.name, "fcm_token")
			frappe.db.set_value(
				"Mobile Device",
				d.name,
				{"fcm_token_hash": "", "fcm_token_updated_at": None},
				update_modified=False,
			)
			pruned += 1
		except Exception:
			frappe.log_error(title=f"Failed to prune stale FCM token on {d.name}")
	return pruned
