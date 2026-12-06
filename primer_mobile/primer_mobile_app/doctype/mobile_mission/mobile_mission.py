from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

_PRIVILEGED_ROLES = {"Administrator", "System Manager", "HR Manager", "Mobile Admin"}


class MobileMission(Document):
	def validate(self) -> None:
		self._enforce_lock_after_approval()

		from_t = getattr(self, "from_time", None)
		to_t = getattr(self, "to_time", None)
		if from_t and to_t and str(from_t) > str(to_t):
			frappe.throw(_("وقت البداية يجب أن يكون قبل وقت النهاية."), frappe.ValidationError)

		if (getattr(self, "approval_status", None) or "Approved") == "Approved":
			self.is_locked_for_employee = 1

		total = 0.0
		for row in getattr(self, "expenses", None) or []:
			amt = row.get("amount") if isinstance(row, dict) else getattr(row, "amount", 0)
			total += flt(amt)
		self.total_expenses = total

	def _enforce_lock_after_approval(self) -> None:
		is_new_fn = getattr(self, "is_new", None)
		if is_new_fn and is_new_fn():
			return
		flags = getattr(self, "flags", None)
		if flags and getattr(flags, "mission_execution_update", False):
			return
		user = getattr(frappe.session, "user", "Administrator")
		if user == "Administrator" or (set(frappe.get_roles(user)) & _PRIVILEGED_ROLES):
			return

		before = self.get_doc_before_save() if hasattr(self, "get_doc_before_save") else None
		prev_status = getattr(before, "approval_status", None) if before else None
		prev_locked = cint(getattr(before, "is_locked_for_employee", 0)) if before else 0
		if not before and getattr(self, "name", None):
			prev = frappe.db.get_value(
				"Mobile Mission",
				self.name,
				["approval_status", "is_locked_for_employee"],
				as_dict=True,
			)
			if prev:
				prev_status = prev.get("approval_status")
				prev_locked = cint(prev.get("is_locked_for_employee"))

		if prev_status == "Approved" or prev_locked == 1:
			frappe.local.response.http_status_code = 403
			frappe.throw(
				_("لا يمكن تعديل المأمورية بعد اعتمادها."),
				frappe.PermissionError,
				title="MISSION_LOCKED",
			)


def get_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if user == "Administrator" or (set(frappe.get_roles(user)) & _PRIVILEGED_ROLES):
		return ""
	emp = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
	escaped_user = frappe.db.escape(user)
	if not emp:
		return f"`tabMobile Mission`.approver = {escaped_user}"
	escaped_emp = frappe.db.escape(emp)
	return f"(`tabMobile Mission`.employee = {escaped_emp} OR `tabMobile Mission`.approver = {escaped_user})"


def has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator" or (set(frappe.get_roles(user)) & _PRIVILEGED_ROLES):
		return True
	doc_approver = doc.get("approver") if isinstance(doc, dict) else getattr(doc, "approver", None)
	if doc_approver and doc_approver == user:
		return True
	emp = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
	if not emp:
		return False
	doc_emp = doc.get("employee") if isinstance(doc, dict) else getattr(doc, "employee", None)
	if doc_emp != emp:
		return False
	if ptype == "write":
		approval_status = doc.get("approval_status") if isinstance(doc, dict) else getattr(doc, "approval_status", "Approved")
		locked = cint(doc.get("is_locked_for_employee") if isinstance(doc, dict) else getattr(doc, "is_locked_for_employee", 0))
		if approval_status == "Approved" or locked:
			return False
	return True
