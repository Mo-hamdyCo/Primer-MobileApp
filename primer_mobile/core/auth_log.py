"""Structured auth event logger (writes safe non-secret lines to logs/primer_mobile_auth.log)."""

from __future__ import annotations

import hashlib
import json

import frappe
from frappe.utils import now_datetime


def device_hash8(device_id: str | None) -> str:
	if not device_id:
		return "none"
	return hashlib.sha256(str(device_id).encode()).hexdigest()[:8]


def log_auth_event(
	*,
	step: str,
	outcome: str,
	code: str = "OK",
	user: str | None = None,
	device_id: str | None = None,
	request_id: str | None = None,
) -> None:
	"""Write one compact structured line per auth event. NEVER logs passwords, tokens, cookies, or full device_id."""
	try:
		rid = request_id or getattr(frappe.local, "pm_request_id", None) or frappe.generate_hash(length=10)
		entry = {
			"time": now_datetime().strftime("%Y-%m-%d %H:%M:%S"),
			"request_id": rid,
			"user": user or getattr(frappe.session, "user", None) or "Guest",
			"device_hash8": device_hash8(device_id),
			"step": step,
			"outcome": outcome,
			"code": code,
		}
		logger_factory = getattr(frappe, "logger", None)
		if callable(logger_factory):
			logger = logger_factory("primer_mobile.auth", allow_site=True, file_count=5)
			logger.info(json.dumps(entry, ensure_ascii=False))
	except Exception:
		pass
