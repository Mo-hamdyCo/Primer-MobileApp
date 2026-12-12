from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, now_datetime

_PRIVILEGED_ROLES = {"Administrator", "System Manager", "HR Manager", "Mobile Admin"}


def is_mission_effective(doc) -> bool:
	"""A mission is effective only when approved and not cancelled."""
	approval_status = getattr(doc, "approval_status", None) or "Approved"
	status = getattr(doc, "status", None) or "Planned"
	return approval_status == "Approved" and status != "Cancelled"


def _parse_time_seconds(val) -> int | None:
	if val in (None, ""):
		return None
	if hasattr(val, "total_seconds"):
		return int(val.total_seconds())
	if hasattr(val, "hour") and hasattr(val, "minute"):
		return val.hour * 3600 + val.minute * 60 + getattr(val, "second", 0)
	try:
		parts = [int(p) for p in str(val).strip().split(":")]
		h = parts[0]
		m = parts[1] if len(parts) > 1 else 0
		s = parts[2] if len(parts) > 2 else 0
		return h * 3600 + m * 60 + s
	except Exception:
		return None


class MobileMission(Document):
	def before_insert(self) -> None:
		# Normalize shorthand "Pending" if passed externally
		if getattr(self, "approval_status", None) == "Pending":
			self.approval_status = "Pending Approval"

		user = getattr(frappe.session, "user", "Administrator") or "Administrator"
		roles = set(frappe.get_roles(user))
		is_privileged = user == "Administrator" or bool(roles & _PRIVILEGED_ROLES)

		if getattr(self, "request_source", None) == "Employee Request" and not is_privileged:
			self.approval_status = "Pending Approval"
			self.approved_by = None
			self.approved_at = None
			self.is_locked_for_employee = 0

	def validate(self) -> None:
		self._enforce_lock_after_approval()

		from_t = getattr(self, "from_time", None)
		to_t = getattr(self, "to_time", None)
		if from_t in (None, "") or to_t in (None, ""):
			frappe.throw(
				_("From Time and To Time are required for a mission. / وقت البداية والنهاية مطلوبان للمأمورية."),
				frappe.ValidationError,
			)

		from_sec = _parse_time_seconds(from_t)
		to_sec = _parse_time_seconds(to_t)
		if from_sec is None or to_sec is None or to_sec <= from_sec:
			frappe.throw(
				_("To Time must be strictly later than From Time (same day). / وقت النهاية يجب أن يكون بعد وقت البداية."),
				frappe.ValidationError,
			)

		approval_status = getattr(self, "approval_status", None) or "Approved"
		user = getattr(frappe.session, "user", "Administrator") or "Administrator"

		# Prevent employee self-approval under any circumstances
		if approval_status == "Approved":
			before = self.get_doc_before_save() if hasattr(self, "get_doc_before_save") else None
			was_approved = before and getattr(before, "approval_status", None) == "Approved"
			emp_user = frappe.db.get_value("Employee", self.employee, "user_id") if getattr(self, "employee", None) else None
			if emp_user and emp_user == user and not was_approved:
				# Block if employee created an Employee Request or is approving their own mission
				if getattr(self, "request_source", None) == "Employee Request" or user != "Administrator":
					frappe.local.response.http_status_code = 403
					frappe.throw(
						_("You cannot approve your own mission. / لا يمكنك اعتماد مأموريتك بنفسك."),
						frappe.PermissionError,
						title="SELF_APPROVAL_BLOCKED",
					)

			if not getattr(self, "approved_by", None):
				self.approved_by = user
			if not getattr(self, "approved_at", None):
				self.approved_at = now_datetime()
			self.is_locked_for_employee = 1

		total = 0.0
		for row in getattr(self, "expenses", None) or []:
			amt = row.get("amount") if isinstance(row, dict) else getattr(row, "amount", 0)
			total += flt(amt)
		self.total_expenses = total

	def on_update(self) -> None:
		try:
			from primer_mobile.hr.mission_sync import sync_mission_checkins

			sync_mission_checkins(self)
		except frappe.ValidationError:
			raise
		except Exception:
			frappe.log_error(title=f"Mission checkin sync failed: {self.name}")

	def on_trash(self) -> None:
		try:
			from primer_mobile.hr.mission_sync import sync_mission_checkins

			sync_mission_checkins(self, is_trash=True)
		except frappe.ValidationError:
			raise
		except Exception:
			frappe.log_error(title=f"Mission checkin cleanup failed on trash: {self.name}")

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
