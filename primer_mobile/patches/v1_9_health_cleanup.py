"""Idempotent health cleanup: remove stale duplicate workspaces & repair dead mobile-log routes."""

from __future__ import annotations

import frappe

_STALE_WORKSPACES = ("Mobile Primers", "mobile_primers", "mobile-primers")

_PLURAL_TARGET_MAP = {
	"Mobile Logs": "Mobile Log",
	"mobile-logs": "Mobile Log",
	"mobile-log": "Mobile Log",
	"mobile_log": "Mobile Log",
	"Mobile Missions": "Mobile Mission",
	"Mobile Locations": "Mobile Location",
	"Mobile Devices": "Mobile Device",
	"Mobile Notifications": "Mobile Notification",
	"Mobile Features": "Mobile Feature",
	"Mobile Doc Configs": "Mobile Doc Config",
	"Mobile Access Profiles": "Mobile Access Profile",
}


def execute() -> None:
	"""Clean stale app-module workspaces/shortcuts/links and reload fixed DocTypes."""
	# 1. Remove stale duplicate workspaces belonging ONLY to Primer Mobile App
	if frappe.db.table_exists("Workspace"):
		for ws_name in _STALE_WORKSPACES:
			if frappe.db.exists("Workspace", {"name": ws_name, "module": "Primer Mobile App"}):
				frappe.delete_doc("Workspace", ws_name, ignore_permissions=True, force=True)

	# 2. Repair Workspace Link & Shortcut rows scoped to our workspaces / module
	app_workspaces = []
	if frappe.db.table_exists("Workspace"):
		app_workspaces = frappe.get_all(
			"Workspace",
			filters={"module": "Primer Mobile App"},
			pluck="name",
		)

	if app_workspaces:
		if frappe.db.table_exists("Workspace Link"):
			for bad, good in _PLURAL_TARGET_MAP.items():
				frappe.db.sql(
					"""
					UPDATE `tabWorkspace Link`
					SET link_to = %s, link_type = 'DocType'
					WHERE parent IN %s AND link_to = %s
					""",
					(good, tuple(app_workspaces), bad),
				)
		if frappe.db.table_exists("Workspace Shortcut"):
			for bad, good in _PLURAL_TARGET_MAP.items():
				frappe.db.sql(
					"""
					UPDATE `tabWorkspace Shortcut`
					SET link_to = %s, type = 'DocType'
					WHERE parent IN %s AND link_to = %s
					""",
					(good, tuple(app_workspaces), bad),
				)

	# 3. Repair Desktop Icon rows scoped strictly to Primer Mobile App
	if frappe.db.table_exists("Desktop Icon"):
		for bad, good in _PLURAL_TARGET_MAP.items():
			frappe.db.sql(
				"""
				UPDATE `tabDesktop Icon`
				SET doctype_name = %s, link = %s
				WHERE module_name = 'Primer Mobile App'
				  AND (doctype_name = %s OR link LIKE %s)
				""",
				(good, f"List/{good}/List", bad, f"%{bad}%"),
			)

	# 4. Reload core app DocTypes and canonical Workspace
	for dt_folder in (
		"mobile_log",
		"primers_mobile_settings",
		"attendance_deduction_settings",
		"mobile_access_profile",
		"mobile_location",
		"mobile_feature",
		"mobile_approval_source",
		"mobile_notification_category",
		"mobile_announcement",
		"mobile_mission",
		"mobile_mission_type",
		"mobile_doc_config",
		"mobile_user_settings",
		"mobile_device",
		"mobile_checkin_attempt",
		"mobile_push_log",
		"mobile_notification",
		"mobile_temporary_upload",
		"mobile_idempotency_record",
		"mobile_kpi",
	):
		try:
			frappe.reload_doc("primer_mobile_app", "doctype", dt_folder, force=True)
		except Exception:
			pass

	try:
		frappe.reload_doc("primer_mobile_app", "workspace", "primers_mobile", force=True)
	except Exception:
		pass

	frappe.db.commit()
