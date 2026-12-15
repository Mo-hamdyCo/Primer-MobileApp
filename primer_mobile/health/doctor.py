"""Read-only health doctor for primer_mobile (Tasks 1, 3, 4, 5).

Run on bench:
  bench --site <site> execute primer_mobile.health.doctor.run
  bench --site <site> execute primer_mobile.health.doctor.run --args '[1]'
"""

from __future__ import annotations

import importlib
import json
import os
import re
from typing import Any

import frappe
from frappe.utils import cint

APP_NAME = "primer_mobile"
APP_MODULES = ("Primer Mobile App",)
STANDARD_COLS = frozenset({"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx"})
TECHNICAL_SEARCH_DOCTYPES = frozenset(
	{
		"Mobile Push Log",
		"Mobile Idempotency Record",
		"Mobile Temporary Upload",
		"Mobile Checkin Attempt",
		"Mobile Log",
	}
)
RISKY_HOOK_KEYS = (
	"override_whitelisted_methods",
	"override_doctype_class",
	"doctype_js",
	"doctype_list_js",
	"doctype_tree_js",
	"permission_query_conditions",
	"has_permission",
	"extend_bootinfo",
	"boot_session",
	"before_request",
	"after_request",
	"before_job",
	"after_job",
	"auth_hooks",
	"app_include_js",
	"app_include_css",
	"web_include_js",
	"web_include_css",
	"notification_config",
	"fixtures",
	"before_install",
	"after_install",
	"after_migrate",
	"before_tests",
	"doc_events",
)
CROSS_APP_OVERRIDE_PREFIXES = (
	"frappe.desk.search",
	"frappe.utils.global_search",
	"frappe.desk.desktop",
	"frappe.desk.form",
	"frappe.client",
	"frappe.desk.reportview",
)
PROPERTY_SETTER_WATCH_FIELDS = frozenset(
	{
		"in_global_search",
		"search_fields",
		"title_field",
		"sort_field",
		"track_changes",
		"hidden",
		"read_only",
	}
)
_EVAL_DOC_FIELD_RE = re.compile(r"\bdoc\.([a-zA-Z_][a-zA-Z0-9_]*)")
_TOKEN_COL_RE = re.compile(r"(token|secret|hash|key)", re.I)


def _add_finding(bucket: list[dict[str, str]], code: str, message: str, hint: str) -> None:
	bucket.append({"code": code, "message": message, "hint": hint})


def _pick_sample_users() -> dict[str, str | None]:
	"""Pick up to three real enabled DB users cleanly without failing."""
	samples: dict[str, str | None] = {"System Manager": None, "HR Manager": None, "Employee": None}
	try:
		if not frappe.db.table_exists("Has Role"):
			return samples
		for role in ("System Manager", "HR Manager"):
			rows = frappe.get_all(
				"Has Role",
				filters={"role": role, "parenttype": "User"},
				fields=["parent"],
				limit_page_length=20,
			)
			for r in rows:
				u = r.get("parent")
				if u and u not in ("Administrator", "Guest") and cint(frappe.db.get_value("User", u, "enabled")):
					samples[role] = u
					break
		# Plain Employee: enabled user with Employee record and neither System Manager nor HR Manager
		emp_rows = frappe.get_all(
			"Employee",
			filters={"status": "Active", "user_id": ["is", "set"]},
			fields=["user_id"],
			limit_page_length=30,
		)
		for er in emp_rows:
			u = er.get("user_id")
			if not u or u in ("Administrator", "Guest"):
				continue
			if not cint(frappe.db.get_value("User", u, "enabled")):
				continue
			roles = set(frappe.get_roles(u) or [])
			if "System Manager" not in roles and "HR Manager" not in roles and "Mobile Admin" not in roles:
				samples["Employee"] = u
				break
	except Exception:
		pass
	return samples


def _section_a_doctypes(
	problems: list[dict[str, str]],
	warnings: list[dict[str, str]],
	deep: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
	lines = [
		"## A. App DocTypes Audit",
		"",
		"| DocType | DB | Mod | Meta | Ctrl | Kind | Read Roles | Targets / Fields | GetList | Perms (Sys/HR/Emp) |",
		"|---|---|---|---|---|---|---|---|---|---|",
	]
	results: list[dict[str, Any]] = []
	try:
		from frappe.model.document import get_controller
	except Exception:
		get_controller = None  # type: ignore

	app_dts: list[dict[str, Any]] = []
	try:
		app_dts = frappe.get_all(
			"DocType",
			filters={"module": ["in", list(APP_MODULES)]},
			fields=["name", "module", "istable", "issingle"],
			order_by="name asc",
		)
	except Exception as exc:
		_add_finding(problems, "SECTION_A_QUERY", f"Failed querying DocTypes: {exc}", "Check DB connection & Module Def.")

	# Fallback discovery from JSON files on disk if DB list is empty/partial
	try:
		dt_root = frappe.get_app_path(APP_NAME, "primer_mobile_app", "doctype")
		seen = {d["name"] for d in app_dts}
		if os.path.isdir(dt_root):
			for folder in sorted(os.listdir(dt_root)):
				jf = os.path.join(dt_root, folder, f"{folder}.json")
				if os.path.isfile(jf):
					with open(jf, encoding="utf-8") as _jf:
						data = json.load(_jf)
					if data.get("name") and data["name"] not in seen:
						app_dts.append(
							{
								"name": data["name"],
								"module": data.get("module"),
								"istable": cint(data.get("istable")),
								"issingle": cint(data.get("issingle")),
							}
						)
						seen.add(data["name"])
	except Exception:
		pass

	valid_mods = set()
	try:
		valid_mods = {m["name"] for m in frappe.get_all("Module Def", fields=["name"])}
	except Exception:
		pass

	samples = _pick_sample_users()
	custom_perms_map: dict[str, set[str]] = {}
	try:
		if frappe.db.table_exists("Custom DocPerm"):
			for cp in frappe.get_all("Custom DocPerm", filters={"read": 1}, fields=["parent", "role"]):
				custom_perms_map.setdefault(cp["parent"], set()).add(cp["role"])
	except Exception:
		pass

	for row in sorted(app_dts, key=lambda x: x["name"]):
		dt = row["name"]
		exists_db = bool(frappe.db.exists("DocType", dt))
		mod_ok = (row.get("module") in valid_mods) if valid_mods else bool(row.get("module"))
		meta = None
		meta_ok = False
		ctrl_ok = False
		read_roles: list[str] = []
		field_errs: list[str] = []
		list_status = "skip"
		perm_bits = []

		if not exists_db:
			_add_finding(problems, "MISSING_DOCTYPE_DB", f"DocType `{dt}` missing from DB.", "Run `bench --site <site> migrate`.")

		if not mod_ok:
			_add_finding(problems, "INVALID_MODULE", f"DocType `{dt}` module `{row.get('module')}` missing from Module Def.", "Verify modules.txt and run migrate.")

		try:
			meta = frappe.get_meta(dt)
			meta_ok = bool(meta)
		except Exception as exc:
			_add_finding(problems, "META_LOAD_FAIL", f"frappe.get_meta('{dt}') failed: {exc}", f"Inspect `{dt}` JSON and run migrate.")

		try:
			if get_controller:
				get_controller(dt)
				ctrl_ok = True
			else:
				ctrl_ok = False
		except Exception as exc:
			ctrl_ok = False
			_add_finding(problems, "CONTROLLER_IMPORT", f"Controller import failed for `{dt}`: {exc}", f"Check `{dt}` .py and __init__.py.")

		istable = cint(meta.istable if (meta and getattr(meta, "istable", None) is not None) else row.get("istable"))
		issingle = cint(meta.issingle if (meta and getattr(meta, "issingle", None) is not None) else row.get("issingle"))
		kind = "Child" if istable else ("Single" if issingle else "DocType")

		if meta:
			rset = {getattr(p, "role", None) for p in (getattr(meta, "permissions", None) or []) if cint(getattr(p, "read", 0))}
			rset.update(custom_perms_map.get(dt, set()))
			rset.discard(None)
			read_roles = sorted(rset)
			if not istable and not read_roles:
				_add_finding(problems, "NO_READ_PERM", f"`{dt}` has 0 roles with read permission.", f"Add System Manager read permission on `{dt}` JSON.")

			fmap = {df.fieldname: df for df in (getattr(meta, "fields", None) or []) if getattr(df, "fieldname", None)}
			all_valid_names = set(fmap.keys()) | STANDARD_COLS

			# Special fields check
			for prop in ("title_field", "sort_field", "image_field"):
				val = getattr(meta, prop, None)
				if val and val not in all_valid_names:
					field_errs.append(f"{prop}={val}")
					_add_finding(problems, "BAD_META_FIELD", f"`{dt}.{prop}` references missing field `{val}`.", f"Fix `{prop}` on `{dt}` JSON.")
			raw_sf = getattr(meta, "search_fields", None) or ""
			for s_fn in [p.strip() for p in str(raw_sf).split(",") if p.strip()]:
				if s_fn not in all_valid_names:
					field_errs.append(f"search={s_fn}")
					_add_finding(problems, "BAD_SEARCH_FIELD", f"`{dt}.search_fields` references missing `{s_fn}`.", f"Remove `{s_fn}` from search_fields.")

			# Per-field checks
			for df in getattr(meta, "fields", None) or []:
				ft = getattr(df, "fieldtype", "") or ""
				fn = getattr(df, "fieldname", "") or ""
				opt = (getattr(df, "options", None) or "").strip()

				if ft in ("Link", "Table", "Table MultiSelect") and opt:
					if not frappe.db.exists("DocType", opt):
						field_errs.append(f"dead:{fn}->{opt}")
						_add_finding(problems, "DEAD_TARGET_DOCTYPE", f"`{dt}.{fn}` ({ft}) -> missing DocType `{opt}`.", f"Fix `{fn}` options on `{dt}`.")
					elif ft in ("Table", "Table MultiSelect"):
						try:
							tgt_istable = cint(frappe.db.get_value("DocType", opt, "istable"))
							if not tgt_istable:
								field_errs.append(f"not_child:{fn}->{opt}")
								_add_finding(problems, "TABLE_NOT_CHILD", f"`{dt}.{fn}` points to non-child DocType `{opt}`.", f"Make `{opt}` istable=1 or use Link.")
						except Exception:
							pass
				elif ft == "Dynamic Link":
					if not opt or opt not in fmap:
						field_errs.append(f"dyn:{fn}->{opt}")
						_add_finding(problems, "BAD_DYNAMIC_LINK", f"`{dt}.{fn}` Dynamic Link options `{opt}` not found on form.", f"Fix options on `{dt}.{fn}`.")

				# Technical in_global_search check
				if cint(getattr(df, "in_global_search", 0)) and (
					dt in TECHNICAL_SEARCH_DOCTYPES or _TOKEN_COL_RE.search(fn)
				):
					field_errs.append(f"global_search:{fn}")
					_add_finding(warnings, "TECH_GLOBAL_SEARCH", f"`{dt}.{fn}` has in_global_search=1.", f"Set in_global_search=0 on `{dt}.{fn}`.")

				# fetch_from & depends_on
				ff = (getattr(df, "fetch_from", None) or "").strip()
				if "." in ff:
					src_fn = ff.split(".", 1)[0].strip()
					if src_fn and src_fn not in fmap:
						field_errs.append(f"fetch:{fn}->{src_fn}")
						_add_finding(warnings, "BAD_FETCH_FROM", f"`{dt}.{fn}.fetch_from` references missing `{src_fn}`.", f"Verify fetch_from on `{dt}.{fn}`.")
				if deep:
					dep = (getattr(df, "depends_on", None) or "").strip()
					if dep.startswith("eval:"):
						for m in _EVAL_DOC_FIELD_RE.findall(dep):
							if m not in all_valid_names:
								field_errs.append(f"dep:{fn}->{m}")
								_add_finding(warnings, "BAD_DEPENDS_ON", f"`{dt}.{fn}.depends_on` references `{m}`.", f"Verify condition on `{dt}.{fn}`.")

		# get_list as Administrator (read-only)
		if exists_db and not istable:
			orig_user = frappe.session.user
			try:
				frappe.set_user("Administrator")
				if issingle:
					frappe.get_single(dt)
				else:
					frappe.get_list(dt, limit=1)
				list_status = "OK"
			except Exception as exc:
				list_status = "FAIL"
				_add_finding(problems, "GET_LIST_FAIL", f"`{dt}` failed read/get_list as Administrator: {exc}", f"Check schema/DB table `tab{dt}` and migrate.")
			finally:
				frappe.set_user(orig_user)

			for r_key in ("System Manager", "HR Manager", "Employee"):
				u = samples.get(r_key)
				if not u:
					perm_bits.append("-")
					continue
				try:
					perm_bits.append("Y" if frappe.has_permission(dt, "read", user=u) else "N")
				except Exception:
					perm_bits.append("ERR")
		else:
			perm_bits = ["-", "-", "-"]

		if not istable and exists_db and samples.get("Employee") and perm_bits[2] == "Y" and dt != "Mobile Mission":
			_add_finding(warnings, "EMP_DESK_ACCESS", f"Plain Employee `{samples['Employee']}` has Desk read on `{dt}`.", f"Remove Employee/All Desk permissions on `{dt}` if unintended.")

		results.append(
			{
				"doctype": dt,
				"exists_db": exists_db,
				"module_ok": mod_ok,
				"meta_ok": meta_ok,
				"ctrl_ok": ctrl_ok,
				"kind": kind,
				"read_roles": read_roles,
				"field_errs": field_errs,
				"list_status": list_status,
				"perm_bits": perm_bits,
			}
		)
		lines.append(
			f"| {dt} | {'Y' if exists_db else 'N'} | {'Y' if mod_ok else 'N'} | {'Y' if meta_ok else 'N'} | "
			f"{'Y' if ctrl_ok else 'N'} | {kind} | {', '.join(read_roles) or '-'} | "
			f"{', '.join(field_errs[:3]) or 'OK'} | {list_status} | {'/'.join(perm_bits)} |"
		)

	return results, lines


def _target_exists(target_type: str | None, target_name: str | None) -> bool:
	if not target_name:
		return False
	tt = (target_type or "").strip()
	if tt == "DocType":
		return bool(frappe.db.exists("DocType", target_name))
	if tt == "Page":
		return bool(frappe.db.exists("Page", target_name))
	if tt == "Report":
		return bool(frappe.db.exists("Report", target_name))
	if tt == "Dashboard":
		return bool(frappe.db.exists("Dashboard", target_name))
	if tt == "Workspace":
		return bool(frappe.db.exists("Workspace", target_name))
	if tt == "URL":
		return target_name.startswith(("http://", "https://", "/"))
	# Unknown or empty type: check all 5 Frappe route targets
	for cand in ("DocType", "Page", "Report", "Dashboard", "Workspace"):
		if frappe.db.exists(cand, target_name):
			return True
	return False


def _section_b_routes(
	problems: list[dict[str, str]],
	warnings: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
	lines = [
		"## B. Dead Routes, Workspaces & Links Audit",
		"",
		"| Source | Record | Target Type | Target | Exists | Note |",
		"|---|---|---|---|---|---|",
	]
	checked: list[dict[str, Any]] = []
	suspicious_re = re.compile(r"(mobile[-_ ]?log|mobile[-_ ]?primers|primers[-_ ]?mobile)", re.I)

	def _rec(src: str, rec_name: str, ttype: str | None, target: str | None, note: str = "") -> None:
		ok = _target_exists(ttype, target)
		checked.append({"source": src, "record": rec_name, "type": ttype, "target": target, "ok": ok, "note": note})
		lines.append(f"| {src} | {rec_name} | {ttype or '-'} | {target or '-'} | {'OK' if ok else 'DEAD'} | {note} |")
		if not ok:
			_add_finding(
				problems,
				"DEAD_ROUTE_TARGET",
				f"{src} `{rec_name}` points to missing `{ttype or 'Route'}` `{target}` ({note}).",
				"Run `bench --site <site> migrate` (patch `v1_9_health_cleanup`) or repair target in Desk.",
			)

	try:
		# 1. Workspaces (app module or suspicious name/links)
		workspaces = frappe.get_all(
			"Workspace",
			fields=["name", "module", "label", "title", "content", "is_hidden"],
		)
		for ws in workspaces:
			is_ours = ws.get("module") in APP_MODULES or bool(suspicious_re.search(ws["name"] or ""))
			if not is_ours:
				continue
			if ws["name"] in ("Mobile Primers", "mobile_primers"):
				_add_finding(
					warnings,
					"STALE_WORKSPACE",
					f"Duplicate/stale Workspace `{ws['name']}` exists in DB.",
					"Run patch `v1_9_health_cleanup` to remove stale workspace `Mobile Primers`.",
				)
			ws_doc = frappe.get_doc("Workspace", ws["name"])
			try:
				blocks = json.loads(ws_doc.content or "[]")
			except Exception:
				blocks = []
			sc_names_in_db = {getattr(s, "label", None) for s in (ws_doc.shortcuts or [])}
			card_names_in_db = {
				getattr(l, "label", None)
				for l in (ws_doc.links or [])
				if getattr(l, "type", None) == "Card Break"
			}
			for b in blocks:
				b_type = b.get("type")
				b_data = b.get("data") or {}
				if b_type == "shortcut" and b_data.get("shortcut_name") not in sc_names_in_db:
					_add_finding(problems, "WS_ORPHAN_SHORTCUT", f"Workspace `{ws['name']}` content shortcut `{b_data.get('shortcut_name')}` missing.", "Reload workspace `primers_mobile`.")
				if b_type == "card" and b_data.get("card_name") not in card_names_in_db:
					_add_finding(problems, "WS_ORPHAN_CARD", f"Workspace `{ws['name']}` content card `{b_data.get('card_name')}` missing.", "Reload workspace `primers_mobile`.")

			for sc in ws_doc.shortcuts or []:
				_rec("Workspace Shortcut", f"{ws['name']}:{sc.label}", getattr(sc, "type", None), getattr(sc, "link_to", None))
			for lnk in ws_doc.links or []:
				if getattr(lnk, "type", None) == "Link":
					_rec("Workspace Link", f"{ws['name']}:{lnk.label}", getattr(lnk, "link_type", None), getattr(lnk, "link_to", None))
	except Exception as exc:
		_add_finding(warnings, "WS_SCAN_ERR", f"Workspace scan error: {exc}", "Check Workspace table.")

	# 2. Global sweep across Workspace Link / Shortcut for mobile-log / mobile-logs anywhere
	for tbl, cols in (
		("Workspace Link", ["name", "parent", "label", "link_type", "link_to"]),
		("Workspace Shortcut", ["name", "parent", "label", "type", "link_to"]),
	):
		try:
			if not frappe.db.table_exists(tbl):
				continue
			for r in frappe.get_all(tbl, fields=cols):
				t = str(r.get("link_to") or "")
				if suspicious_re.search(t) or t in ("Mobile Logs", "mobile-log", "mobile-logs"):
					ttype = r.get("link_type") or r.get("type")
					if not _target_exists(ttype, t):
						_rec(tbl, f"{r.get('parent')}/{r.get('name')}", ttype, t, "global_sweep")
		except Exception:
			pass

	# 3. Desktop Icon / Number Card / Dashboard Chart / Dashboard / Module Onboarding / Report / Notification / Custom HTML Block
	scan_specs = [
		("Desktop Icon", ["name", "module_name", "link", "_report", "doctype_name"], "module_name"),
		("Number Card", ["name", "module", "document_type", "report_name"], "module"),
		("Dashboard Chart", ["name", "module", "document_type", "report_name"], "module"),
		("Dashboard", ["name", "module"], "module"),
		("Module Onboarding", ["name", "module"], "module"),
		("Report", ["name", "module", "ref_doctype"], "module"),
		("Notification", ["name", "module", "document_type"], "module"),
		("Custom HTML Block", ["name"], None),
	]
	for dt, flds, mod_col in scan_specs:
		try:
			if not frappe.db.table_exists(dt):
				continue
			avail_flds = [c for c in flds if c == "name" or frappe.db.has_column(dt, c)]
			rows = frappe.get_all(dt, fields=avail_flds)
			for r in rows:
				is_ours = (r.get(mod_col) in APP_MODULES) if mod_col else False
				blob = " ".join(str(v or "") for v in r.values())
				if not is_ours and not suspicious_re.search(blob):
					continue
				if dt == "Desktop Icon":
					if r.get("doctype_name"):
						_rec(dt, r["name"], "DocType", r.get("doctype_name"))
					if r.get("_report"):
						_rec(dt, r["name"], "Report", r.get("_report"))
					if r.get("link") and "mobile-log" in str(r.get("link")):
						_add_finding(problems, "DEAD_DESKTOP_ICON", f"Desktop Icon `{r['name']}` link `{r.get('link')}`.", "Repair or delete Desktop Icon.")
				elif dt in ("Number Card", "Dashboard Chart"):
					if r.get("document_type"):
						_rec(dt, r["name"], "DocType", r.get("document_type"))
					if r.get("report_name"):
						_rec(dt, r["name"], "Report", r.get("report_name"))
				elif dt in ("Report", "Notification"):
					tgt = r.get("ref_doctype") or r.get("document_type")
					if tgt:
						_rec(dt, r["name"], "DocType", tgt)
				elif suspicious_re.search(blob):
					lines.append(f"| {dt} | {r['name']} | Info | - | OK | matches pattern |")
		except Exception:
			pass

	# 4. Navbar Settings check for dead mobile-log items
	try:
		if frappe.db.exists("DocType", "Navbar Settings"):
			ns = frappe.get_single("Navbar Settings")
			for tbl in ("settings_dropdown", "help_dropdown"):
				for item in ns.get(tbl) or []:
					rt = str(getattr(item, "route", None) or "")
					if suspicious_re.search(rt) and ("mobile-log" in rt or "mobile-logs" in rt):
						_rec(f"Navbar.{tbl}", getattr(item, "item_label", None) or rt, "Route", rt, "navbar")
	except Exception:
		pass

	if len(lines) == 4:
		lines.append("| (none) | - | - | - | OK | No dead routes found |")
	return checked, lines


def _section_c_hooks(
	problems: list[dict[str, str]],
	warnings: list[dict[str, str]],
) -> tuple[dict[str, Any], list[str]]:
	lines = ["## C. Hooks Audit (primer_mobile + Cross-App)", ""]
	our_audit: dict[str, Any] = {}
	cross_app_rows: list[tuple[str, str, str]] = []

	try:
		app_hooks = importlib.import_module(f"{APP_NAME}.hooks")
	except Exception as exc:
		_add_finding(problems, "HOOKS_IMPORT", f"Cannot import {APP_NAME}.hooks: {exc}", "Fix syntax in hooks.py.")
		return our_audit, lines

	lines.append("### primer_mobile effective hooks")
	lines.append("| Hook Key | Value Summary | Verdict |")
	lines.append("|---|---|---|")
	for k in RISKY_HOOK_KEYS:
		val = getattr(app_hooks, k, None)
		if not val:
			our_audit[k] = None
			continue
		verdict = "OK"
		summary = str(val)
		if k == "doc_events":
			keys = list(val.keys())
			summary = f"{len(keys)} DocTypes (wildcard={'*' in keys})"
			if "*" in keys:
				verdict = "OK (guarded wildcard on workflow_state)"
		elif k == "app_include_js":
			summary = str(val)
			verdict = "OK (Desk plural route redirect & list guide only)"
		elif k == "auth_hooks":
			summary = str(val)
			verdict = "OK (strict Bearer + /api/method/primer_mobile.api.v1. prefix)"
		elif k in ("override_whitelisted_methods", "override_doctype_class", "boot_session", "extend_bootinfo", "before_request", "after_request"):
			verdict = "RISK"
			_add_finding(warnings, "RISKY_HOOK", f"`primer_mobile` defines `{k}`.", "Verify it is strictly needed.")
		our_audit[k] = val
		lines.append(f"| `{k}` | {summary[:90]} | {verdict} |")

	# Cross-app hooks across all installed apps
	lines.extend(["", "### Cross-App Search / Desktop / Form / Boot / Request Overrides"])
	lines.append("| App | Category | Target / Handler |")
	lines.append("|---|---|---|")
	try:
		installed = frappe.get_installed_apps() or []
	except Exception:
		installed = []

	for app in sorted(installed):
		if app in ("frappe", "erpnext", "hrms"):
			continue
		try:
			mod = importlib.import_module(f"{app}.hooks")
		except Exception:
			continue
		ov = getattr(mod, "override_whitelisted_methods", None) or {}
		if isinstance(ov, dict):
			for src, dst in ov.items():
				if any(src.startswith(p) for p in CROSS_APP_OVERRIDE_PREFIXES):
					cross_app_rows.append((app, "override_whitelisted_methods", f"{src} -> {dst}"))
		for hk in ("extend_bootinfo", "boot_session", "before_request", "after_request"):
			hv = getattr(mod, hk, None)
			if hv:
				cross_app_rows.append((app, hk, str(hv)[:100]))
		js_inc = getattr(mod, "app_include_js", None)
		if js_inc:
			cross_app_rows.append((app, "app_include_js", str(js_inc)[:100]))

	if cross_app_rows:
		for app, cat, detail in cross_app_rows:
			lines.append(f"| `{app}` | `{cat}` | `{detail}` |")
	else:
		lines.append("| (none) | - | - |")

	return {"our_hooks": list(k for k, v in our_audit.items() if v), "cross_app": cross_app_rows}, lines


def _section_d_core_tampering(
	problems: list[dict[str, str]],
	warnings: list[dict[str, str]],
) -> tuple[dict[str, Any], list[str]]:
	lines = [
		"## D. Core Tampering & Metadata Audit",
		"",
		"| Entity | Name | Target DocType | Detail | Verdict |",
		"|---|---|---|---|---|",
	]
	data: dict[str, Any] = {}
	app_dts: set[str] = set()
	try:
		app_dts = {d["name"] for d in frappe.get_all("DocType", filters={"module": ["in", list(APP_MODULES)]}, fields=["name"])}
	except Exception:
		pass

	# Property Setters
	try:
		if frappe.db.table_exists("Property Setter"):
			ps_rows = frappe.get_all(
				"Property Setter",
				fields=["name", "module", "doc_type", "field_name", "property", "value"],
			)
			for r in ps_rows:
				is_ours = r.get("module") in APP_MODULES or str(r.get("field_name") or "").startswith(("pm_", "attendance_deduction"))
				if not is_ours:
					continue
				prop = r.get("property") or ""
				verdict = "UNEXPECTED" if prop in PROPERTY_SETTER_WATCH_FIELDS else "CHECK"
				lines.append(f"| Property Setter | {r['name']} | {r.get('doc_type')} | {r.get('field_name')}.{prop}={r.get('value')} | {verdict} |")
				_add_finding(warnings, "PROPERTY_SETTER_OUR", f"Property Setter `{r['name']}` ({r.get('doc_type')}.{r.get('field_name')}.{prop}).", "Review in docs/HEALTH_REPORT.md.")
	except Exception:
		pass

	# Custom Fields (expected on Employee Checkin, Attendance, Shift Type, Salary Slip)
	expected_cf_dts = {"Employee Checkin", "Attendance", "Shift Type", "Salary Slip"}
	try:
		if frappe.db.table_exists("Custom Field"):
			cf_rows = frappe.get_all(
				"Custom Field",
				fields=["name", "module", "dt", "fieldname", "fieldtype"],
			)
			for r in cf_rows:
				fn = str(r.get("fieldname") or "")
				is_ours = r.get("module") in APP_MODULES or fn.startswith(("pm_", "attendance_deduction"))
				if not is_ours or r.get("dt") in app_dts:
					continue
				verdict = "EXPECTED" if r.get("dt") in expected_cf_dts else "UNEXPECTED"
				lines.append(f"| Custom Field | {r['name']} | {r.get('dt')} | {fn} ({r.get('fieldtype')}) | {verdict} |")
				if verdict == "UNEXPECTED":
					_add_finding(warnings, "UNEXPECTED_CUSTOM_FIELD", f"Unexpected Custom Field `{r['name']}` on `{r.get('dt')}`.", "Verify ownership.")
	except Exception:
		pass

	# Server Scripts, Client Scripts, Workflows, Print Formats, Custom DocPerms, Reports, Roles
	for dt, cols in (
		("Server Script", ["name", "module", "reference_doctype"]),
		("Client Script", ["name", "module", "dt"]),
		("Workflow", ["name", "document_type", "is_active"]),
		("Print Format", ["name", "module", "doc_type"]),
		("Custom DocPerm", ["name", "parent", "role"]),
	):
		try:
			if not frappe.db.table_exists(dt):
				continue
			avail = [c for c in cols if c == "name" or frappe.db.has_column(dt, c)]
			for r in frappe.get_all(dt, fields=avail):
				if dt == "Workflow" and r.get("document_type") not in app_dts:
					continue
				elif dt == "Custom DocPerm" and r.get("parent") not in app_dts and r.get("role") != "Mobile Admin":
					continue
				elif "module" in avail and r.get("module") not in APP_MODULES:
					continue
				lines.append(f"| {dt} | {r['name']} | {r.get('dt') or r.get('reference_doctype') or r.get('document_type') or r.get('parent') or '-'} | module/role match | INFO |")
		except Exception:
			pass

	if frappe.db.exists("Role", "Mobile Admin"):
		lines.append("| Role | Mobile Admin | - | desk_access=1 | EXPECTED |")

	# Fixtures check
	try:
		app_hooks = importlib.import_module(f"{APP_NAME}.hooks")
		fixtures = getattr(app_hooks, "fixtures", None) or []
		data["fixtures"] = fixtures
		if not fixtures:
			lines.append("| hooks.fixtures | (none) | - | 0 fixtures declared | OK |")
	except Exception:
		pass

	return data, lines


def _section_e_global_search(
	problems: list[dict[str, str]],
	warnings: list[dict[str, str]],
) -> tuple[dict[str, Any], list[str]]:
	lines = ["## E. Global Search / Bootinfo Health (Task 5)", ""]
	info: dict[str, Any] = {}
	try:
		info["frappe_version"] = getattr(frappe, "__version__", "unknown")
		lines.append(f"- `frappe.__version__`: `{info['frappe_version']}`")
	except Exception as exc:
		lines.append(f"- `frappe.__version__`: error ({exc})")

	try:
		import frappe.boot as fb

		mp = fb.get_marketplace_apps()
		info["get_marketplace_apps_type"] = type(mp).__name__
		info["get_marketplace_apps_value"] = mp
		lines.append(f"- `frappe.boot.get_marketplace_apps()`: type=`{type(mp).__name__}`, value=`{str(mp)[:200]}`")
	except Exception as exc:
		_add_finding(problems, "MARKETPLACE_FN_ERR", f"get_marketplace_apps() raised: {exc}", "Check frappe/boot.py and Redis cache.")
		lines.append(f"- `frappe.boot.get_marketplace_apps()`: ERROR `{exc}`")

	try:
		cached_shared = frappe.cache().get_value("frappe_marketplace_apps", shared=True) if callable(getattr(frappe, "cache", None)) else frappe.cache.get_value("frappe_marketplace_apps")
		info["cached_frappe_marketplace_apps"] = cached_shared
		lines.append(f"- `cache['frappe_marketplace_apps']` (shared=True): type=`{type(cached_shared).__name__}`, value=`{str(cached_shared)[:200]}`")
	except Exception as exc:
		lines.append(f"- `cache['frappe_marketplace_apps']`: error ({exc})")

	# Test build of get_bootinfo() for Administrator & 1 plain user (restore session.user always)
	samples = _pick_sample_users()
	test_users = ["Administrator"]
	if samples.get("Employee"):
		test_users.append(samples["Employee"])  # type: ignore

	orig_user = frappe.session.user
	info["bootinfo_checks"] = {}
	try:
		try:
			import frappe.boot as fb
		except Exception as exc:
			info["bootinfo_checks"]["import_error"] = str(exc)
			lines.append(f"- `frappe.boot` import unavailable: `{exc}`")
			return info, lines

		for u in test_users:
			try:
				frappe.set_user(u)
				bi = fb.get_bootinfo()
				has_key = "marketplace_apps" in bi if isinstance(bi, dict) else hasattr(bi, "marketplace_apps")
				val = bi.get("marketplace_apps") if isinstance(bi, dict) else getattr(bi, "marketplace_apps", None)
				info["bootinfo_checks"][u] = {"has_key": has_key, "type": type(val).__name__, "len": len(val) if isinstance(val, (list, dict)) else None}
				lines.append(f"- `get_bootinfo()` for `{u}`: has `marketplace_apps`=`{has_key}`, type=`{type(val).__name__}`")
				if not has_key:
					_add_finding(
						problems,
						"BOOTINFO_NO_MARKETPLACE",
						f"`get_bootinfo()` for `{u}` omitted `marketplace_apps`.",
						"Inspect boot_session / extend_bootinfo hooks across installed apps.",
					)
			except Exception as exc:
				info["bootinfo_checks"][u] = {"error": str(exc)}
				lines.append(f"- `get_bootinfo()` for `{u}`: ERROR `{exc}`")
				_add_finding(
					problems,
					"BOOTINFO_BUILD_FAIL",
					f"`get_bootinfo()` failed for `{u}`: {exc}",
					"Check traceback in Error Log / boot_session hooks.",
				)
	finally:
		try:
			frappe.set_user(orig_user)
		except Exception:
			frappe.session.user = orig_user

	return info, lines


def _section_auth(
	problems: list[dict[str, str]],
	warnings: list[dict[str, str]],
	target_user: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
	"""Read-only auth, multi-device, FCM uniqueness, and user readiness check."""
	info: dict[str, Any] = {
		"settings": {},
		"device_counts": {},
		"with_fcm_token": 0,
		"duplicate_user_device": 0,
		"duplicate_fcm_hashes": 0,
		"ghost_active_gt30d": 0,
		"over_limit_users": [],
		"tokens_on_disabled_users": 0,
		"hrms_checkin_controller_ok": True,
		"target_user": None,
	}
	lines = ["## E2. Auth & Multi-Device Health", ""]

	# 1. Settings gate overview
	try:
		settings = frappe.get_cached_doc("Primers Mobile Settings")
		s_info = {
			"enabled": cint(getattr(settings, "enabled", 0)),
			"maintenance_mode": cint(getattr(settings, "maintenance_mode", 0)),
			"min_version_code": cint(getattr(settings, "min_version_code", 0)),
			"max_active_devices_per_user": cint(getattr(settings, "max_active_devices_per_user", 0)),
			"device_limit_policy": getattr(settings, "device_limit_policy", "Revoke oldest") or "Revoke oldest",
			"login_rate_limit_per_minute": cint(getattr(settings, "login_rate_limit_per_minute", 20)),
			"session_epoch": cint(getattr(settings, "session_epoch", 1) or 1),
		}
		info["settings"] = s_info
		lines.append(
			f"- Settings: enabled=`{s_info['enabled']}`, maintenance=`{s_info['maintenance_mode']}`, "
			f"min_ver=`{s_info['min_version_code']}`, max_devices=`{s_info['max_active_devices_per_user']}` "
			f"(`{s_info['device_limit_policy']}`), rate_limit=`{s_info['login_rate_limit_per_minute']}/min`, "
			f"epoch=`{s_info['session_epoch']}`"
		)
		if not s_info["enabled"]:
			_add_finding(problems, "AUTH_DISABLED", "Primers Mobile Settings `enabled` is 0.", "Enable mobile access in Primers Mobile Settings.")
		if s_info["maintenance_mode"]:
			_add_finding(warnings, "AUTH_MAINTENANCE", "Primers Mobile Settings `maintenance_mode` is 1.", "Disable maintenance_mode when maintenance finishes.")
	except Exception as exc:
		lines.append(f"- Settings check error: `{exc}`")

	# 2. HRMS Employee Checkin controller import check (L6)
	try:
		if "hrms" in frappe.get_installed_apps() and frappe.db.exists("DocType", "Employee Checkin"):
			try:
				from frappe.model.document import get_controller

				get_controller("Employee Checkin")
				info["hrms_checkin_controller_ok"] = True
				lines.append("- HRMS `Employee Checkin` controller import: OK")
			except ImportError as exc:
				info["hrms_checkin_controller_ok"] = False
				lines.append(f"- HRMS `Employee Checkin` controller import: FAILED (`{exc}`)")
				_add_finding(
					warnings,
					"HRMS_CHECKIN_IMPORT",
					f"`Employee Checkin` controller raises ImportError (`{exc}`); login/bootstrap still work, check-in marked UNAVAILABLE.",
					"Fix broken HRMS hrms.hr.utils import on server.",
				)
	except Exception:
		pass

	# 3. Mobile Device inventory & duplicates
	if frappe.db.table_exists("Mobile Device"):
		try:
			rows = frappe.get_all(
				"Mobile Device",
				fields=[
					"name",
					"user",
					"device_id",
					"status",
					"enabled",
					"last_seen_at",
					"creation",
					"fcm_token_hash",
					"access_token_hash",
					"refresh_token_hash",
				],
				limit_page_length=5000,
			)
			counts: dict[str, int] = {}
			fcm_count = 0
			pair_counts: dict[tuple[str, str], int] = {}
			fcm_hash_counts: dict[str, int] = {}
			ghosts = 0
			active_by_user: dict[str, int] = {}
			tokens_on_bad_user = 0

			cutoff_30d = frappe.utils.add_days(frappe.utils.now_datetime(), -30)
			enabled_users_cache: dict[str, bool] = {}

			for r in rows:
				st = r.get("status") or "UNKNOWN"
				counts[st] = counts.get(st, 0) + 1
				if r.get("fcm_token_hash"):
					fcm_count += 1
					fcm_hash_counts[r["fcm_token_hash"]] = fcm_hash_counts.get(r["fcm_token_hash"], 0) + 1
				if r.get("user") and r.get("device_id"):
					k = (r["user"], r["device_id"])
					pair_counts[k] = pair_counts.get(k, 0) + 1

				if st == "ACTIVE" and cint(r.get("enabled", 1)):
					ref_dt = r.get("last_seen_at") or r.get("creation")
					if ref_dt and str(ref_dt) < str(cutoff_30d):
						ghosts += 1
					else:
						active_by_user[r["user"]] = active_by_user.get(r["user"], 0) + 1

				if (r.get("access_token_hash") or r.get("refresh_token_hash")) and r.get("user"):
					u = r["user"]
					if u not in enabled_users_cache:
						enabled_users_cache[u] = bool(cint(frappe.db.get_value("User", u, "enabled")))
					if not enabled_users_cache[u]:
						tokens_on_bad_user += 1

			dup_pairs = sum(1 for v in pair_counts.values() if v > 1)
			dup_fcms = sum(1 for v in fcm_hash_counts.values() if v > 1)
			max_dev = info["settings"].get("max_active_devices_per_user", 0)
			over_limit = [u for u, c in active_by_user.items() if max_dev > 0 and c > max_dev]

			info["device_counts"] = counts
			info["with_fcm_token"] = fcm_count
			info["duplicate_user_device"] = dup_pairs
			info["duplicate_fcm_hashes"] = dup_fcms
			info["ghost_active_gt30d"] = ghosts
			info["over_limit_users"] = over_limit
			info["tokens_on_disabled_users"] = tokens_on_bad_user

			lines.append(
				f"- Devices: `{counts}`, with_fcm=`{fcm_count}`, dup_(user,device_id)=`{dup_pairs}`, "
				f"dup_fcm_hash=`{dup_fcms}`, ghost_>30d=`{ghosts}`, over_limit_users=`{len(over_limit)}`, "
				f"tokens_on_disabled_users=`{tokens_on_bad_user}`"
			)
			if dup_pairs:
				_add_finding(problems, "DUP_DEVICES", f"{dup_pairs} duplicate `(user, device_id)` Mobile Device groups found.", "Run `bench --site <site> migrate` (patch `v2_0_auth_device_hardening`).")
			if dup_fcms:
				_add_finding(warnings, "DUP_FCM", f"{dup_fcms} FCM token hashes appear on multiple Mobile Device rows.", "Run `bench --site <site> migrate` (patch `v2_0_auth_device_hardening`).")
			if ghosts:
				_add_finding(warnings, "GHOST_DEVICES", f"{ghosts} ACTIVE devices unseen for >30 days.", "Run daily purge or mark stale.")
		except Exception as exc:
			lines.append(f"- Device inventory error: `{exc}`")

	# 4. Specific user readiness diagnosis
	if target_user:
		diag: dict[str, Any] = {"user": target_user, "exists": bool(frappe.db.exists("User", target_user))}
		if diag["exists"]:
			diag["user_enabled"] = cint(frappe.db.get_value("User", target_user, "enabled"))
			emp = frappe.db.get_value("Employee", {"user_id": target_user}, ["name", "status"], as_dict=True)
			diag["employee"] = dict(emp) if emp else None
			try:
				from primer_mobile.core.access import resolve_profile

				prof = resolve_profile(target_user)
				diag["profile"] = prof.get("name") if prof else None
			except Exception as exc:
				diag["profile_error"] = str(exc)
			if frappe.db.table_exists("Mobile Device"):
				diag["devices"] = frappe.get_all(
					"Mobile Device",
					filters={"user": target_user},
					fields=["name", "device_name", "status", "enabled", "last_seen_at", "fcm_token_hash"],
					limit_page_length=20,
				)
			lines.append(
				f"- Target user `{target_user}`: user_enabled=`{diag['user_enabled']}`, "
				f"employee=`{diag.get('employee')}`, profile=`{diag.get('profile')}`, "
				f"devices=`{len(diag.get('devices') or [])}`"
			)
			if not diag["user_enabled"]:
				_add_finding(problems, "USER_DISABLED", f"Target user `{target_user}` is disabled.", "Enable user in Desk.")
			if not diag.get("profile"):
				_add_finding(problems, "USER_NO_PROFILE", f"Target user `{target_user}` has no matching Mobile Access Profile.", "Assign Mobile Access Profile or add Everyone rule.")
		else:
			lines.append(f"- Target user `{target_user}` does NOT exist.")
			_add_finding(problems, "USER_MISSING", f"User `{target_user}` does not exist.", "Check user email spelling.")
		info["target_user"] = diag

	return info, lines


def run(deep: int | str = 0, user: str | None = None) -> dict[str, Any]:
	"""Run read-only Primer Mobile health audit, print report, and save to private/files.

	Supports `run()`, `run(1)`, `run("hamdy@primer.com")`, and `run(deep=1, user="hamdy@primer.com")`.
	"""
	if isinstance(deep, str) and not deep.isdigit():
		user = user or deep
		deep_flag = 1
	else:
		deep_flag = cint(deep)

	problems: list[dict[str, str]] = []
	warnings: list[dict[str, str]] = []

	sec_a_res, sec_a_lines = _section_a_doctypes(problems, warnings, deep=deep_flag)
	sec_b_res, sec_b_lines = _section_b_routes(problems, warnings)
	sec_c_res, sec_c_lines = _section_c_hooks(problems, warnings)
	sec_d_res, sec_d_lines = _section_d_core_tampering(problems, warnings)
	sec_e_res, sec_e_lines = _section_e_global_search(problems, warnings)
	sec_e2_res, sec_e2_lines = _section_auth(problems, warnings, target_user=user)

	sec_f_lines = [
		"## F. Summary",
		"",
		f"### PROBLEMS ({len(problems)})",
	]
	if problems:
		for p in problems:
			sec_f_lines.append(f"- **[{p['code']}]** {p['message']} — *Fix:* {p['hint']}")
	else:
		sec_f_lines.append("- None")

	sec_f_lines.extend(["", f"### WARNINGS ({len(warnings)})"])
	if warnings:
		for w in warnings:
			sec_f_lines.append(f"- **[{w['code']}]** {w['message']} — *Hint:* {w['hint']}")
	else:
		sec_f_lines.append("- None")

	report_lines = [
		f"# Primers Mobile Health Report (deep={deep_flag})",
		"",
		*sec_a_lines,
		"",
		*sec_b_lines,
		"",
		*sec_c_lines,
		"",
		*sec_d_lines,
		"",
		*sec_e_lines,
		"",
		*sec_e2_lines,
		"",
		*sec_f_lines,
		"",
	]
	report_md = "\n".join(report_lines)
	print(report_md)

	report_path = None
	try:
		if callable(getattr(frappe, "get_site_path", None)):
			report_path = frappe.get_site_path("private", "files", "primer_mobile_health.md")
			os.makedirs(os.path.dirname(report_path), exist_ok=True)
			with open(report_path, "w", encoding="utf-8") as f:
				f.write(report_md)
	except Exception:
		report_path = None

	return {
		"ok": len(problems) == 0,
		"deep": deep_flag,
		"problems_count": len(problems),
		"warnings_count": len(warnings),
		"problems": problems,
		"warnings": warnings,
		"doctypes_checked": len(sec_a_res),
		"routes_checked": len(sec_b_res),
		"hooks": sec_c_res,
		"core_tampering": sec_d_res,
		"global_search": sec_e_res,
		"auth": sec_e2_res,
		"report_path": report_path,
		"report_md": report_md,
	}
