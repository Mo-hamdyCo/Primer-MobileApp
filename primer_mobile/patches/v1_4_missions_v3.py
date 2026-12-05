"""Idempotent Phase 8 migration: add pm_mission custom field and seed mission features."""

from __future__ import annotations

import frappe


def execute() -> None:
	from primer_mobile.install import setup_custom_fields

	setup_custom_fields()
	if frappe.db.table_exists("Mobile Feature") and not frappe.db.exists("Mobile Feature", "missions"):
		try:
			frappe.get_doc(
				{
					"doctype": "Mobile Feature",
					"feature_key": "missions",
					"feature_name": "Missions",
					"label_en": "Field Missions",
					"label_ar": "المأموريات",
					"route_key": "missions",
					"module_key": "hr",
					"sort_order": 55,
					"release_state": "AVAILABLE",
					"icon": "navigation",
					"enabled": 1,
					"always_allowed": 1,
					"badge_source": "none",
				}
			).insert(ignore_permissions=True)
		except Exception:
			pass
	frappe.db.commit()
