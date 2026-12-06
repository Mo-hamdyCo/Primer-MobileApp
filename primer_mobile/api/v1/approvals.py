"""Manager approvals API endpoints — Workflow and Standard modes (Leave Application & Mobile Mission)."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.workflow import apply_workflow, get_transitions, get_workflow_name
from frappe.utils import cint, flt, get_datetime

from primer_mobile.core.access import resolve_profile
from primer_mobile.core.mobile_api import require_mobile_session


def _require_approvals_feature() -> dict:
	require_mobile_session()
	profile = resolve_profile(frappe.session.user)
	if not profile:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("No active mobile access profile."), title="NO_ACCESS_PROFILE")

	from primer_mobile.core.access import profile_features

	features = {f.feature_key for f in profile_features(profile) if f.release_state == "AVAILABLE"}
	if "approvals" not in features:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Approvals feature is not enabled for your profile."), title="FEATURE_DISABLED")

	return profile


def _is_admin_or_hr(user: str) -> bool:
	return user == "Administrator" or bool(set(frappe.get_roles(user)) & {"System Manager", "HR Manager", "Mobile Admin"})


@frappe.whitelist(methods=["GET", "POST"])
def list(doctype: str | None = None, page: int = 1, page_size: int = 20) -> dict:
	"""Fetch pending approval items across all enabled sources (Leave Application & Mobile Mission)."""
	_require_approvals_feature()
	user = frappe.session.user
	page = max(cint(page), 1)
	page_size = min(max(cint(page_size), 1), 50)

	sources = frappe.get_all(
		"Mobile Approval Source",
		filters={"enabled": 1, "release_state": "AVAILABLE"},
		fields=["doctype_target", "label_en", "label_ar", "mode", "approver_field"],
	)

	# Ensure Mobile Mission appears seamlessly for approvers even if Approval Source wasn't seeded yet
	source_doctypes = {s.doctype_target for s in sources}
	if "Mobile Mission" not in source_doctypes:
		sources.append(
			frappe._dict(
				doctype_target="Mobile Mission",
				label_en="Mission Request",
				label_ar="طلب مأمورية",
				mode="AUTO",
				approver_field="approver",
			)
		)

	items = []
	counts = []

	for src in sources:
		dt = src.doctype_target
		if doctype and dt != doctype:
			continue

		if dt == "Leave Application":
			leave_records = frappe.get_all(
				"Leave Application",
				filters={"leave_approver": user, "docstatus": 0, "status": "Open"},
				fields=[
					"name",
					"employee",
					"employee_name",
					"leave_type",
					"from_date",
					"to_date",
					"total_leave_days",
					"description",
					"status",
					"creation",
				],
				order_by="creation desc",
			)
			counts.append({"doctype": dt, "label_en": src.label_en, "label_ar": src.label_ar, "count": len(leave_records)})
			for r in leave_records:
				items.append(
					{
						"doctype": dt,
						"name": r.name,
						"title": f"{r.employee_name or r.employee} - {r.leave_type}",
						"subtitle": f"{r.from_date} -> {r.to_date} ({flt(r.total_leave_days)} يوم)",
						"requester_name": r.employee_name,
						"requester_image": None,
						"summary_line": r.description or "",
						"status_label": r.status,
						"creation_utc": get_datetime(r.creation).isoformat() + "Z",
					}
				)

		elif dt == "Mobile Mission" and frappe.db.table_exists("Mobile Mission"):
			mission_filters: dict = {"approval_status": "Pending Approval"}
			if not _is_admin_or_hr(user):
				mission_filters["approver"] = user
			mission_records = frappe.get_all(
				"Mobile Mission",
				filters=mission_filters,
				fields=[
					"name",
					"title",
					"employee",
					"employee_name",
					"mission_date",
					"from_time",
					"to_time",
					"total_expenses",
					"notes",
					"approval_status",
					"creation",
				],
				order_by="creation desc",
			)
			counts.append({"doctype": dt, "label_en": src.label_en, "label_ar": src.label_ar, "count": len(mission_records)})
			for r in mission_records:
				time_str = f" ({str(r.from_time)[:5]} - {str(r.to_time)[:5]})" if r.get("from_time") and r.get("to_time") else ""
				items.append(
					{
						"doctype": dt,
						"name": r.name,
						"title": f"{r.employee_name or r.employee} — {r.title}",
						"subtitle": f"{r.mission_date}{time_str}",
						"requester_name": r.employee_name,
						"requester_image": None,
						"summary_line": r.notes or "",
						"status_label": "بانتظار الموافقة" if frappe.local.lang == "ar" else r.approval_status,
						"creation_utc": get_datetime(r.creation).isoformat() + "Z",
					}
				)

	start = (page - 1) * page_size
	paginated_items = items[start : start + page_size]

	return {
		"items": paginated_items,
		"page": page,
		"page_size": page_size,
		"has_more": len(items) > (start + page_size),
		"counts": counts,
	}


@frappe.whitelist(methods=["GET", "POST"])
def get(doctype: str, name: str) -> dict:
	"""Fetch single approval item with fields, available actions, and history."""
	_require_approvals_feature()
	user = frappe.session.user

	src = frappe.db.get_value(
		"Mobile Approval Source",
		{"doctype_target": doctype, "enabled": 1, "release_state": "AVAILABLE"},
		["doctype_target", "mode", "approver_field", "requires_comment_on_reject", "allow_self_approval"],
		as_dict=True,
	)
	if not src and doctype != "Mobile Mission":
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Approval source is not available: {0}").format(doctype), title="NOT_FOUND")

	doc = frappe.get_doc(doctype, name)
	default_approver_field = "approver" if doctype == "Mobile Mission" else "leave_approver"
	approver_val = getattr(doc, (src.approver_field if src else None) or default_approver_field, None)
	workflow_name = get_workflow_name(doctype)

	available_actions = []
	mode = "standard"

	if workflow_name:
		mode = "workflow"
		transitions = get_transitions(doc)
		for t in transitions:
			action_type = "approve" if "approve" in t.action.lower() else ("reject" if "reject" in t.action.lower() else "other")
			available_actions.append(
				{
					"key": t.action,
					"label_en": t.action,
					"label_ar": t.action,
					"type": action_type,
					"requires_comment": action_type == "reject" and bool(src.requires_comment_on_reject if src else True),
				}
			)
	else:
		if approver_val != user and not _is_admin_or_hr(user):
			frappe.local.response.http_status_code = 403
			frappe.throw(_("You are not the designated approver for this document."), title="PERMISSION_DENIED")

		available_actions = [
			{"key": "approve", "label_en": "Approve", "label_ar": "اعتماد", "type": "approve", "requires_comment": False},
			{
				"key": "reject",
				"label_en": "Reject",
				"label_ar": "رفض",
				"type": "reject",
				"requires_comment": bool(src.requires_comment_on_reject if src else True),
			},
		]

	fields = []
	if doctype == "Leave Application":
		fields = [
			{"label_en": "Employee", "label_ar": "الموظف", "type": "text", "value": doc.employee_name or doc.employee},
			{"label_en": "Leave Type", "label_ar": "نوع الإجازة", "type": "text", "value": doc.leave_type},
			{"label_en": "From Date", "label_ar": "من تاريخ", "type": "date", "value": str(doc.from_date)},
			{"label_en": "To Date", "label_ar": "إلى تاريخ", "type": "date", "value": str(doc.to_date)},
			{"label_en": "Total Days", "label_ar": "إجمالي الأيام", "type": "number", "value": flt(doc.total_leave_days)},
			{"label_en": "Reason", "label_ar": "سبب الإجازة", "type": "text", "value": doc.description or "-"},
		]
	elif doctype == "Mobile Mission":
		fields = [
			{"label_en": "Employee", "label_ar": "الموظف", "type": "text", "value": getattr(doc, "employee_name", None) or doc.employee},
			{"label_en": "Mission Title", "label_ar": "عنوان المأمورية", "type": "text", "value": doc.title},
			{"label_en": "Date", "label_ar": "التاريخ", "type": "date", "value": str(doc.mission_date)},
			{"label_en": "From Time", "label_ar": "من الساعة", "type": "text", "value": str(getattr(doc, "from_time", None) or "-")},
			{"label_en": "To Time", "label_ar": "إلى الساعة", "type": "text", "value": str(getattr(doc, "to_time", None) or "-")},
			{"label_en": "Total Expenses", "label_ar": "إجمالي المصاريف", "type": "number", "value": flt(getattr(doc, "total_expenses", 0))},
			{"label_en": "Description", "label_ar": "الوصف", "type": "text", "value": getattr(doc, "notes", None) or "-"},
		]

	comments_raw = frappe.get_all(
		"Comment",
		filters={"reference_doctype": doctype, "reference_name": name},
		fields=["comment_by", "content", "creation"],
		order_by="creation asc",
	)
	comments = [
		{"by": c.comment_by, "at_utc": get_datetime(c.creation).isoformat() + "Z", "text": c.content}
		for c in comments_raw
	]

	return {
		"doctype": doctype,
		"name": name,
		"title": getattr(doc, "title", None) or f"{getattr(doc, 'employee_name', '')} - {getattr(doc, 'leave_type', '')}",
		"mode": mode,
		"status_label": getattr(doc, "approval_status", getattr(doc, "status", getattr(doc, "workflow_state", ""))),
		"fields": fields,
		"available_actions": available_actions,
		"comments": comments,
	}


@frappe.whitelist(methods=["POST"])
def action(
	doctype: str | None = None,
	name: str | None = None,
	action_key: str | None = None,
	comment: str | None = None,
	doctype_target: str | None = None,
	docname: str | None = None,
	action: str | None = None,
) -> dict:
	"""Apply approval action (Standard or Workflow mode) for Leave Application or Mobile Mission."""
	_require_approvals_feature()
	user = frappe.session.user

	target_dt = doctype or doctype_target
	target_name = name or docname
	effective_action = action_key or action

	if not target_dt or not target_name or not effective_action:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Missing approval parameters."), frappe.ValidationError, title="MISSING_PARAMS")

	if target_dt == "Mobile Mission":
		from primer_mobile.api.v1.missions import approve_mission, reject_mission

		if effective_action == "approve":
			res = approve_mission(target_name, comment=comment)
			return {
				"ok": True,
				"result": "done",
				"new_status_label": res["mission"]["approval_status"],
				"remaining_count": 0,
			}
		elif effective_action == "reject":
			res = reject_mission(target_name, reason=comment)
			return {
				"ok": True,
				"result": "done",
				"new_status_label": res["mission"]["approval_status"],
				"remaining_count": 0,
			}

	doc = frappe.get_doc(target_dt, target_name)

	if doc.docstatus != 0:
		frappe.local.response.http_status_code = 409
		frappe.throw(_("This document has already been processed."), title="ALREADY_PROCESSED")

	workflow_name = get_workflow_name(target_dt)

	if workflow_name:
		apply_workflow(doc, effective_action)
		if comment:
			doc.add_comment("Comment", text=f"Mobile approval action: {comment}")
	else:
		approver_field = "leave_approver" if target_dt == "Leave Application" else "approver"
		approver_val = getattr(doc, approver_field, None)

		if approver_val != user and not _is_admin_or_hr(user):
			frappe.local.response.http_status_code = 403
			frappe.throw(_("You are not the designated approver."), title="PERMISSION_DENIED")

		if effective_action == "approve":
			doc.status = "Approved"
			doc.submit()
		elif effective_action == "reject":
			if not comment or not comment.strip():
				frappe.local.response.http_status_code = 400
				frappe.throw(_("A comment is required when rejecting a request."), title="VALIDATION_ERROR")
			doc.status = "Rejected"
			doc.add_comment("Comment", text=f"Rejected via mobile: {comment.strip()}")
			doc.save(ignore_permissions=True)
		else:
			frappe.local.response.http_status_code = 400
			frappe.throw(_("Invalid action: {0}").format(effective_action), title="VALIDATION_ERROR")

	remaining = frappe.db.count(
		target_dt,
		filters={"leave_approver": user, "docstatus": 0, "status": "Open"},
	)

	return {
		"ok": True,
		"result": "done",
		"new_status_label": getattr(doc, "status", getattr(doc, "workflow_state", "")),
		"remaining_count": remaining,
	}
