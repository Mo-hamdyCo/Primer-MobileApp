"""Idempotent Desk sync: repair plural Workspace links/shortcuts and reload DocTypes & Workspace."""

from __future__ import annotations

import frappe

_PLURAL_TO_SINGULAR = {
	"Mobile Logs": "Mobile Log",
	"Mobile Missions": "Mobile Mission",
	"Mobile Locations": "Mobile Location",
	"Mobile Devices": "Mobile Device",
	"Mobile Notifications": "Mobile Notification",
	"Mobile Features": "Mobile Feature",
	"Mobile Doc Configs": "Mobile Doc Config",
	"Mobile Access Profiles": "Mobile Access Profile",
}


def sync_workspace_and_routes() -> None:
	"""Fix any legacy customized plural Workspace targets in DB and reload standard Workspace."""
	for bad_name, good_name in _PLURAL_TO_SINGULAR.items():
		if frappe.db.table_exists("Workspace Link"):
			frappe.db.sql(
				"""
				UPDATE `tabWorkspace Link`
				SET link_to = %s
				WHERE link_to = %s AND link_type = 'DocType'
				""",
				(good_name, bad_name),
			)
		if frappe.db.table_exists("Workspace Shortcut"):
			frappe.db.sql(
				"""
				UPDATE `tabWorkspace Shortcut`
				SET link_to = %s
				WHERE link_to = %s AND type = 'DocType'
				""",
				(good_name, bad_name),
			)

	try:
		frappe.reload_doc("primer_mobile_app", "doctype", "mobile_log", force=True)
		frappe.reload_doc("primer_mobile_app", "workspace", "primers_mobile", force=True)
	except Exception:
		pass


def execute() -> None:
	sync_workspace_and_routes()
	frappe.db.commit()
