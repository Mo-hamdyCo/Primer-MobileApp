from __future__ import annotations

import json
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class MobileDocConfig(Document):
	def before_insert(self) -> None:
		if not self.config_key:
			raw = self.target_doctype if (self.view_type or "DocType") == "DocType" else self.target_report
			if raw:
				self.config_key = frappe.scrub(raw)

	def validate(self) -> None:
		self.read_only = 1
		if not self.view_type:
			self.view_type = "DocType"

		target = self.target_doctype if self.view_type == "DocType" else self.target_report
		if not self.config_key and target:
			self.config_key = frappe.scrub(target)
		if not self.label_en and target:
			self.label_en = target
		if not self.label_ar:
			self.label_ar = self.label_en or target

		if self.view_type == "DocType":
			if not self.target_doctype or not frappe.db.exists("DocType", self.target_doctype):
				frappe.throw(_("Please select a valid Target DocType."))
			if not self.title_field:
				meta = frappe.get_meta(self.target_doctype)
				self.title_field = meta.title_field or "name"
			self.default_page_size = min(max(cint(self.default_page_size or 20), 5), 50)
			if self.base_filters_json:
				_validate_json_dict(self.base_filters_json, "Base Filters (JSON)")
		elif self.view_type == "Report":
			if not self.target_report or not frappe.db.exists("Report", self.target_report):
				frappe.throw(_("Please select a valid Target Report."))
			self.max_rows = min(max(cint(self.max_rows or 100), 10), 500)
			if self.default_filters_json:
				_validate_json_dict(self.default_filters_json, "Default Filters (JSON)")


def _validate_json_dict(raw: str, label: str) -> None:
	try:
		parsed = json.loads(raw)
		if not isinstance(parsed, dict):
			raise ValueError
	except Exception:
		frappe.throw(_("{0} must be a valid JSON object (e.g. {{\"docstatus\": 1}}).").format(label))
