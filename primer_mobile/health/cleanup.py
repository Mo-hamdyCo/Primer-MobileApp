"""Explicit, count-checked database cleanup tool for unused legacy Primer Mobile artifacts.

Usage:
  bench --site <site> execute primer_mobile.health.cleanup.run
  bench --site <site> execute primer_mobile.health.cleanup.run --args '[0]'
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe.utils import cint

APP_MODULE = "Primer Mobile App"
STALE_WORKSPACES = ("Mobile Primers", "mobile_primers", "mobile-primers")
LEGACY_ORPHAN_DOCTYPES = (
	"Mobile Profile Rule",
	"Mobile Checkin Policy",
	"Mobile Checkin Policy Location",
	"Mobile App Menu Item",
	"Mobile Session",
	"Mobile Notification Preference",
)
ACTIVE_CATEGORY_KEYS = frozenset(
	{
		"approvals",
		"requests",
		"leave_status",
		"payroll",
		"attendance",
		"attendance_reminder",
		"attendance_alert",
		"announcements",
		"tasks",
		"hr_alerts",
		"system",
		"security",
		"config",
		"missions",
	}
)


def run(dry_run: int = 1) -> dict[str, Any]:
	"""Audit and optionally remove confirmed unused/orphan Primer Mobile DB records."""
	is_dry = cint(dry_run) != 0
	plan: dict[str, Any] = {
		"dry_run": is_dry,
		"stale_workspaces": [],
		"broken_workspace_links": [],
		"legacy_orphan_doctypes": [],
		"orphan_custom_fields": [],
		"orphan_property_setters": [],
		"unused_categories": [],
		"deleted": [],
	}

	# 1. Stale Workspaces belonging strictly to APP_MODULE
	if frappe.db.table_exists("Workspace"):
		for ws in STALE_WORKSPACES:
			if frappe.db.exists("Workspace", {"name": ws, "module": APP_MODULE}):
				plan["stale_workspaces"].append(ws)
				if not is_dry:
					frappe.delete_doc("Workspace", ws, ignore_permissions=True, force=True)
					plan["deleted"].append(f"Workspace:{ws}")

	# 2. Broken / plural Workspace Links inside Primer Mobile workspaces
	if frappe.db.table_exists("Workspace") and frappe.db.table_exists("Workspace Link"):
		app_ws = frappe.get_all("Workspace", filters={"module": APP_MODULE}, pluck="name")
		if app_ws:
			broken = frappe.get_all(
				"Workspace Link",
				filters={
					"parent": ["in", app_ws],
					"type": "Link",
					"link_type": "DocType",
					"link_to": ["in", ["Mobile Logs", "mobile-logs", "mobile-log", "mobile_log"]],
				},
				fields=["name", "parent", "link_to"],
			)
			for b in broken:
				plan["broken_workspace_links"].append(f"{b.parent}:{b.link_to}")
				if not is_dry:
					frappe.db.set_value(
						"Workspace Link",
						b.name,
						"link_to",
						"Mobile Log",
						update_modified=False,
					)
					plan["deleted"].append(f"WorkspaceLinkRepaired:{b.name}")

	# 3. Legacy removed DocTypes no longer present in app JSONs (module must match APP_MODULE)
	for dt in LEGACY_ORPHAN_DOCTYPES:
		if frappe.db.exists("DocType", {"name": dt, "module": APP_MODULE}):
			row_count = cint(frappe.db.count(dt)) if frappe.db.table_exists(dt) else 0
			plan["legacy_orphan_doctypes"].append({"doctype": dt, "rows": row_count})
			if not is_dry:
				frappe.delete_doc("DocType", dt, ignore_permissions=True, force=True)
				plan["deleted"].append(f"DocType:{dt}(rows={row_count})")

	# 4. Orphan Custom Fields / Property Setters created by Primer Mobile targeting missing DocTypes
	if frappe.db.table_exists("Custom Field"):
		cfs = frappe.get_all(
			"Custom Field",
			filters={"module": APP_MODULE},
			fields=["name", "dt", "fieldname"],
			limit_page_length=500,
		)
		for cf in cfs:
			if cf.dt and not frappe.db.exists("DocType", cf.dt):
				plan["orphan_custom_fields"].append(f"{cf.dt}.{cf.fieldname}")
				if not is_dry:
					frappe.delete_doc("Custom Field", cf.name, ignore_permissions=True, force=True)
					plan["deleted"].append(f"CustomField:{cf.name}")

	if frappe.db.table_exists("Property Setter"):
		pss = frappe.get_all(
			"Property Setter",
			filters={"module": APP_MODULE},
			fields=["name", "doc_type", "field_name"],
			limit_page_length=500,
		)
		for ps in pss:
			if ps.doc_type and not frappe.db.exists("DocType", ps.doc_type):
				plan["orphan_property_setters"].append(ps.name)
				if not is_dry:
					frappe.delete_doc("Property Setter", ps.name, ignore_permissions=True, force=True)
					plan["deleted"].append(f"PropertySetter:{ps.name}")

	# 5. Unused notification categories not in active catalog AND zero references
	if frappe.db.table_exists("Mobile Notification Category"):
		cats = frappe.get_all(
			"Mobile Notification Category",
			fields=["name", "category_key"],
			limit_page_length=200,
		)
		for cat in cats:
			key = cat.get("category_key") or cat.get("name")
			if key in ACTIVE_CATEGORY_KEYS:
				continue
			notif_refs = (
				cint(frappe.db.count("Mobile Notification", {"category": key}))
				if frappe.db.table_exists("Mobile Notification")
				else 0
			)
			if notif_refs == 0:
				plan["unused_categories"].append(key)
				if not is_dry:
					frappe.delete_doc(
						"Mobile Notification Category", cat.name, ignore_permissions=True, force=True
					)
					plan["deleted"].append(f"Category:{key}")

	print(
		f"Primers Mobile Cleanup (dry_run={int(is_dry)}): "
		f"stale_ws={len(plan['stale_workspaces'])}, "
		f"broken_links={len(plan['broken_workspace_links'])}, "
		f"legacy_dts={len(plan['legacy_orphan_doctypes'])}, "
		f"orphan_cf={len(plan['orphan_custom_fields'])}, "
		f"orphan_ps={len(plan['orphan_property_setters'])}, "
		f"unused_cats={len(plan['unused_categories'])}, "
		f"applied={len(plan['deleted'])}"
	)
	return plan
