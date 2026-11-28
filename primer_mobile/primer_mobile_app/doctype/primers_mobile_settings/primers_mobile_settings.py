from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import cint


class PrimersMobileSettings(Document):
	def validate(self) -> None:
		if not cint(self.session_epoch):
			self.session_epoch = 1
		if cint(self.access_token_ttl_minutes) <= 0:
			self.access_token_ttl_minutes = 60
		if cint(self.refresh_token_ttl_days) < 0:
			self.refresh_token_ttl_days = 0
		if cint(self.max_active_devices_per_user) <= 0:
			self.max_active_devices_per_user = 2
		if cint(self.log_retention_days) <= 0:
			self.log_retention_days = 90
		if not self.fcm_transport:
			self.fcm_transport = "DIRECT"

	def on_update(self) -> None:
		# Keep config_version bumped cleanly via SQL so no recursion occurs
		frappe.cache.delete_value("primers_mobile:config_version")
