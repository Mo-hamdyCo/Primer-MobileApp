from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import cint

FEATURE_CHECKBOX_MAP = {
	"feat_checkin": "checkin",
	"feat_attendance": "attendance",
	"feat_leave": "leave",
	"feat_holidays": "holidays",
	"feat_payslip": "payslip",
	"feat_approvals": "approvals",
	"feat_missions": "missions",
	"feat_mission_expenses": "mission_expenses",
	"feat_mission_manage": "mission_manage",
}


class MobileAccessProfile(Document):
	def validate(self) -> None:
		if not self.checkin_mode:
			self.checkin_mode = "GEOFENCE_STRICT"
		if self.checkin_mode in ("ANYWHERE_WITH_REASON", "ANY_WITH_REASON"):
			self.require_reason = 1
		if cint(self.max_gps_accuracy_meters) <= 0:
			self.max_gps_accuracy_meters = 50
		if cint(self.minimum_interval_minutes) < 0:
			self.minimum_interval_minutes = 1

		# Keep Table MultiSelect `features` synced with grouped checkboxes
		existing = {r.feature for r in (self.features or []) if r.feature}
		for fieldname, key in FEATURE_CHECKBOX_MAP.items():
			if cint(self.get(fieldname)):
				if key not in existing and frappe.db.exists("Mobile Feature", key):
					self.append("features", {"feature": key})
					existing.add(key)
