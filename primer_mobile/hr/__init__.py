"""HRMS integration helpers for attendance deductions, check-in enrichment, and mission sync."""

from __future__ import annotations

import frappe


def is_hrms_installed() -> bool:
	"""True only when the HRMS app is installed on the site."""
	try:
		return "hrms" in (frappe.get_installed_apps() or [])
	except Exception:
		return False
