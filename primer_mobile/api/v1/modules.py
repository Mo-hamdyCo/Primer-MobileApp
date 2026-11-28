"""Generic read-only DocType, Report, and KPI endpoints.

SECURITY REQUIREMENT:
- Only explicitly configured and enabled Mobile Doc Config records are exposed.
- Native Frappe DocType/Report permissions & User Permissions are enforced on every read.
- Strictly read-only: no create, update, delete, or submit endpoints exist here.
"""

from __future__ import annotations

import json
import frappe
from frappe import _
from frappe.utils import cint, flt

from primer_mobile.core.access import profile_features, resolve_profile
from primer_mobile.core.mobile_api import require_mobile_session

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
		frappe.throw(_("No active mobile access profile."), title="NO_PROFILE")

	if not frappe.db.exists("Mobile Doc Config", doc_key):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("View configuration not found: {0}").format(doc_key), title="NOT_FOUND")

	cfg = frappe.get_doc("Mobile Doc Config", doc_key)
	if not cint(cfg.enabled) or cfg.release_state != "AVAILABLE":
		frappe.local.response.http_status_code = 403
		frappe.throw(_("This view is currently unavailable."), title="FEATURE_DISABLED")

	if expected_view_type and (cfg.view_type or "DocType") != expected_view_type:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("View configuration type mismatch."), title="INVALID_VIEW_TYPE")

	if cfg.required_feature:
		entitled = {f.feature_key: f for f in profile_features(profile)}
		matched = entitled.get(cfg.required_feature)
		if not matched or matched.release_state != "AVAILABLE":
			frappe.local.response.http_status_code = 403
			frappe.throw(_("You do not have access to this feature."), title="FEATURE_DISABLED")

	return cfg


def _is_valid_field(meta, fieldname: str | None) -> bool:
	if not fieldname:
		return False
	if fieldname in _STANDARD_FIELDS:
		return True
	df = meta.get_field(fieldname)
	return bool(df and df.fieldtype not in _EXCLUDED_FIELDTYPES and df.fieldtype != "Table")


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
	doc_key: str,
	module: str | None = None,
	search: str | None = None,
	filters: dict | str | None = None,
	page: int = 1,
	page_size: int = 20,
) -> dict:
	"""Fetch paginated read-only document list governed by user permissions."""
	cfg = _resolve_view_config(doc_key, expected_view_type="DocType")

	target_dt = cfg.target_doctype
	if not frappe.has_permission(target_dt, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("You do not have permission to view {0}.").format(target_dt), title="PERMISSION_DENIED")

	meta = frappe.get_meta(target_dt)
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

	title_field = cfg.title_field if _is_valid_field(meta, cfg.title_field) else "name"
	subtitle_field = cfg.subtitle_field if _is_valid_field(meta, cfg.subtitle_field) else None
	status_field = cfg.status_field if _is_valid_field(meta, cfg.status_field) else None
	amount_field = cfg.amount_field if _is_valid_field(meta, cfg.amount_field) else None
	currency_field = "currency" if _is_valid_field(meta, "currency") else None
	sort_field = cfg.allowed_sort_field if _is_valid_field(meta, cfg.allowed_sort_field) else "modified"

	fields = ["name"]
	for fn in (title_field, subtitle_field, status_field, amount_field, currency_field):
		if fn and fn not in fields:
			fields.append(fn)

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
		order_by=f"`{sort_field}` desc",
		start=(page - 1) * page_size,
		page_length=page_size + 1,
	)

	formatted_rows = []
	for r in rows[:page_size]:
		formatted_rows.append(
			{
				"name": r.name,
				"title": r.get(title_field) or r.name,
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
def get_doc(doc_key: str, name: str, module: str | None = None) -> dict:
	"""Fetch single read-only document details with safe field filtering."""
	cfg = _resolve_view_config(doc_key, expected_view_type="DocType")

	target_dt = cfg.target_doctype
	if not frappe.has_permission(target_dt, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Permission denied."), title="PERMISSION_DENIED")

	doc = frappe.get_doc(target_dt, name)
	if not doc.has_permission("read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Permission denied."), title="PERMISSION_DENIED")

	meta = frappe.get_meta(target_dt)
	permitted_levels = set(doc.get_permlevel_access("read"))

	configured_detail_fields = [
		item.strip()
		for item in (cfg.detail_fields or "").replace(",", "\n").splitlines()
		if item.strip()
	]

	safe_fields = []
	safe_tables = []
	safe_values = {"name": doc.name}

	if configured_detail_fields:
		field_defs = []
		for fn in configured_detail_fields:
			df = meta.get_field(fn)
			if df:
				field_defs.append(df)
			elif fn in _STANDARD_FIELDS:
				safe_fields.append({"fieldname": fn, "label": _(fn.replace("_", " ").title()), "fieldtype": "Data", "value": doc.get(fn)})
				safe_values[fn] = doc.get(fn)
	else:
		field_defs = list(meta.fields)

	for df in field_defs:
		if df.fieldtype in _EXCLUDED_FIELDTYPES or cint(df.hidden):
			continue
		if cint(df.permlevel) not in permitted_levels:
			continue

		val = doc.get(df.fieldname)
		if df.fieldtype == "Table":
			child_rows = val or []
			if not child_rows:
				continue
			child_meta = frappe.get_meta(df.options)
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

			formatted_child_rows = [
				{c["fieldname"]: row.get(c["fieldname"]) for c in child_cols}
				for row in child_rows[:50]
			]
			safe_tables.append(
				{
					"fieldname": df.fieldname,
					"label": _(df.label or df.fieldname),
					"columns": child_cols,
					"rows": formatted_child_rows,
				}
			)
		else:
			if val in (None, "") and not configured_detail_fields:
				continue
			safe_values[df.fieldname] = val
			if len(safe_fields) < 40 or configured_detail_fields:
				safe_fields.append(
					{
						"fieldname": df.fieldname,
						"label": _(df.label or df.fieldname),
						"fieldtype": df.fieldtype,
						"value": val,
					}
				)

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
		"name": doc.name,
		"fields": safe_fields,
		"tables": safe_tables,
		"values": safe_values,
	}


@frappe.whitelist(methods=["GET", "POST"])
def run_report(doc_key: str, filters: dict | str | None = None) -> dict:
	"""Execute a configured Report strictly read-only, enforcing Report & DocType permissions."""
	cfg = _resolve_view_config(doc_key, expected_view_type="Report")
	report_name = cfg.target_report

	if not frappe.db.exists("Report", report_name):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Report not found: {0}").format(report_name), title="NOT_FOUND")

	report_doc = frappe.get_doc("Report", report_name)
	if cint(report_doc.disabled):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Report is disabled."), title="FEATURE_DISABLED")

	if report_doc.ref_doctype and not frappe.has_permission(report_doc.ref_doctype, "read"):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("You do not have permission to view this report."), title="PERMISSION_DENIED")

	if hasattr(report_doc, "is_permitted") and not report_doc.is_permitted():
		frappe.local.response.http_status_code = 403
		frappe.throw(_("You do not have permission to run this report."), title="PERMISSION_DENIED")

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

	from frappe.desk.query_report import run as execute_query_report

	res = execute_query_report(report_name, filters=effective_filters, ignore_prepared_report=True) or {}

	raw_cols = res.get("columns") or []
	columns = _normalize_report_columns(raw_cols)

	raw_rows = res.get("result") or []
	max_rows = min(max(cint(cfg.max_rows or 100), 10), 500)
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
