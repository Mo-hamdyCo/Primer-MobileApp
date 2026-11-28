from __future__ import annotations

from frappe.model.document import Document


class MobileFeature(Document):
	def validate(self) -> None:
		if not self.feature_name:
			self.feature_name = self.label_en or self.feature_key
		if not self.label_en:
			self.label_en = self.feature_name or self.feature_key
		if not self.label_ar:
			self.label_ar = self.label_en
