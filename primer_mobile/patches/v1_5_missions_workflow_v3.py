"""Idempotent v3 mission request/approval workflow & workspace migration patch."""

from __future__ import annotations

import frappe


def execute() -> None:
	# 1. Ensure missions_enabled defaults to 1 in Singles
	try:
		settings = frappe.get_single("Primers Mobile Settings")
		if getattr(settings, "missions_enabled", None) is None:
			frappe.db.set_single_value("Primers Mobile Settings", "missions_enabled", 1)
	except Exception:
		pass

	# 2. Backfill existing Mobile Mission rows with Admin Assigned + Approved + Locked
	if frappe.db.table_exists("Mobile Mission"):
		meta = frappe.get_meta("Mobile Mission")
		if meta.has_field("approval_status") and meta.has_field("request_source"):
			existing = frappe.get_all(
				"Mobile Mission",
				filters={"approval_status": ["in", ["", None]]},
				pluck="name",
			)
			for name in existing:
				frappe.db.set_value(
					"Mobile Mission",
					name,
					{
						"request_source": "Admin Assigned",
						"approval_status": "Approved",
						"is_locked_for_employee": 1,
					},
					update_modified=False,
				)

	# 3. Seed Mobile Approval Source for Mobile Mission
	if frappe.db.table_exists("Mobile Approval Source") and not frappe.db.exists("Mobile Approval Source", "Mobile Mission"):
		try:
			frappe.get_doc(
				{
					"doctype": "Mobile Approval Source",
					"doctype_target": "Mobile Mission",
					"enabled": 1,
					"release_state": "AVAILABLE",
					"label_en": "Mission Request",
					"label_ar": "طلب مأمورية",
					"mode": "AUTO",
					"pending_status_field": "approval_status",
					"pending_status_value": "Pending Approval",
					"approver_field": "approver",
					"requires_comment_on_reject": 1,
					"allow_self_approval": 0,
				}
			).insert(ignore_permissions=True)
		except Exception:
			pass

	frappe.db.commit()
