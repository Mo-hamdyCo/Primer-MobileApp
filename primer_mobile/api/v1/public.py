"""Guest endpoints with no access to personal or configuration secrets."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, get_url


def _is_https_request() -> bool:
	"""Detect HTTPS even behind Nginx/proxy TLS termination."""
	try:
		proto = (frappe.get_request_header("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
		if proto == "https":
			return True
		ssl_hdr = (frappe.get_request_header("X-Forwarded-Ssl") or "").strip().lower()
		if ssl_hdr == "on":
			return True
		req = getattr(frappe, "request", None)
		if req is not None and (getattr(req, "scheme", "") or "").strip().lower() == "https":
			return True
	except Exception:
		pass
	return False


def _resolve_canonical_url(settings) -> str:
	"""Return configured server URL or request URL without downgrading HTTPS to HTTP behind a proxy."""
	url = (getattr(settings, "server_url", None) or "").strip() or (get_url() or "").strip()
	url = url.rstrip("/")
	if url.startswith("http://") and _is_https_request():
		url = "https://" + url[len("http://"):]
	return url


@frappe.whitelist(allow_guest=True, methods=["GET"])
def handshake(app_version_code: int | None = None) -> dict:
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	version = cint(app_version_code)
	status = "OK"
	if not settings.enabled:
		status = "DISABLED"
	elif settings.maintenance_mode:
		status = "MAINTENANCE"
	elif version and version < cint(settings.min_version_code):
		status = "UPDATE_REQUIRED"
	return {
		"api_version": cint(settings.api_version),
		"status": status,
		"min_version_code": cint(settings.min_version_code),
		"latest_version_code": cint(settings.latest_version_code),
		"latest_version_name": settings.latest_version_name,
		"force_update": cint(settings.force_update),
		"message": settings.maintenance_message_ar if frappe.local.lang == "ar" else settings.maintenance_message_en,
		"canonical_url": _resolve_canonical_url(settings),
		"company_name": settings.app_display_name or frappe.db.get_default("company") or "Primers Mobile",
		"logo_url": getattr(settings, "brand_logo", None) or getattr(settings, "company_logo", None) or None,
	}
