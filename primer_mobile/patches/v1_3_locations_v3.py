"""Idempotent Phase 5 migration: location applies_to defaults and Employee Checkin map fields."""

from __future__ import annotations

import frappe


def execute() -> None:
	from primer_mobile.install import setup_custom_fields

	setup_custom_fields()
	if frappe.db.table_exists("Mobile Location") and frappe.get_meta("Mobile Location").has_field("applies_to"):
		locs = frappe.get_all(
			"Mobile Location",
			filters={"applies_to": ["in", ["", None]]},
			fields=["name", "branch"],
		)
		for loc in locs:
			applies_to = "Branch" if loc.get("branch") else "All"
			frappe.db.set_value("Mobile Location", loc.name, "applies_to", applies_to, update_modified=False)
	frappe.db.commit()
