from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

DEFAULT_STATUSES = ("Present", "Work From Home", "Half Day")


class AttendanceDeductionSettings(Document):
	def validate(self) -> None:
		if cint(self.days_divisor) <= 0:
			frappe.throw(
				_("Days Divisor must be greater than zero. / يجب أن يكون المقسوم عليه للأيام أكبر من صفر."),
				frappe.ValidationError,
			)
		max_pct = flt(self.max_deduction_per_day)
		if max_pct <= 0 or max_pct > 100:
			frappe.throw(
				_("Max Deduction Per Day must be between 0 and 100%. / أقصى نسبة خصم يومي يجب أن تكون بين 0 و 100%."),
				frappe.ValidationError,
			)
		if not (self.get("apply_on_status") or []):
			for st in DEFAULT_STATUSES:
				self.append("apply_on_status", {"status": st})
