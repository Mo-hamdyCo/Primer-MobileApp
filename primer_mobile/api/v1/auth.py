"""Mobile-session exchange endpoints; native Frappe login/2FA runs first."""

from __future__ import annotations

import frappe

from primer_mobile.core.auth import (
	issue_session as create_mobile_session,
	revoke_current_session,
	rotate_refresh_session,
)
from primer_mobile.core.auth_log import log_auth_event
from primer_mobile.core.errors import make_error_response


def _return_structured_exception(exc: Exception) -> dict:
	payload = getattr(exc, "payload", None)
	status_code = getattr(exc, "http_status_code", None)
	if isinstance(payload, dict) and payload.get("code"):
		frappe.local.response.http_status_code = status_code or 400
		if payload.get("retry_after_seconds") is not None:
			frappe.local.response["Retry-After"] = str(payload["retry_after_seconds"])
		return payload
	if isinstance(exc, frappe.AuthenticationError):
		return make_error_response("SESSION_REVOKED", http_status_code=401)
	if isinstance(exc, frappe.PermissionError):
		return make_error_response("NO_PROFILE", http_status_code=403)
	frappe.log_error(title="primer_mobile auth endpoint error", message=frappe.get_traceback())
	return make_error_response("INTERNAL_ERROR", http_status_code=500)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def issue_session(device_id: str | None = None, platform: str = "ANDROID", app_version_code: int | None = None, device_name: str | None = None) -> dict:
	"""Exchange an already-authenticated native Frappe session for mobile tokens."""
	if frappe.session.user == "Guest":
		log_auth_event(step="issue_session", outcome="rejected", code="INVALID_CREDENTIALS", user="Guest", device_id=device_id)
		return make_error_response("INVALID_CREDENTIALS", http_status_code=401)
	try:
		platform = (platform or "ANDROID").strip().upper()
		return create_mobile_session(frappe.session.user, device_id or "", platform, app_version_code, device_name)
	except Exception as exc:
		return _return_structured_exception(exc)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def refresh(refresh_token: str | None = None, device_id: str | None = None) -> dict:
	try:
		return rotate_refresh_session(refresh_token or "", device_id or "")
	except Exception as exc:
		return _return_structured_exception(exc)


@frappe.whitelist(methods=["POST"])
def logout() -> dict:
	revoke_current_session()
	return {"revoked": True}
