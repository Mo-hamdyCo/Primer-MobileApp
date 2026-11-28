from __future__ import annotations

from frappe.model.document import Document
from frappe.utils import cint


class MobileAccessProfile(Document):
	def validate(self) -> None:
		if not self.checkin_mode:
			self.checkin_mode = "GEOFENCE"
		if self.checkin_mode == "ANYWHERE_WITH_REASON":
			self.require_reason = 1
		if cint(self.max_gps_accuracy_meters) <= 0:
			self.max_gps_accuracy_meters = 50
		if cint(self.minimum_interval_minutes) < 0:
			self.minimum_interval_minutes = 1
