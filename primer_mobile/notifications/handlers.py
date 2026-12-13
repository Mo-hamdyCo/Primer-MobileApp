"""Document event hooks and generic bridges routed through emitter.emit().

CRITICAL RULE: Every handler MUST be wrapped in try/except + frappe.log_error
and enqueue heavy work after commit. A notification failure must NEVER break
saving or submitting any ERPNext / HRMS / custom document.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint, strip_html


def _should_skip_hook() -> bool:
	"""Return True during install/migrate/import/patch/test or when mobile app is disabled."""
	flags = getattr(frappe, "flags", None)
	if flags and (
		getattr(flags, "in_install", False)
		or getattr(flags, "in_migrate", False)
		or getattr(flags, "in_import", False)
		or getattr(flags, "in_patch", False)
		or (getattr(flags, "in_test", False) and not getattr(flags, "pm_force_handlers", False))
	):
		return True
	try:
		if frappe.db.table_exists("Primers Mobile Settings"):
			s = frappe.get_cached_doc("Primers Mobile Settings")
			if s and ("enabled" in s if isinstance(s, dict) else hasattr(s, "enabled")) and s.get("enabled") is not None:
				if not cint(s.get("enabled")):
					return True
	except Exception:
		pass
	return False


def _employee_user(employee_id: str | None) -> str | None:
	if not employee_id:
		return None
	return frappe.db.get_value("Employee", employee_id, "user_id")


def _safe_emit(event_key: str, recipients, doc=None, context=None, **kwargs) -> None:
	from primer_mobile.notifications.emitter import emit

	emit(event_key, recipients, doc=doc, context=context, enqueue=True, **kwargs)


def _status_changed_to(doc, allowed: set[str]) -> str | None:
	status = getattr(doc, "status", None)
	if not status or status not in allowed:
		return None
	try:
		if hasattr(doc, "has_value_changed") and not doc.has_value_changed("status"):
			before = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
			if before and getattr(before, "status", None) == status:
				return None
	except Exception:
		pass
	return status


def on_leave_application_event(doc, method: str | None = None) -> None:
	try:
		if _should_skip_hook():
			return
		status = getattr(doc, "status", None)
		if method == "after_insert" and status == "Open" and getattr(doc, "leave_approver", None):
			_safe_emit("leave.requested", doc.leave_approver, doc=doc, state="Open")
			return

		if method == "on_update":
			if status == "Open" and getattr(doc, "leave_approver", None):
				if hasattr(doc, "has_value_changed") and doc.has_value_changed("leave_approver"):
					_safe_emit("leave.requested", doc.leave_approver, doc=doc, state="Open")
					return

		decided = _status_changed_to(doc, {"Approved", "Rejected", "Cancelled"})
		if method == "on_cancel":
			decided = "Cancelled"
		if decided and getattr(doc, "employee", None):
			emp_user = _employee_user(doc.employee)
			if emp_user:
				_safe_emit("leave.decided", emp_user, doc=doc, context={"state": decided}, state=decided)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_leave_application_event failed")


def on_salary_slip_submitted(doc, method: str | None = None) -> None:
	"""CRITICAL SECURITY: Never include salary amounts in notification text/payload."""
	try:
		if _should_skip_hook():
			return
		emp_user = _employee_user(getattr(doc, "employee", None))
		if not emp_user:
			return
		period = doc.get("month_name") or str(doc.get("start_date") or "")
		_safe_emit("payslip.ready", emp_user, doc=doc, context={"period": period}, state="Submitted")
	except Exception:
		frappe.log_error(title="Primers Mobile: on_salary_slip_submitted failed")


def on_attendance_request_event(doc, method: str | None = None) -> None:
	try:
		if _should_skip_hook():
			return
		emp = getattr(doc, "employee", None)
		if method == "after_insert":
			approver = frappe.db.get_value("Employee", emp, "leave_approver") if emp else None
			if not approver and emp:
				reports_to = frappe.db.get_value("Employee", emp, "reports_to")
				approver = _employee_user(reports_to)
			if approver:
				_safe_emit("attendance_request.requested", approver, doc=doc, state="Requested")
			return

		if method in ("on_submit", "on_cancel", "on_update"):
			state = "Cancelled" if method == "on_cancel" else ("Approved" if getattr(doc, "docstatus", 0) == 1 else getattr(doc, "workflow_state", None) or getattr(doc, "status", None))
			if method == "on_update" and not (hasattr(doc, "has_value_changed") and doc.has_value_changed("workflow_state")):
				return
			emp_user = _employee_user(emp)
			if emp_user and state:
				_safe_emit("attendance_request.decided", emp_user, doc=doc, context={"state": state}, state=state)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_attendance_request_event failed")


def on_expense_claim_event(doc, method: str | None = None) -> None:
	try:
		if _should_skip_hook():
			return
		if method in ("after_insert", "on_update"):
			approval_status = getattr(doc, "approval_status", None)
			approver = getattr(doc, "expense_approver", None)
			if method == "after_insert" and approver and approval_status in (None, "", "Draft"):
				_safe_emit("expense_claim.requested", approver, doc=doc, state="Draft")
				return
			if approval_status in ("Approved", "Rejected"):
				if hasattr(doc, "has_value_changed") and not doc.has_value_changed("approval_status"):
					return
				emp_user = _employee_user(getattr(doc, "employee", None))
				if emp_user:
					_safe_emit("expense_claim.decided", emp_user, doc=doc, context={"state": approval_status}, state=approval_status)
		elif method in ("on_submit", "on_cancel"):
			state = "Cancelled" if method == "on_cancel" else (getattr(doc, "approval_status", None) or "Submitted")
			emp_user = _employee_user(getattr(doc, "employee", None))
			if emp_user:
				_safe_emit("expense_claim.decided", emp_user, doc=doc, context={"state": state}, state=state)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_expense_claim_event failed")


def on_shift_assignment_event(doc, method: str | None = None) -> None:
	try:
		if _should_skip_hook():
			return
		if method == "on_update":
			changed = hasattr(doc, "has_value_changed") and (
				doc.has_value_changed("shift_type") or doc.has_value_changed("start_date")
			)
			if not changed:
				return
		emp_user = _employee_user(getattr(doc, "employee", None))
		if emp_user:
			_safe_emit("shift.assigned", emp_user, doc=doc, context={"shift_type": getattr(doc, "shift_type", "")}, state=str(getattr(doc, "start_date", "")))
	except Exception:
		frappe.log_error(title="Primers Mobile: on_shift_assignment_event failed")


def on_leave_allocation_submitted(doc, method: str | None = None) -> None:
	try:
		if _should_skip_hook():
			return
		emp_user = _employee_user(getattr(doc, "employee", None))
		if emp_user:
			_safe_emit("leave.balance_allocated", emp_user, doc=doc, state="Submitted")
	except Exception:
		frappe.log_error(title="Primers Mobile: on_leave_allocation_submitted failed")


def on_mobile_mission_event(doc, method: str | None = None) -> None:
	try:
		if _should_skip_hook():
			return
		emp_user = _employee_user(getattr(doc, "employee", None))
		if method == "after_insert" and getattr(doc, "request_source", "Admin Assigned") == "Admin Assigned":
			if emp_user:
				_safe_emit("mission.assigned", emp_user, doc=doc, state="Assigned")
			return
		if method == "on_update" and emp_user:
			if hasattr(doc, "has_value_changed") and doc.has_value_changed("approval_status"):
				if doc.approval_status == "Approved":
					_safe_emit("mission.approved", emp_user, doc=doc, state="Approved")
				elif doc.approval_status == "Rejected":
					_safe_emit("mission.rejected", emp_user, doc=doc, state="Rejected")
	except Exception:
		frappe.log_error(title="Primers Mobile: on_mobile_mission_event failed")


def on_workflow_action_created(doc, method: str | None = None) -> None:
	"""Bridge 1a: Workflow Action after_insert (status Open) -> workflow.action_required."""
	try:
		if _should_skip_hook():
			return
		if getattr(doc, "status", None) != "Open" or not getattr(doc, "user", None):
			return
		ref_dt = getattr(doc, "reference_doctype", None) or ""
		ref_dn = getattr(doc, "reference_name", None) or ""
		_safe_emit(
			"workflow.action_required",
			doc.user,
			doc=doc,
			context={"ref_doctype": ref_dt, "doc_name": ref_dn, "_is_bridge": True},
			state="Open",
		)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_workflow_action_created failed")


def on_any_doc_workflow_change(doc, method: str | None = None) -> None:
	"""Bridge 1b: Generic workflow_state change on any DocType -> workflow.decided."""
	try:
		if _should_skip_hook():
			return
		meta = getattr(doc, "meta", None)
		if not meta or not meta.has_field("workflow_state"):
			return
		if not (hasattr(doc, "has_value_changed") and doc.has_value_changed("workflow_state")):
			return
		new_state = getattr(doc, "workflow_state", None)
		if not new_state:
			return
		# Skip internal app doctypes to avoid loops
		if doc.doctype in ("Mobile Notification", "Mobile Push Log", "Mobile Log", "Mobile Device", "Primers Mobile Settings", "Notification Log", "PWA Notification", "Workflow Action"):
			return
		recipient = None
		if getattr(doc, "employee", None):
			recipient = _employee_user(doc.employee)
		if not recipient:
			recipient = getattr(doc, "owner", None)
		if recipient:
			_safe_emit(
				"workflow.decided",
				recipient,
				doc=doc,
				context={"state": new_state, "doc_name": doc.name, "_is_bridge": True},
				state=new_state,
			)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_any_doc_workflow_change failed")


def on_notification_log_created(doc, method: str | None = None) -> None:
	"""Bridge 2: Frappe Notification Log after_insert -> frappe.<type>."""
	try:
		if _should_skip_hook():
			return
		for_user = getattr(doc, "for_user", None)
		if not for_user:
			return
		raw_type = (getattr(doc, "type", None) or "alert").strip().lower()
		type_map = {
			"assignment": "frappe.assignment",
			"mention": "frappe.mention",
			"share": "frappe.share",
			"energy point": "frappe.alert",
			"alert": "frappe.alert",
		}
		event_key = type_map.get(raw_type, "frappe.alert")
		subject = " ".join(strip_html(getattr(doc, "subject", None) or "").split()).strip()
		ref_dt = getattr(doc, "document_type", None) or ""
		ref_dn = getattr(doc, "document_name", None) or ""
		_safe_emit(
			event_key,
			for_user,
			doc=doc,
			context={
				"subject": subject,
				"ref_doctype": ref_dt,
				"ref_name": ref_dn,
				"_is_bridge": True,
			},
			actor=getattr(doc, "from_user", None) or frappe.session.user,
			state=getattr(doc, "name", ""),
		)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_notification_log_created failed")


def on_pwa_notification_created(doc, method: str | None = None) -> None:
	"""Existing HRMS PWA Notification handler — routed through emit() for dedup & bridge suppression."""
	try:
		if _should_skip_hook():
			return
		to_user = getattr(doc, "to_user", None)
		if not to_user:
			return

		clean_message = " ".join(strip_html(getattr(doc, "message", None) or "").split()).strip()
		ref_type = getattr(doc, "reference_document_type", None) or ""
		ref_name = getattr(doc, "reference_document_name", None) or ""

		if ref_type == "Leave Application":
			if "raised a new" in clean_message or "for approval" in clean_message:
				event_key = "leave.requested"
			else:
				event_key = "leave.decided"
		elif "raised a new" in clean_message or "for approval" in clean_message:
			event_key = "workflow.action_required"
		elif "Approved" in clean_message or "Rejected" in clean_message or "cancelled" in clean_message.lower():
			event_key = "workflow.decided"
		else:
			event_key = "frappe.alert"

		_safe_emit(
			event_key,
			to_user,
			doc={"doctype": ref_type, "name": ref_name} if ref_type and ref_name else None,
			context={
				"subject": clean_message,
				"ref_doctype": ref_type,
				"ref_name": ref_name,
				"doc_name": ref_name,
				"_is_bridge": True,
			},
			actor=getattr(doc, "from_user", None),
			state=getattr(doc, "name", "") or "pwa",
		)
	except Exception:
		frappe.log_error(title="Primers Mobile: on_pwa_notification_created failed")
