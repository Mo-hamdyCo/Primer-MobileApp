from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import flt

_PRIVILEGED_ROLES = {"Administrator", "System Manager", "HR Manager", "Mobile Admin"}


class MobileMission(Document):
	def validate(self) -> None:
		total = 0.0
		for row in getattr(self, "expenses", None) or []:
			amt = row.get("amount") if isinstance(row, dict) else getattr(row, "amount", 0)
			total += flt(amt)
		self.total_expenses = total


def get_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if user == "Administrator" or (set(frappe.get_roles(user)) & _PRIVILEGED_ROLES):
		return ""
	emp = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
	if not emp:
		return "1=0"
	escaped = frappe.db.escape(emp)
	return f"`tabMobile Mission`.employee = {escaped}"


def has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator" or (set(frappe.get_roles(user)) & _PRIVILEGED_ROLES):
		return True
	emp = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
	if not emp:
		return False
	doc_emp = doc.get("employee") if isinstance(doc, dict) else getattr(doc, "employee", None)
	return doc_emp == emp
