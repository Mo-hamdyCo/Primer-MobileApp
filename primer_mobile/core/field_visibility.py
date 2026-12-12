"""Default-deny mobile field visibility engine + Link title resolution across all exposed DocTypes."""

from __future__ import annotations

import re
from typing import Any

import frappe
from frappe.utils import cint

DEFAULT_HIDDEN_STANDARD_FIELDS: frozenset[str] = frozenset(
	{
		"name",
		"idx",
		"docstatus",
		"owner",
		"modified_by",
		"creation",
		"modified",
		"parent",
		"parenttype",
		"parentfield",
		"naming_series",
		"amended_from",
	}
)

LAYOUT_BREAK_FIELDTYPES: frozenset[str] = frozenset(
	{"Section Break", "Column Break", "Tab Break", "Fold", "Heading"}
)

INTERNAL_TECHNICAL_DOCTYPES: frozenset[str] = frozenset(
	{
		"Mobile Device",
		"Mobile Idempotency Record",
		"Mobile Temporary Upload",
		"Mobile Log",
		"Mobile Push Log",
		"Mobile Checkin Attempt",
		"Mobile Feature",
		"Mobile Doc Config",
		"Mobile KPI",
		"Mobile Approval Source",
		"Mobile Access Profile",
		"Mobile User Settings",
		"Mobile Notification",
		"Mobile Notification Category",
	}
)

_TECHNICAL_SUFFIXES = ("_id", "_token", "_key", "_uuid")

_FALLBACK_TITLE_FIELDS = (
	"employee_name",
	"location_name",
	"title",
	"title_en",
	"title_ar",
	"full_name",
	"customer_name",
	"supplier_name",
	"item_name",
	"department_name",
	"shift_type_name",
	"type_name",
	"profile_name",
)


def is_default_hidden(df, value: Any = "__UNSET__", *, is_form_view: bool = False) -> tuple[bool, str | None]:
	"""Return (should_hide, reason) according to Phase 4 default-deny rules.

	Mandatory fields (reqd == 1) are NEVER hidden by default rules.
	"""
	if isinstance(df, str):
		fn = df
		if fn in DEFAULT_HIDDEN_STANDARD_FIELDS:
			return True, "standard_technical"
		fn_l = fn.lower()
		if fn_l.endswith(_TECHNICAL_SUFFIXES) or "connection" in fn_l:
			return True, "technical_name_pattern"
		return False, None

	fn = getattr(df, "fieldname", "") or ""
	ft = getattr(df, "fieldtype", "") or ""

	if ft in LAYOUT_BREAK_FIELDTYPES:
		return True, "layout_break"

	# Hard rule: never hide a required field
	if cint(getattr(df, "reqd", 0)) == 1:
		return False, None

	if cint(getattr(df, "hidden", 0)) == 1:
		return True, "meta_hidden"

	if fn in DEFAULT_HIDDEN_STANDARD_FIELDS:
		return True, "standard_technical"

	fn_l = fn.lower()
	if fn_l.endswith(_TECHNICAL_SUFFIXES) or "connection" in fn_l:
		return True, "technical_name_pattern"

	if ft == "Link" and (getattr(df, "options", None) or "") in INTERNAL_TECHNICAL_DOCTYPES:
		return True, "internal_technical_link"

	if is_form_view and cint(getattr(df, "read_only", 0)) == 1:
		if value != "__UNSET__" and value in (None, ""):
			return True, "empty_readonly"

	return False, None


def get_field_override_map(cfg) -> dict[str, dict[str, Any]]:
	"""Extract admin per-field overrides from Mobile Doc Config.doc_fields."""
	overrides: dict[str, dict[str, Any]] = {}
	for row in getattr(cfg, "doc_fields", None) or []:
		fn = row.get("fieldname") if isinstance(row, dict) else getattr(row, "fieldname", None)
		if not fn:
			continue
		overrides[fn] = {
			"slot": row.get("slot") if isinstance(row, dict) else getattr(row, "slot", "detail"),
			"sort_order": cint(row.get("sort_order") if isinstance(row, dict) else getattr(row, "sort_order", 10)),
			"label_ar": row.get("label_ar") if isinstance(row, dict) else getattr(row, "label_ar", None),
			"label_en": row.get("label_en") if isinstance(row, dict) else getattr(row, "label_en", None),
			"hidden": cint(row.get("hidden") if isinstance(row, dict) else getattr(row, "hidden", 0)),
			"show_in_list": cint(row.get("show_in_list") if isinstance(row, dict) else getattr(row, "show_in_list", 0)),
			"force_show": cint(row.get("force_show") if isinstance(row, dict) else getattr(row, "force_show", 0)),
		}
	return overrides


def should_show_field(
	df,
	override: dict[str, Any] | None = None,
	value: Any = "__UNSET__",
	*,
	is_form_view: bool = False,
) -> bool:
	"""Combine default-deny rules with admin overrides from Mobile Doc Config."""
	reqd = cint(getattr(df, "reqd", 0)) if not isinstance(df, str) else 0
	if override:
		if cint(override.get("hidden", 0)) == 1 and reqd != 1:
			return False
		if cint(override.get("force_show", 0)) == 1:
			return True

	hidden, _reason = is_default_hidden(df, value=value, is_form_view=is_form_view)
	return not hidden


def _resolve_target_title_field(target_doctype: str) -> str | None:
	try:
		tmeta = frappe.get_meta(target_doctype)
		tf = getattr(tmeta, "title_field", None)
		if tf and tf != "name":
			return tf
		for cand in _FALLBACK_TITLE_FIELDS:
			if tmeta.get_field(cand):
				return cand
	except Exception:
		pass
	return None


def resolve_link_display(target_doctype: str | None, value: Any, cache: dict[tuple[str, str], str] | None = None) -> Any:
	"""Resolve raw Link document ID to its human-readable title/name field."""
	if not target_doctype or value in (None, ""):
		return value
	raw_val = str(value)
	ckey = (target_doctype, raw_val)
	if cache is not None and ckey in cache:
		return cache[ckey]

	tf = _resolve_target_title_field(target_doctype)
	resolved = raw_val
	if tf:
		try:
			fetched = frappe.db.get_value(target_doctype, raw_val, tf)
			if fetched not in (None, ""):
				resolved = str(fetched)
		except Exception:
			pass
	if cache is not None:
		cache[ckey] = resolved
	return resolved


def audit_default_hidden_fields(doctype: str) -> list[dict[str, str]]:
	"""Return list of fields hidden by default-deny rules on a DocType (used for audit reporting)."""
	meta = frappe.get_meta(doctype)
	out = []
	for fn in sorted(DEFAULT_HIDDEN_STANDARD_FIELDS):
		out.append({"fieldname": fn, "reason": "standard_technical"})
	for df in getattr(meta, "fields", None) or []:
		hidden, reason = is_default_hidden(df, is_form_view=False)
		if hidden and reason:
			out.append({"fieldname": df.fieldname, "reason": reason})
	return out
