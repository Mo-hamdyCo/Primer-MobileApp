from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document


class MobileDevice(Document):
	def validate(self) -> None:
		# fcm_token is hidden/read_only and written via set_encrypted_password; prevent Desk save()
		# Document._save_passwords() from removing it when the form submits an empty value.
		self.flags.ignore_save_passwords = ["fcm_token"]
		if self.user and self.device_id:
			existing = frappe.db.exists(
				"Mobile Device",
				{"user": self.user, "device_id": self.device_id, "name": ["!=", self.name]},
			)
			if existing:
				frappe.throw(
					_("A Mobile Device already exists for user {0} and device {1}.").format(
						self.user, self.device_id
					)
				)
