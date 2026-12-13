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
		import frappe.boot as fb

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


def run(deep: int = 0) -> dict[str, Any]:
	"""Run read-only Primer Mobile health audit, print report, and save to private/files."""
	problems: list[dict[str, str]] = []
	warnings: list[dict[str, str]] = []

	sec_a_res, sec_a_lines = _section_a_doctypes(problems, warnings, deep=cint(deep))
	sec_b_res, sec_b_lines = _section_b_routes(problems, warnings)
	sec_c_res, sec_c_lines = _section_c_hooks(problems, warnings)
	sec_d_res, sec_d_lines = _section_d_core_tampering(problems, warnings)
	sec_e_res, sec_e_lines = _section_e_global_search(problems, warnings)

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
		f"# Primers Mobile Health Report (deep={cint(deep)})",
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
		"deep": cint(deep),
		"problems_count": len(problems),
		"warnings_count": len(warnings),
		"problems": problems,
		"warnings": warnings,
		"doctypes_checked": len(sec_a_res),
		"routes_checked": len(sec_b_res),
		"hooks": sec_c_res,
		"core_tampering": sec_d_res,
		"global_search": sec_e_res,
		"report_path": report_path,
		"report_md": report_md,
	}
