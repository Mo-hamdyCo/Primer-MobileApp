from __future__ import annotations

import json
import re
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

SENSITIVE_FIELD_BLACKLIST = {
	"password",
	"pwd",
	"api_key",
	"api_secret",
	"access_token",
	"refresh_token",
	"access_token_hash",
	"refresh_token_hash",
	"previous_refresh_token_hash",
	"firebase_service_account",
	"secret",
	"private_key",
	"token_hash",
}

_SENSITIVE_SUBSTRINGS = ("password", "secret", "token_hash", "api_key", "private_key")


def is_sensitive_fieldname(fieldname: str | None) -> bool:
	if not fieldname:
		return False
	clean = str(fieldname).strip().lower()
	if clean in SENSITIVE_FIELD_BLACKLIST:
		return True
	return any(sub in clean for sub in _SENSITIVE_SUBSTRINGS)


class MobileDocConfig(Document):
	def before_insert(self) -> None:
		if not getattr(self, "config_key", None):
			raw = (
				getattr(self, "target_report", None)
				if (getattr(self, "view_type", None) or "DocType") == "Report"
				else getattr(self, "target_doctype", None)
			)
			if raw:
				self.config_key = frappe.scrub(raw)

	def validate(self) -> None:
		self.read_only = 1
		if not getattr(self, "view_type", None):
			self.view_type = "DocType"

		target = getattr(self, "target_report", None) if self.view_type == "Report" else getattr(self, "target_doctype", None)
		if not getattr(self, "config_key", None) and target:
			self.config_key = frappe.scrub(target)
		if not getattr(self, "label_en", None) and target:
			self.label_en = target
		if not getattr(self, "label_ar", None):
			self.label_ar = getattr(self, "label_en", None) or target

		if self.view_type in ("DocType", "Number Card"):
			if not getattr(self, "target_doctype", None) or not frappe.db.exists("DocType", self.target_doctype):
				frappe.throw(_("Please select a valid Target DocType."))
			if not getattr(self, "title_field", None):
				meta = frappe.get_meta(self.target_doctype)
				self.title_field = getattr(meta, "title_field", None) or "name"
			self.default_page_size = min(max(cint(getattr(self, "default_page_size", None) or 20), 5), 50)
			if getattr(self, "base_filters_json", None):
				_validate_json_dict(self.base_filters_json, "Base Filters (JSON)")
			self._validate_safe_fields()
		elif self.view_type == "Report":
			if not getattr(self, "target_report", None) or not frappe.db.exists("Report", self.target_report):
				frappe.throw(_("Please select a valid Target Report."))
			self.max_rows = min(max(cint(getattr(self, "max_rows", None) or 100), 10), 200)
			if getattr(self, "default_filters_json", None):
				_validate_json_dict(self.default_filters_json, "Default Filters (JSON)")

	def _validate_safe_fields(self) -> None:
		candidates: list[str] = []
		for attr in ("title_field", "subtitle_field", "status_field", "amount_field", "card_date_field", "number_card_field", "allowed_sort_field"):
			val = getattr(self, attr, None)
			if val:
				candidates.append(str(val).strip())
		if getattr(self, "detail_fields", None):
			for part in re.split(r"[\s,]+", str(self.detail_fields).strip()):
				if part:
					candidates.append(part)
		for row in getattr(self, "doc_fields", None) or []:
			fn = row.get("fieldname") if isinstance(row, dict) else getattr(row, "fieldname", None)
			if fn:
				candidates.append(str(fn).strip())

		for fn in candidates:
			if is_sensitive_fieldname(fn):
				frappe.throw(
					_("Field '{0}' cannot be exposed on mobile for security reasons.").format(fn),
					frappe.ValidationError,
				)


def _validate_json_dict(raw: str, label: str) -> None:
	try:
		parsed = json.loads(raw)
		if not isinstance(parsed, dict):
			raise ValueError
	except Exception:
		frappe.throw(_("{0} must be a valid JSON object (e.g. {{\"docstatus\": 1}}).").format(label))
