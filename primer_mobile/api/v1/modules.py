"""Generic read-only DocType, Report, and KPI endpoints.

SECURITY REQUIREMENT:
- Only explicitly configured and enabled Mobile Doc Config records are exposed.
- Native Frappe DocType/Report permissions & User Permissions are enforced on every read.
- Strictly read-only: no create, update, delete, or submit endpoints exist here.
"""

from __future__ import annotations

import base64
import html
import json
import re
import time
import frappe
from frappe import _
from frappe.utils import cint, flt

from primer_mobile.core.access import profile_features, resolve_profile
from primer_mobile.core.mobile_api import require_mobile_session
from primer_mobile.primer_mobile_app.doctype.mobile_doc_config.mobile_doc_config import is_sensitive_fieldname

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean_text(val: str) -> str:
	stripped = _HTML_TAG_RE.sub(" ", html.unescape(val))
	return _WS_RE.sub(" ", stripped).strip()


def _format_field_display(fieldtype: str | None, val, lang: str = "ar"):
	if fieldtype == "Check":
		return ("نعم" if lang == "ar" else "Yes") if cint(val) else None
	if isinstance(val, str) and ("<" in val and ">" in val):
		return _clean_text(val)
	if fieldtype == "Percent" and val is not None:
		return f"{flt(val):g}%"
	return val

_STANDARD_FIELDS = {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx"}
_EXCLUDED_FIELDTYPES = {
	"Password",
	"HTML",
	"Code",
	"Button",
	"Section Break",
	"Column Break",
	"Tab Break",
	"Fold",
	"Heading",
	"Image",
}


def _require_module_feature(feature_key: str) -> None:
	require_mobile_session()
	profile = resolve_profile(frappe.session.user)
	if not profile:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("No active mobile access profile."), title="NO_PROFILE")

	features = profile_features(profile)
	matched = next((f for f in features if f.feature_key == feature_key), None)
	if not matched or matched.release_state == "HIDDEN":
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Module is not available."), title="FEATURE_DISABLED")

	if matched.release_state == "COMING_SOON":
		frappe.local.response.http_status_code = 403
		frappe.throw(_("This module is coming soon."), title="FEATURE_COMING_SOON")


def _resolve_view_config(doc_key: str, expected_view_type: str | None = None):
	require_mobile_session()
	profile = resolve_profile(frappe.session.user)
	if not profile:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("No active mobile access profile."), frappe.PermissionError, title="NO_PROFILE")

	cfg_name = doc_key if frappe.db.exists("Mobile Doc Config", doc_key) else frappe.db.get_value(
		"Mobile Doc Config", {"config_key": doc_key}, "name"
	)
	if not cfg_name:
		frappe.local.response.http_status_code = 404
		frappe.throw(_("View configuration not found: {0}").format(doc_key), frappe.DoesNotExistError, title="NOT_FOUND")

	cfg = frappe.get_doc("Mobile Doc Config", cfg_name)
	if not cint(cfg.enabled) or cfg.release_state != "AVAILABLE":
		frappe.local.response.http_status_code = 403
		frappe.throw(_("This view is currently unavailable."), frappe.PermissionError, title="FEATURE_DISABLED")

	actual_vt = cfg.view_type or "DocType"
	if expected_view_type:
		allowed_vts = ("DocType", "Number Card") if expected_view_type == "DocType" else (expected_view_type,)
		if actual_vt not in allowed_vts:
			frappe.local.response.http_status_code = 400
			frappe.throw(_("View configuration type mismatch."), frappe.ValidationError, title="INVALID_VIEW_TYPE")

	if cfg.required_feature:
		entitled = {f.feature_key: f for f in profile_features(profile)}
		matched = entitled.get(cfg.required_feature)
		if not matched or matched.release_state != "AVAILABLE":
			frappe.local.response.http_status_code = 403
			frappe.throw(_("You do not have access to this feature."), frappe.PermissionError, title="FEATURE_DISABLED")

	return cfg


def _get_read_permlevels(target_dt: str) -> set[int]:
	"""Return readable permlevels for current user on target_dt."""
	try:
		roles = set(frappe.get_roles())
		if "Administrator" in roles or frappe.session.user == "Administrator":
			return {0, 1, 2, 3, 4, 5}
		meta = frappe.get_meta(target_dt)
		levels = {
			cint(p.permlevel)
			for p in (getattr(meta, "permissions", None) or [])
			if p.role in roles and cint(p.get("read"))
		}
		if not levels and frappe.permissions.get_role_permissions(meta).get("read"):
			return {0}
		return levels or {0}
	except Exception:
		return {0}


def _is_valid_field(meta, fieldname: str | None, permitted_levels: set[int] | None = None) -> bool:
	if not fieldname:
		return False
	if fieldname in _STANDARD_FIELDS:
		return True
	df = meta.get_field(fieldname)
	if not df or df.fieldtype in _EXCLUDED_FIELDTYPES or df.fieldtype == "Table":
		return False
	if permitted_levels is not None and cint(df.permlevel) not in permitted_levels:
		return False
	return True


@frappe.whitelist(methods=["POST"])
def get_kpis(module: str) -> dict:
	"""Fetch configured KPIs for an available module."""
	_require_module_feature(module)

	kpis = frappe.get_all(
		"Mobile KPI",
		filters={"module_key": module, "enabled": 1, "release_state": "AVAILABLE"},
		fields=["kpi_key", "label_en", "label_ar", "number_card", "currency"],
		order_by="sort_order asc",
	)

	out = []
	for k in kpis:
		val = 0
		if k.number_card:
			try:
				card = frappe.get_doc("Number Card", k.number_card)
				from frappe.desk.doctype.number_card.number_card import get_result

				val = get_result(card.name)
			except Exception:
				val = 0

		out.append(
			{
				"kpi_key": k.kpi_key,
				"label_en": k.label_en,
				"label_ar": k.label_ar,
				"value": val,
				"currency": k.currency,
			}
		)

	return {"kpis": out}


@frappe.whitelist(methods=["GET", "POST"])
def list_docs(
	doc_key: str | None = None,
	module: str | None = None,
	search: str | None = None,
	filters: dict | str | None = None,
	page: int = 1,
	page_size: int = 20,
) -> dict:
	"""Fetch paginated read-only document list governed by user permissions."""
	if not doc_key:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Missing doc_key parameter."), frappe.ValidationError, title="MISSING_DOC_KEY")

	cfg = _resolve_view_config(doc_key, expected_view_type="DocType")

	target_dt = cfg.target_doctype
	if not target_dt or not frappe.db.exists("DocType", target_dt):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("DocType not found: {0}").format(target_dt or doc_key), frappe.DoesNotExistError, title="NOT_FOUND")

	if not frappe.has_permission(target_dt, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("You do not have permission to view {0}.").format(target_dt), frappe.PermissionError, title="PERMISSION_DENIED")

	meta = frappe.get_meta(target_dt)
	permitted_levels = _get_read_permlevels(target_dt)
	page = max(cint(page), 1)
	page_size = min(max(cint(page_size or cfg.default_page_size or 20), 1), 50)

	base_filters = {}
	if cfg.base_filters_json:
		try:
			parsed = json.loads(cfg.base_filters_json)
			if isinstance(parsed, dict):
				base_filters = parsed
		except Exception:
			pass

	extra_filters = {}
	if filters:
		if isinstance(filters, str):
			try:
				parsed_extra = json.loads(filters)
				if isinstance(parsed_extra, dict):
					extra_filters = parsed_extra
			except Exception:
				pass
		elif isinstance(filters, dict):
			extra_filters = filters

	combined_filters = {**base_filters, **extra_filters}

	title_field = cfg.title_field if _is_valid_field(meta, cfg.title_field, permitted_levels) else "name"
	subtitle_field = cfg.subtitle_field if _is_valid_field(meta, cfg.subtitle_field, permitted_levels) else None
	status_field = cfg.status_field if _is_valid_field(meta, cfg.status_field, permitted_levels) else None
	amount_field = cfg.amount_field if _is_valid_field(meta, cfg.amount_field, permitted_levels) else None
	currency_field = "currency" if _is_valid_field(meta, "currency", permitted_levels) else None
	sort_field = cfg.allowed_sort_field if _is_valid_field(meta, cfg.allowed_sort_field, permitted_levels) else "modified"
	if not sort_field.isidentifier():
		sort_field = "modified"

	fields = ["name"]
	for fn in (title_field, subtitle_field, status_field, amount_field, currency_field):
		if fn and fn not in fields:
			fields.append(fn)

	try:
		if cint(meta.issingle):
			single_doc = frappe.get_single(target_dt)
			rows = [frappe._dict({fn: single_doc.get(fn) for fn in fields})]
		else:
			or_filters = None
			clean_search = (search or "").strip()
			if clean_search:
				or_filters = [["name", "like", f"%{clean_search}%"]]
				if title_field and title_field != "name":
					or_filters.append([title_field, "like", f"%{clean_search}%"])
				if subtitle_field and subtitle_field != "name":
					or_filters.append([subtitle_field, "like", f"%{clean_search}%"])

			rows = frappe.get_list(
				target_dt,
				filters=combined_filters,
				or_filters=or_filters,
				fields=fields,
				order_by=f"{sort_field} desc",
				start=(page - 1) * page_size,
				page_length=page_size + 1,
			)
	except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError):
		raise
	except Exception as exc:
		frappe.log_error(title=f"primer_mobile list_docs failed: {doc_key}", message=frappe.get_traceback())
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Unable to load records: {0}").format(str(exc)), frappe.ValidationError, title="LIST_DOCS_FAILED")

	formatted_rows = []
	for r in rows[:page_size]:
		row_name = r.get("name") or target_dt
		formatted_rows.append(
			{
				"name": row_name,
				"title": r.get(title_field) or row_name,
				"subtitle": r.get(subtitle_field) if subtitle_field else None,
				"status": r.get(status_field) if status_field else None,
				"amount": r.get(amount_field) if amount_field else None,
				"currency": r.get(currency_field) if currency_field else None,
				"values": r,
			}
		)

	return {
		"config_key": cfg.config_key,
		"doctype": target_dt,
		"label_ar": cfg.label_ar,
		"label_en": cfg.label_en,
		"schema": {
			"title_field": title_field,
			"subtitle_field": subtitle_field,
			"status_field": status_field,
			"amount_field": amount_field,
			"currency_field": currency_field,
		},
		"rows": formatted_rows,
		"page": page,
		"page_size": page_size,
		"has_more": len(rows) > page_size,
	}


@frappe.whitelist(methods=["GET", "POST"])
def get_doc(doc_key: str | None = None, name: str | None = None, module: str | None = None) -> dict:
	"""Fetch single read-only document details with safe field filtering."""
	if not doc_key or not name:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Missing doc_key or document name."), frappe.ValidationError, title="MISSING_PARAMS")

	cfg = _resolve_view_config(doc_key, expected_view_type="DocType")

	target_dt = cfg.target_doctype
	if not target_dt or not frappe.db.exists("DocType", target_dt):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("DocType not found."), frappe.DoesNotExistError, title="NOT_FOUND")

	if not frappe.has_permission(target_dt, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Permission denied."), frappe.PermissionError, title="PERMISSION_DENIED")

	try:
		doc = frappe.get_doc(target_dt, name)
		if not doc.has_permission("read"):
			frappe.local.response.http_status_code = 403
			frappe.throw(_("Permission denied."), frappe.PermissionError, title="PERMISSION_DENIED")
	except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError):
		raise
	except Exception as exc:
		frappe.log_error(title=f"primer_mobile get_doc failed: {doc_key}", message=frappe.get_traceback())
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Unable to read document: {0}").format(str(exc)), frappe.ValidationError, title="DOC_READ_FAILED")

	meta = frappe.get_meta(target_dt)
	permitted_levels = set(doc.get_permlevel_access("read"))

	configured_detail_fields = [
		item.strip()
		for item in (cfg.detail_fields or "").replace(",", "\n").splitlines()
		if item.strip()
	]
	if not configured_detail_fields and getattr(cfg, "doc_fields", None):
		configured_detail_fields = [
			(r.get("fieldname") if isinstance(r, dict) else getattr(r, "fieldname", None))
			for r in sorted(cfg.doc_fields or [], key=lambda x: cint(getattr(x, "sort_order", 10)))
			if (r.get("fieldname") if isinstance(r, dict) else getattr(r, "fieldname", None))
		]

	safe_fields = []
	safe_tables = []
	safe_values = {"name": doc.name}

	if configured_detail_fields:
		field_defs = []
		for fn in configured_detail_fields:
			if is_sensitive_fieldname(fn):
				continue
			df = meta.get_field(fn)
			if df:
				field_defs.append(df)
			elif fn in _STANDARD_FIELDS:
				safe_fields.append({"fieldname": fn, "label": _(fn.replace("_", " ").title()), "fieldtype": "Data", "value": doc.get(fn)})
				safe_values[fn] = doc.get(fn)
	else:
		field_defs = list(meta.fields)

	for df in field_defs:
		if df.fieldtype in _EXCLUDED_FIELDTYPES or cint(df.hidden) or is_sensitive_fieldname(df.fieldname):
			continue
		if cint(df.permlevel) not in permitted_levels:
			continue

		val = doc.get(df.fieldname)
		if df.fieldtype == "Table":
			if not df.options:
				continue
			child_rows = val or []
			if not child_rows:
				continue
			try:
				child_meta = frappe.get_meta(df.options)
			except Exception:
				continue
			child_cols = [
				{"fieldname": cdf.fieldname, "label": _(cdf.label or cdf.fieldname), "fieldtype": cdf.fieldtype}
				for cdf in child_meta.fields
				if cdf.fieldtype not in _EXCLUDED_FIELDTYPES
				and cdf.fieldtype != "Table"
				and not cint(cdf.hidden)
				and (cint(cdf.in_list_view) or cdf.fieldname in ("item_code", "item_name", "qty", "rate", "amount"))
			][:6]
			if not child_cols:
				child_cols = [
					{"fieldname": cdf.fieldname, "label": _(cdf.label or cdf.fieldname), "fieldtype": cdf.fieldtype}
					for cdf in child_meta.fields
					if cdf.fieldtype not in _EXCLUDED_FIELDTYPES and cdf.fieldtype != "Table" and not cint(cdf.hidden)
				][:5]

			formatted_child_rows = []
			for row in child_rows[:50]:
				formatted_row = {}
				for c in child_cols:
					c_fn = c["fieldname"]
					c_ft = c.get("fieldtype")
					raw_c = row.get(c_fn)
					if c_ft == "Check":
						formatted_row[c_fn] = _format_field_display("Check", raw_c, frappe.local.lang or "ar")
					else:
						formatted_row[c_fn] = _format_field_display(c_ft, raw_c, frappe.local.lang or "ar")
				formatted_child_rows.append(formatted_row)
			safe_tables.append(
				{
					"fieldname": df.fieldname,
					"label": _(df.label or df.fieldname),
					"columns": child_cols,
					"rows": formatted_child_rows,
				}
			)
		else:
			if df.fieldtype == "Check" and not cint(val):
				continue
			if val in (None, "") and not configured_detail_fields:
				continue
			lang_code = getattr(frappe.local, "lang", None) or "ar"
			display_val = _format_field_display(df.fieldtype, val, lang_code)
			safe_values[df.fieldname] = val
			if len(safe_fields) < 40 or configured_detail_fields:
				safe_fields.append(
					{
						"fieldname": df.fieldname,
						"label": _(df.label or df.fieldname),
						"fieldtype": df.fieldtype,
						"value": val,
						"display_value": display_val,
					}
				)

	summary_title = doc.get(cfg.title_field or "name") or doc.name
	summary_subtitle = doc.get(cfg.subtitle_field) if getattr(cfg, "subtitle_field", None) else None
	summary_status = doc.get(cfg.status_field) if getattr(cfg, "status_field", None) else doc.get("status")
	summary_amount = doc.get(cfg.amount_field) if getattr(cfg, "amount_field", None) else None

	return {
		"config_key": cfg.config_key,
		"doctype": target_dt,
		"label_ar": cfg.label_ar,
		"label_en": cfg.label_en,
		"schema": {
			"title_field": cfg.title_field or "name",
			"subtitle_field": cfg.subtitle_field,
			"status_field": cfg.status_field,
			"amount_field": cfg.amount_field,
		},
		"summary": {
			"title": summary_title,
			"subtitle": summary_subtitle,
			"status": summary_status,
			"amount": summary_amount,
			"currency": doc.get("currency"),
		},
		"name": doc.name,
		"fields": safe_fields,
		"tables": safe_tables,
		"values": safe_values,
	}


@frappe.whitelist(methods=["GET", "POST"])
def run_report(doc_key: str | None = None, filters: dict | str | None = None) -> dict:
	"""Execute a configured Report strictly read-only, enforcing Report & DocType permissions."""
	if not doc_key:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Missing doc_key parameter."), frappe.ValidationError, title="MISSING_DOC_KEY")

	cfg = _resolve_view_config(doc_key, expected_view_type="Report")
	report_name = cfg.target_report

	if not report_name or not frappe.db.exists("Report", report_name):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Report not found: {0}").format(report_name or doc_key), frappe.DoesNotExistError, title="NOT_FOUND")

	report_doc = frappe.get_doc("Report", report_name)
	if cint(report_doc.disabled):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Report is disabled."), frappe.PermissionError, title="FEATURE_DISABLED")

	if report_doc.ref_doctype and not frappe.has_permission(report_doc.ref_doctype, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("You do not have permission to view this report."), frappe.PermissionError, title="PERMISSION_DENIED")

	try:
		if hasattr(report_doc, "is_permitted") and not report_doc.is_permitted():
			frappe.local.response.http_status_code = 403
			frappe.throw(_("You do not have permission to run this report."), frappe.PermissionError, title="PERMISSION_DENIED")
	except frappe.PermissionError:
		raise
	except Exception:
		pass

	effective_filters = {}
	if cfg.default_filters_json:
		try:
			parsed_def = json.loads(cfg.default_filters_json)
			if isinstance(parsed_def, dict):
				effective_filters.update(parsed_def)
		except Exception:
			pass

	if filters:
		if isinstance(filters, str):
			try:
				parsed_in = json.loads(filters)
				if isinstance(parsed_in, dict):
					effective_filters.update(parsed_in)
			except Exception:
				pass
		elif isinstance(filters, dict):
			effective_filters.update(filters)

	max_rows = min(max(cint(cfg.max_rows or 100), 10), 200)

	t0 = time.monotonic()
	try:
		if report_doc.report_type == "Report Builder":
			res = _run_report_builder(report_doc, effective_filters, max_rows)
		else:
			from frappe.desk.query_report import run as execute_query_report

			res = execute_query_report(report_name, filters=effective_filters, ignore_prepared_report=True) or {}
	except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError):
		raise
	except Exception as exc:
		frappe.log_error(title=f"primer_mobile run_report failed: {report_name}", message=frappe.get_traceback())
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Unable to run report {0}: {1}").format(report_name, str(exc)), frappe.ValidationError, title="REPORT_EXECUTION_FAILED")

	if (time.monotonic() - t0) > 10.0:
		frappe.local.response.http_status_code = 504
		frappe.throw(
			_("Report exceeded the 10-second mobile limit. Please add narrower filters."),
			frappe.ValidationError,
			title="REPORT_TOO_HEAVY",
		)

	raw_cols = res.get("columns") or []
	raw_rows = res.get("result") or []

	columns = _normalize_report_columns(raw_cols)
	if not columns and raw_rows and isinstance(raw_rows[0], dict):
		columns = [
			{"fieldname": k, "label": str(k).replace("_", " ").title(), "fieldtype": "Data", "width": 120}
			for k in raw_rows[0].keys()
			if k != "bold"
		]

	truncated = len(raw_rows) > max_rows
	rows = _normalize_report_rows(raw_rows[:max_rows], columns)

	return {
		"config_key": cfg.config_key,
		"report_name": report_name,
		"label_ar": cfg.label_ar,
		"label_en": cfg.label_en,
		"columns": columns,
		"rows": rows,
		"total_rows": len(raw_rows),
		"truncated": truncated,
		"report_summary": res.get("report_summary") or [],
		"message": res.get("message"),
	}


@frappe.whitelist(methods=["GET", "POST"])
def get_pdf(doc_key: str | None = None, name: str | None = None) -> dict:
	"""Render a read-only PDF (base64) for a configured DocType, enforcing Frappe permissions."""
	if not doc_key or not name:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Missing doc_key or document name."), frappe.ValidationError, title="MISSING_PARAMS")

	cfg = _resolve_view_config(doc_key, expected_view_type="DocType")
	target_dt = cfg.target_doctype
	if not target_dt or not frappe.db.exists("DocType", target_dt):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("DocType not found."), frappe.DoesNotExistError, title="NOT_FOUND")

	if not frappe.has_permission(target_dt, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Permission denied."), frappe.PermissionError, title="PERMISSION_DENIED")

	doc = frappe.get_doc(target_dt, name)
	if hasattr(doc, "has_permission") and not doc.has_permission("read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Permission denied."), frappe.PermissionError, title="PERMISSION_DENIED")

	pdf_bytes = frappe.get_print(target_dt, doc.name or name, as_pdf=True) or b""
	if isinstance(pdf_bytes, str):
		pdf_bytes = pdf_bytes.encode("utf-8")

	safe_filename = f"{frappe.scrub(target_dt)}_{doc.name or name}.pdf"
	return {
		"ok": True,
		"doc_key": cfg.config_key,
		"doctype": target_dt,
		"name": doc.name or name,
		"filename": safe_filename,
		"content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
	}


def _run_report_builder(report_doc, effective_filters: dict, max_rows: int) -> dict:
	"""Execute a standard Report Builder report safely via frappe.get_list."""
	ref_dt = report_doc.ref_doctype
	if not ref_dt or not frappe.db.exists("DocType", ref_dt):
		frappe.throw(_("Report reference DocType is missing."), frappe.ValidationError, title="REPORT_EXECUTION_FAILED")

	spec = {}
	if report_doc.json:
		try:
			spec = json.loads(report_doc.json) or {}
		except Exception:
			spec = {}

	meta = frappe.get_meta(ref_dt)
	permitted_levels = _get_read_permlevels(ref_dt)

	raw_fields = spec.get("fields") or []
	fields = ["name"]
	columns = [{"fieldname": "name", "label": _("ID"), "fieldtype": "Data", "width": 140}]

	for item in raw_fields:
		fn = item[0] if isinstance(item, (list, tuple)) and item else (item if isinstance(item, str) else None)
		if not fn or fn == "name" or fn in fields:
			continue
		if _is_valid_field(meta, fn, permitted_levels):
			df = meta.get_field(fn)
			fields.append(fn)
			columns.append(
				{
					"fieldname": fn,
					"label": _(df.label or fn) if df else fn.replace("_", " ").title(),
					"fieldtype": df.fieldtype if df else "Data",
					"width": 130,
				}
			)

	rows = frappe.get_list(
		ref_dt,
		filters=effective_filters or None,
		fields=fields[:10],
		order_by="modified desc",
		limit_page_length=max_rows + 1,
	)
	return {"columns": columns[:10], "result": rows}


def _normalize_report_columns(raw_cols: list) -> list[dict]:
	columns = []
	for idx, col in enumerate(raw_cols):
		if isinstance(col, dict):
			fn = col.get("fieldname") or frappe.scrub(str(col.get("label") or f"col_{idx}"))
			columns.append(
				{
					"fieldname": fn,
					"label": str(col.get("label") or fn),
					"fieldtype": col.get("fieldtype") or "Data",
					"width": cint(col.get("width") or 120),
				}
			)
		elif isinstance(col, str):
			parts = col.split(":")
			label = parts[0].strip()
			ft = parts[1].split("/")[0].strip() if len(parts) > 1 and parts[1].strip() else "Data"
			columns.append(
				{
					"fieldname": frappe.scrub(label) or f"col_{idx}",
					"label": label,
					"fieldtype": ft,
					"width": 120,
				}
			)
	return columns


def _normalize_report_rows(raw_rows: list, columns: list[dict]) -> list[dict]:
	rows = []
	col_names = [c["fieldname"] for c in columns]
	for row in raw_rows:
		if row is None:
			continue
		if isinstance(row, dict):
			clean_row = {fn: row.get(fn) for fn in col_names}
			if row.get("bold"):
				clean_row["_is_total"] = True
			rows.append(clean_row)
		elif isinstance(row, (list, tuple)):
			clean_row = {}
			for idx, fn in enumerate(col_names):
				clean_row[fn] = row[idx] if idx < len(row) else None
			rows.append(clean_row)
	return rows


@frappe.whitelist(methods=["POST"])
def search_items(query: str | None = None, page: int = 1, page_size: int = 20) -> dict:
	"""Item lookup (Coming Soon in v1 unless Stock module is enabled)."""
	_require_module_feature("stock")
	page = max(cint(page), 1)
	page_size = min(max(cint(page_size), 1), 50)
	filters = {"disabled": 0}
	if query:
		filters["item_name"] = ["like", f"%{query}%"]

	items = frappe.get_list(
		"Item",
		filters=filters,
		fields=["item_code", "item_name", "stock_uom", "image"],
		start=(page - 1) * page_size,
		page_length=page_size + 1,
	)
	return {
		"items": items[:page_size],
		"page": page,
		"page_size": page_size,
		"has_more": len(items) > page_size,
	}


@frappe.whitelist(methods=["POST"])
def item_stock(item_code: str) -> dict:
	"""Item warehouse stock summary (Coming Soon in v1 unless Stock module is enabled)."""
	_require_module_feature("stock")

	item = frappe.get_doc("Item", item_code)
	bins = frappe.get_all(
		"Bin",
		filters={"item_code": item_code},
		fields=["warehouse", "actual_qty", "reserved_qty", "projected_qty"],
	)
	total = sum(flt(b.actual_qty) for b in bins)
	return {
		"item_code": item.item_code,
		"item_name": item.item_name,
		"uom": item.stock_uom,
		"total_qty": total,
		"warehouses": [
			{
				"warehouse": b.warehouse,
				"qty": flt(b.actual_qty),
				"reserved_qty": flt(b.reserved_qty),
				"projected_qty": flt(b.projected_qty),
			}
			for b in bins
		],
	}
