"""Device management endpoints — FCM token registration, unregistration."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from primer_mobile.core.mobile_api import require_mobile_session
from primer_mobile.notifications.service import register_fcm_token, unregister_fcm_token


@frappe.whitelist(methods=["POST"])
def register_push_token(token: str) -> dict:
	"""Register or update the FCM push token for the current device.

	The raw token is stored encrypted server-side and never returned.

	Request body: { "token": "<FCM registration token>" }
	Response: { "registered": true }
	"""
	require_mobile_session()
	device_id = frappe.get_request_header("X-Device-Id")
	if not device_id:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("X-Device-Id header is required."), frappe.ValidationError)
	return register_fcm_token(frappe.session.user, device_id, token)


@frappe.whitelist(methods=["POST"])
def unregister_push_token() -> dict:
	"""Clear the FCM token for this device (logout/token reset).

	Response: { "unregistered": true }
	"""
	require_mobile_session()
	device_id = frappe.get_request_header("X-Device-Id")
	if not device_id:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("X-Device-Id header is required."), frappe.ValidationError)
	return unregister_fcm_token(frappe.session.user, device_id)


# Kept for backwards compatibility
@frappe.whitelist(methods=["POST"])
def register_fcm(token: str) -> dict:
	"""Deprecated alias for register_push_token."""
	require_mobile_session()
	return register_push_token(token)


@frappe.whitelist(methods=["POST"])
def send_test_push() -> dict:
	"""Send test.push INLINE (8s timeout) to the calling device only; max 3/minute."""
	require_mobile_session()
	device_id = frappe.get_request_header("X-Device-Id")
	if not device_id:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("X-Device-Id header is required."), frappe.ValidationError)

	rate_key = f"pm:rate:test_push:{device_id}"
	try:
		cnt = cint(frappe.cache.get_value(rate_key) or 0) + 1
		if cnt > 3:
			frappe.local.response.http_status_code = 429
			frappe.throw(_("Test push rate limit exceeded (max 3 per minute)."), frappe.TooManyRequestsError, title="RATE_LIMITED")
		frappe.cache.set_value(rate_key, cnt, expires_in_sec=60)
	except frappe.TooManyRequestsError:
		raise
	except Exception:
		pass

	dev_name = frappe.db.get_value("Mobile Device", {"user": frappe.session.user, "device_id": device_id, "enabled": 1}, "name")
	if not dev_name:
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Active device not found."), frappe.DoesNotExistError)

	from primer_mobile.notifications.emitter import emit

	res = emit(
		"test.push",
		frappe.session.user,
		context={"timestamp": str(now_datetime())[:19]},
		target_device=dev_name,
		enqueue=False,
		inline_timeout=8,
	)
	push_results = res.get("push_results") or []
	first = push_results[0] if push_results else {}
	notif_id = (res.get("notification_ids") or [None])[0]
	return {
		"notification_id": notif_id,
		"push_log_id": first.get("push_log_id"),
		"status": first.get("status") or "SKIPPED",
		"error_code": first.get("error_code"),
		"error_message": first.get("error_message") or (None if first.get("status") == "SENT" else "Push could not be dispatched."),
	}
