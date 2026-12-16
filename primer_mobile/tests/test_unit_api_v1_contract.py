"""Contract & static safety tests for ALL primer_mobile.api.v1 endpoints and Password fields."""

from __future__ import annotations

import ast
import glob
import importlib
import json
import os
import re
import sys
import types
import unittest

from primer_mobile.tests.test_unit_regression import _install_frappe_stub

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_V1_DIR = os.path.join(APP_DIR, "api", "v1")
DT_DIR = os.path.join(APP_DIR, "primer_mobile_app", "doctype")


def _discover_whitelisted_endpoints() -> list[tuple[str, str]]:
	"""Return sorted (module_name, function_name) for every @frappe.whitelist in api/v1."""
	endpoints: list[tuple[str, str]] = []
	for path in sorted(glob.glob(os.path.join(API_V1_DIR, "*.py"))):
		mod = os.path.splitext(os.path.basename(path))[0]
		if mod == "__init__":
			continue
		with open(path, encoding="utf-8") as fh:
			tree = ast.parse(fh.read(), filename=path)
		for node in tree.body:
			if isinstance(node, ast.FunctionDef):
				for dec in node.decorator_list:
					dec_src = ast.unparse(dec)
					if "whitelist" in dec_src:
						endpoints.append((mod, node.name))
						break
	return endpoints


class _StrictDoc:
	"""Frappe Document stand-in that intentionally omits non-Document methods such as set_password."""

	def __init__(self, data: dict):
		self.__dict__.update(data)
		self.doctype = data.get("doctype") or "Mobile Device"
		self.name = data.get("name") or f"DOC-{id(self)}"
		self.flags = types.SimpleNamespace(ignore_save_passwords=False, ignore_permissions=False)
		self.docstatus = int(data.get("docstatus", 0) or 0)
		self.enabled = int(data.get("enabled", 1) or 0)
		self.meta = types.SimpleNamespace(
			has_field=lambda fn: False,
			get=lambda *a, **kw: [],
			get_field=lambda fn: None,
			title_field="name",
		)

	def __getattr__(self, k):
		return self.__dict__.get(k)

	def get(self, k, default=None):
		return self.__dict__.get(k, default)

	def set(self, k, v):
		self.__dict__[k] = v

	def get_password(self, fieldname="password", raise_exception=True):
		pw_mod = sys.modules.get("frappe.utils.password")
		if pw_mod:
			return pw_mod.get_decrypted_password(
				self.doctype, self.name, fieldname, raise_exception=raise_exception
			)
		return None

	def insert(self, **kw):
		return self

	def save(self, **kw):
		return self

	def submit(self):
		self.docstatus = 1
		return self

	def cancel(self):
		self.docstatus = 2
		return self

	def reload(self):
		return self

	def as_dict(self):
		return {k: v for k, v in self.__dict__.items() if k not in ("flags", "meta")}

	def has_permission(self, ptype="read"):
		return True

	def check_permission(self, ptype="read"):
		return None

	def get_permlevel_access(self, ptype="read"):
		return [0]

	def is_permitted(self):
		return True


class TestApiV1ContractAndPasswordSafety(unittest.TestCase):
	"""Verify zero .set_password / raw Password writes and 100% api/v1 endpoint crash-freedom."""

	def setUp(self):
		_install_frappe_stub()
		self.frappe = sys.modules["frappe"]
		self._saved_frappe = {
			k: getattr(self.frappe, k, None)
			for k in (
				"session",
				"request",
				"local",
				"flags",
				"get_request_header",
				"set_user",
				"get_roles",
				"has_permission",
				"get_installed_apps",
				"cache",
				"get_cached_doc",
				"get_single",
				"get_meta",
				"get_all",
				"get_list",
				"get_doc",
				"new_doc",
				"delete_doc",
				"logger",
				"log_error",
				"only_for",
				"enqueue",
				"get_print",
				"as_json",
			)
		}
		self._saved_db = {
			k: getattr(self.frappe.db, k, None)
			for k in (
				"commit",
				"rollback",
				"table_exists",
				"has_column",
				"get_all",
				"get_value",
				"get_single_value",
				"set_value",
				"set_single_value",
				"get_default",
				"exists",
				"count",
				"sql",
			)
		}
		self._saved_mods = {
			m: sys.modules.get(m)
			for m in (
				"frappe.utils.password",
				"frappe.utils.synchronization",
				"frappe.utils.pdf",
				"frappe.core.doctype.file.file",
				"frappe.custom",
				"frappe.custom.doctype",
				"frappe.custom.doctype.custom_field",
				"frappe.custom.doctype.custom_field.custom_field",
				"frappe.model.workflow",
				"frappe.desk",
				"frappe.desk.query_report",
				"frappe.desk.doctype",
				"frappe.desk.doctype.number_card",
				"frappe.desk.doctype.number_card.number_card",
				"hrms",
				"hrms.hr",
				"hrms.hr.doctype",
				"hrms.hr.doctype.leave_application",
				"hrms.hr.doctype.leave_application.leave_application",
			)
		}
		import frappe.utils as fu

		self._saved_utils = {
			k: getattr(fu, k, None)
			for k in ("get_first_day", "get_last_day", "getdate", "flt", "get_url")
		}
		self._install_env()

	def tearDown(self):
		for k, v in self._saved_frappe.items():
			setattr(self.frappe, k, v)
		for k, v in self._saved_db.items():
			setattr(self.frappe.db, k, v)
		import frappe.utils as fu

		for k, v in self._saved_utils.items():
			if v is None:
				try:
					delattr(fu, k)
				except Exception:
					pass
			else:
				setattr(fu, k, v)
		for m, prev in self._saved_mods.items():
			if prev is None:
				sys.modules.pop(m, None)
			else:
				sys.modules[m] = prev

	def _install_env(self):
		frappe = self.frappe
		self.roles = ["Employee"]
		self.encrypted_pw: dict[tuple[str, str, str], str] = {}
		self.cache: dict[str, object] = {}
		self.devices = {
			"MDEV-TEST-1": {
				"doctype": "Mobile Device",
				"name": "MDEV-TEST-1",
				"user": "hamdy@primer.com",
				"employee": "HR-EMP-001",
				"device_id": "contract-dev-1",
				"device_name": "Xiaomi Contract",
				"enabled": 1,
				"status": "ACTIVE",
				"platform": "ANDROID",
				"fcm_token_hash": "",
				"access_token_hash": "tok-hash-1",
				"refresh_token_hash": "ref-hash-1",
				"session_epoch": 1,
				"last_seen_at": "2026-12-05 10:00:00",
			}
		}
		self.settings = frappe._dict(
			doctype="Primers Mobile Settings",
			name="Primers Mobile Settings",
			enabled=1,
			maintenance_mode=0,
			min_version_code=1,
			latest_version_code=1,
			latest_version_name="1.0.0",
			force_update=0,
			session_policy="Until revoked",
			access_token_ttl_minutes=60,
			max_active_devices_per_user=5,
			device_limit_policy="Revoke oldest",
			login_rate_limit_per_minute=50,
			session_epoch=1,
			log_retention_days=90,
			config_version=1,
			app_display_name="Primers Mobile",
			accent_color="#00BFFF",
			push_enabled=1,
			firebase_project_id="primers-demo",
			missions_enabled=1,
			checkin_enabled=1,
		)

		frappe.session = frappe._dict(user="hamdy@primer.com", data=frappe._dict())
		frappe.request = frappe._dict(
			headers={"X-Device-Id": "contract-dev-1", "Accept-Language": "ar"},
			path="/api/method/primer_mobile.api.v1.app.bootstrap",
			scheme="https",
			method="POST",
			files={},
		)
		frappe.local = frappe._dict(
			form_dict=frappe._dict(),
			response=frappe._dict(headers={}, http_status_code=200),
			lang="ar",
			request=frappe.request,
			session=frappe.session,
			mobile_session=frappe._dict(
				name="MDEV-TEST-1",
				device="MDEV-TEST-1",
				device_id="contract-dev-1",
				user="hamdy@primer.com",
			),
		)
		frappe.flags = frappe._dict(in_test=True)
		frappe.get_request_header = lambda k, default=None: frappe.request.headers.get(k, default)
		frappe.set_user = lambda u: setattr(frappe.session, "user", u)
		frappe.get_roles = lambda u=None: list(self.roles)
		frappe.has_permission = lambda dt, ptype="read", user=None, doc=None: ("System Manager" in self.roles) or ptype == "read"
		frappe.get_installed_apps = lambda: ["frappe", "erpnext", "hrms", "primer_mobile"]
		frappe.logger = lambda *a, **kw: frappe._dict(info=lambda *x, **y: None, error=lambda *x, **y: None)
		frappe.log_error = lambda *a, **kw: None
		frappe.enqueue = lambda *a, **kw: None
		frappe.get_print = lambda *a, **kw: b"%PDF-1.4"
		frappe.as_json = lambda d: json.dumps(d, default=str)

		def _only_for(roles):
			rset = {roles} if isinstance(roles, str) else set(roles)
			if "System Manager" not in self.roles and not (set(self.roles) & rset):
				frappe.throw("Not permitted", frappe.PermissionError)

		frappe.only_for = _only_for
		frappe.cache = frappe._dict(
			get_value=lambda k: self.cache.get(k),
			set_value=lambda k, v, **kw: self.cache.__setitem__(k, v),
			delete_value=lambda k: self.cache.pop(k, None),
		)

		pw_mod = types.ModuleType("frappe.utils.password")
		pw_mod.set_encrypted_password = lambda dt, name, pwd, fieldname="password": self.encrypted_pw.__setitem__((dt, name, fieldname), pwd)
		pw_mod.remove_encrypted_password = lambda dt, name, fieldname="password": self.encrypted_pw.pop((dt, name, fieldname), None)
		pw_mod.get_decrypted_password = lambda dt, name, fieldname="password", raise_exception=True: (
			self.encrypted_pw.get((dt, name, fieldname))
			if (self.encrypted_pw.get((dt, name, fieldname)) or not raise_exception)
			else frappe.throw("Password not found")
		)
		sys.modules["frappe.utils.password"] = pw_mod

		sync_mod = types.ModuleType("frappe.utils.synchronization")

		class _Lock:
			def __init__(self, *a, **kw):
				pass

			def __enter__(self):
				return self

			def __exit__(self, *a):
				return False

		sync_mod.filelock = _Lock
		sys.modules["frappe.utils.synchronization"] = sync_mod

		pdf_mod = types.ModuleType("frappe.utils.pdf")
		pdf_mod.get_pdf = lambda html, **kw: b"%PDF-1.4"
		sys.modules["frappe.utils.pdf"] = pdf_mod

		for pkg_name in (
			"frappe.custom",
			"frappe.custom.doctype",
			"frappe.custom.doctype.custom_field",
		):
			sys.modules[pkg_name] = types.ModuleType(pkg_name)
		cf_mod = types.ModuleType("frappe.custom.doctype.custom_field.custom_field")
		cf_mod.create_custom_fields = lambda *a, **kw: None
		sys.modules["frappe.custom.doctype.custom_field.custom_field"] = cf_mod

		wf_mod = types.ModuleType("frappe.model.workflow")
		wf_mod.apply_workflow = lambda doc, action: doc
		wf_mod.get_transitions = lambda doc, user=None: []
		wf_mod.get_workflow_name = lambda dt: None
		sys.modules["frappe.model.workflow"] = wf_mod

		for pkg in (
			"frappe.desk",
			"frappe.desk.doctype",
			"frappe.desk.doctype.number_card",
			"hrms",
			"hrms.hr",
			"hrms.hr.doctype",
			"hrms.hr.doctype.leave_application",
		):
			sys.modules.setdefault(pkg, types.ModuleType(pkg))
		qr_mod = types.ModuleType("frappe.desk.query_report")
		qr_mod.run = lambda *a, **kw: {"columns": [], "result": []}
		sys.modules["frappe.desk.query_report"] = qr_mod

		nc_mod = types.ModuleType("frappe.desk.doctype.number_card.number_card")
		nc_mod.get_result = lambda *a, **kw: 0
		sys.modules["frappe.desk.doctype.number_card.number_card"] = nc_mod

		la_mod = types.ModuleType("hrms.hr.doctype.leave_application.leave_application")
		la_mod.get_leave_approver = lambda emp: "approver@primer.com"
		la_mod.get_leave_balance_on = lambda emp, lt, d: 10.0
		la_mod.get_number_of_leave_days = lambda emp, lt, f, t, half_day=0: 1.0
		sys.modules["hrms.hr.doctype.leave_application.leave_application"] = la_mod

		import frappe.utils as fu
		from datetime import date

		if not hasattr(fu, "flt"):
			fu.flt = lambda v, precision=None: round(float(v or 0), precision) if precision is not None else float(v or 0)
		if not hasattr(fu, "getdate"):
			fu.getdate = lambda s=None: date.fromisoformat(str(s)[:10]) if s else date(2026, 12, 15)
		if not hasattr(fu, "get_first_day"):
			fu.get_first_day = lambda d=None: fu.getdate(d).replace(day=1)
		if not hasattr(fu, "get_last_day"):
			fu.get_last_day = lambda d=None: fu.getdate(d).replace(day=28)
		if not hasattr(fu, "get_url"):
			fu.get_url = lambda path="": f"https://primers.cloud{path}"

		frappe.db.commit = lambda: None
		frappe.db.rollback = lambda: None
		frappe.db.table_exists = lambda dt: True
		frappe.db.has_column = lambda dt, col: True
		frappe.db.get_default = lambda k: "EGP" if k == "currency" else None
		frappe.db.get_single_value = lambda dt, fld: getattr(self.settings, fld, None) if dt == "Primers Mobile Settings" else 0
		frappe.db.set_single_value = lambda dt, fld, v: setattr(self.settings, fld, v)
		frappe.db.sql = lambda *a, **kw: []

		def _get_all(dt, filters=None, fields=None, order_by=None, limit_page_length=None, pluck=None, **kw):
			if dt == "Mobile Device":
				rows = [frappe._dict(r) for r in self.devices.values()]
				return [r.get(pluck) for r in rows] if pluck else rows
			if dt == "Employee":
				rows = [frappe._dict(name="HR-EMP-001", employee_name="Hamdy", user_id="hamdy@primer.com", status="Active", department="Ops", designation="Eng", branch="HQ", company="Primers", holiday_list="EG-Holidays")]
				return [r.get(pluck) for r in rows] if pluck else rows
			if dt == "Mobile Access Profile":
				rows = [frappe._dict(name="All Employees", profile_name="All Employees", enabled=1, checkin_mode="GEOFENCE")]
				return [r.get(pluck) for r in rows] if pluck else rows
			return []

		def _get_value(dt, filters, fieldname=None, as_dict=False):
			if dt == "Primers Mobile Settings":
				return getattr(self.settings, fieldname, None) if isinstance(fieldname, str) else None
			if dt == "User":
				u = {"name": "hamdy@primer.com", "enabled": 1, "full_name": "Hamdy", "user_image": None}
				if isinstance(fieldname, list):
					return frappe._dict({k: u.get(k) for k in fieldname}) if as_dict else tuple(u.get(k) for k in fieldname)
				return u.get(fieldname) if fieldname else "hamdy@primer.com"
			if dt == "Employee":
				emp = {"name": "HR-EMP-001", "employee_name": "Hamdy", "user_id": "hamdy@primer.com", "status": "Active"}
				if isinstance(fieldname, list):
					return frappe._dict({k: emp.get(k) for k in fieldname}) if as_dict else tuple(emp.get(k) for k in fieldname)
				return emp.get(fieldname) if fieldname else "HR-EMP-001"
			if dt == "Mobile Device":
				dev = self.devices.get("MDEV-TEST-1")
				if not dev:
					return None
				if isinstance(fieldname, list):
					return frappe._dict({k: dev.get(k) for k in fieldname}) if as_dict else tuple(dev.get(k) for k in fieldname)
				return dev.get(fieldname) if fieldname else dev["name"]
			return None

		def _set_value(dt, name, field, value=None, **kw):
			if dt == "Mobile Device" and name in self.devices:
				updates = field if isinstance(field, dict) else {field: value}
				self.devices[name].update(updates)

		frappe.get_all = _get_all
		frappe.get_list = _get_all
		frappe.db.get_all = _get_all
		frappe.db.get_value = _get_value
		frappe.db.set_value = _set_value
		frappe.db.exists = lambda dt, filters=None: (
			True if dt in ("DocType", "User", "Employee", "Mobile Device", "Mobile Access Profile", "Primers Mobile Settings") else False
		)
		frappe.db.count = lambda dt, filters=None: 1 if dt == "Mobile Device" else 0
		frappe.get_single = lambda dt: _StrictDoc(dict(self.settings))
		frappe.get_cached_doc = lambda dt, name=None: _StrictDoc(dict(self.settings)) if dt == "Primers Mobile Settings" else _StrictDoc({"doctype": dt, "name": name or dt})
		frappe.get_meta = lambda dt: types.SimpleNamespace(
			fields=[],
			get=lambda *a, **kw: [],
			get_field=lambda fn: None,
			has_field=lambda fn: False,
			title_field="name",
			istable=0,
			issingle=0,
		)

		def _get_doc(arg, name=None):
			if isinstance(arg, dict):
				return _StrictDoc(arg)
			if arg == "Mobile Device" and name in self.devices:
				return _StrictDoc(self.devices[name])
			if arg == "User":
				return _StrictDoc({"doctype": "User", "name": name or "hamdy@primer.com", "full_name": "Hamdy", "enabled": 1})
			if arg == "Employee":
				return _StrictDoc({"doctype": "Employee", "name": name or "HR-EMP-001", "employee_name": "Hamdy", "user_id": "hamdy@primer.com", "company": "Primers"})
			if arg == "Primers Mobile Settings":
				return _StrictDoc(dict(self.settings))
			return _StrictDoc({"doctype": arg, "name": name or f"{arg}-1"})

		frappe.get_doc = _get_doc
		frappe.new_doc = lambda dt: _StrictDoc({"doctype": dt, "name": f"NEW-{dt}-1"})
		frappe.delete_doc = lambda dt, name, **kw: None

	def test_01_static_no_set_password_or_raw_password_writes(self):
		"""Fail if any non-test Python file calls .set_password() or writes Password fields via db.set_value."""
		pw_fields: set[str] = set()
		for jp in sorted(glob.glob(os.path.join(DT_DIR, "*", "*.json"))):
			with open(jp, encoding="utf-8") as jf:
				d = json.load(jf)
			for fld in d.get("fields", []):
				if fld.get("fieldtype") == "Password" and fld.get("fieldname"):
					pw_fields.add(fld["fieldname"])
		self.assertIn("fcm_token", pw_fields)

		violations: list[str] = []
		for py in sorted(glob.glob(os.path.join(APP_DIR, "**", "*.py"), recursive=True)):
			rel = os.path.relpath(py, APP_DIR).replace("\\", "/")
			if rel.startswith("tests/"):
				continue
			with open(py, encoding="utf-8", errors="ignore") as pf_h:
				src = pf_h.read()
			tree = ast.parse(src, filename=py)
			for node in ast.walk(tree):
				if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
					if node.func.attr == "set_password":
						violations.append(f"{rel}:{node.lineno}: forbidden .set_password() call")
					if node.func.attr == "set_value":
						call_src = ast.unparse(node)
						for pf in pw_fields:
							if re.search(rf"['\"]{re.escape(pf)}['\"]", call_src):
								violations.append(f"{rel}:{node.lineno}: direct db.set_value on Password field `{pf}`")
		self.assertEqual(violations, [], "\n".join(violations))

	def test_02_every_api_v1_whitelisted_endpoint_contract(self):
		"""Call EVERY whitelisted endpoint across api/v1/*.py with strict Document stub; fail on 500 or AttributeError/NameError/ImportError."""
		discovered = set(_discover_whitelisted_endpoints())

		# Minimal valid argument table covering EVERY whitelisted function in api/v1/*.py
		# Value: (args_dict, needs_admin_for_success, check_200)
		endpoint_cases: dict[tuple[str, str], tuple[dict, bool, bool]] = {
			# public.py
			("public", "handshake"): ({"app_version_code": 1}, False, True),
			# auth.py
			("auth", "issue_session"): ({"device_id": "contract-dev-1", "platform": "ANDROID", "app_version_code": 1}, False, False),
			("auth", "refresh"): ({"refresh_token": "missing-tok", "device_id": "contract-dev-1"}, False, False),
			("auth", "logout"): ({}, False, True),
			# app.py
			("app", "get_config_version"): ({}, False, True),
			("app", "bootstrap"): ({}, False, False),
			("app", "upload_file"): ({"purpose": "checkin_photo"}, False, False),
			# device.py — explicitly verify FCM register/unregister work cleanly with no set_password crash!
			("device", "register_push_token"): ({"token": "fcm-contract-token-123"}, False, True),
			("device", "register_fcm"): ({"token": "fcm-contract-token-456"}, False, True),
			("device", "unregister_push_token"): ({}, False, True),
			("device", "send_test_push"): ({}, False, False),
			# notifications.py
			("notifications", "get_prefs"): ({}, False, True),
			("notifications", "update_prefs"): ({"version": 1, "categories": {}, "quiet_hours": {}}, False, False),
			("notifications", "update_preference"): ({"category": "approvals", "enabled": 1}, False, False),
			("notifications", "preferences"): ({}, False, True),
			("notifications", "list"): ({"page": 1, "page_size": 10}, False, True),
			("notifications", "mark_read"): ({"all": 1}, False, True),
			("notifications", "mark_as_read"): ({"names": ["MNOTIF-1"]}, False, False),
			("notifications", "mark_all_read_endpoint"): ({}, False, True),
			("notifications", "unread_count_endpoint"): ({}, False, True),
			# hr.py
			("hr", "get_home"): ({}, False, False),
			("hr", "get_checkin_state"): ({}, False, False),
			("hr", "checkin"): ({"latitude": 30.0, "longitude": 31.0, "accuracy_m": 15.0, "log_type": "IN"}, False, False),
			("hr", "get_attendance"): ({"month": "2026-12"}, False, False),
			("hr", "get_my_attendance_summary"): ({"period_date": "2026-12-15"}, False, False),
			("hr", "get_holidays"): ({"year": 2026}, False, False),
			("hr", "get_leave_balance"): ({"date": "2026-12-15"}, False, False),
			("hr", "get_leave_types"): ({}, False, False),
			("hr", "get_leave_approver"): ({}, False, False),
			("hr", "validate_leave"): ({"leave_type": "Annual", "from_date": "2026-12-20", "to_date": "2026-12-20"}, False, False),
			("hr", "apply_leave"): ({"leave_type": "Annual", "from_date": "2026-12-20", "to_date": "2026-12-20"}, False, False),
			("hr", "list_leaves"): ({"page": 1, "page_size": 10}, False, False),
			("hr", "get_leave"): ({"name": "HR-LAP-1"}, False, False),
			("hr", "cancel_leave"): ({"name": "HR-LAP-1"}, False, False),
			("hr", "list_payslips"): ({"year": 2026, "page": 1, "page_size": 10}, False, False),
			("hr", "get_payslip"): ({"name": "Sal Slip/1"}, False, False),
			("hr", "download_payslip_pdf"): ({"name": "Sal Slip/1"}, False, False),
			# approvals.py
			("approvals", "list"): ({"page": 1, "page_size": 10}, False, False),
			("approvals", "get"): ({"doctype": "Leave Application", "name": "HR-LAP-1"}, False, False),
			("approvals", "action"): ({"doctype": "Leave Application", "name": "HR-LAP-1", "action": "Approve"}, False, False),
			# missions.py
			("missions", "list_missions"): ({"page": 1, "page_size": 10}, False, False),
			("missions", "get_mission"): ({"name": "MM-2026-00001"}, False, False),
			("missions", "create_mission_request"): ({"title": "Test", "mission_date": "2026-12-16", "from_time": "09:00", "to_time": "12:00"}, False, False),
			("missions", "update_mission_request"): ({"name": "MM-2026-00001", "title": "Updated"}, False, False),
			("missions", "approve_mission"): ({"name": "MM-2026-00001"}, False, False),
			("missions", "reject_mission"): ({"name": "MM-2026-00001", "reason": "No"}, False, False),
			("missions", "start_mission"): ({"name": "MM-2026-00001"}, False, False),
			("missions", "arrive_stop"): ({"mission": "MM-2026-00001", "stop_name": "STOP-1"}, False, False),
			("missions", "complete_stop"): ({"mission": "MM-2026-00001", "stop_name": "STOP-1"}, False, False),
			("missions", "add_expense"): ({"mission": "MM-2026-00001", "expense_type": "Transport", "amount": 50}, False, False),
			("missions", "complete_mission"): ({"name": "MM-2026-00001"}, False, False),
			# modules.py
			("modules", "get_kpis"): ({"module": "hr"}, False, False),
			("modules", "list_docs"): ({"doc_key": "leave_application"}, False, False),
			("modules", "get_doc"): ({"doc_key": "leave_application", "name": "HR-LAP-1"}, False, False),
			("modules", "run_report"): ({"doc_key": "attendance_report"}, False, False),
			("modules", "get_pdf"): ({"doc_key": "salary_slip", "name": "Sal Slip/1"}, False, False),
			("modules", "search_items"): ({"query": "test"}, False, False),
			("modules", "item_stock"): ({"item_code": "ITEM-1"}, False, False),
			# admin.py
			("admin", "test_fcm_configuration"): ({}, True, False),
			("admin", "parse_google_services_file"): ({"file_url": "/private/files/gs.json"}, True, False),
			("admin", "fcm_health"): ({}, True, False),
			("admin", "fcm_test"): ({"validate_only": 1}, True, False),
			("admin", "send_test_push"): ({"user": "hamdy@primer.com"}, True, False),
			("admin", "preview_bootstrap"): ({"user": "hamdy@primer.com"}, True, False),
			("admin", "force_relogin"): ({"device": "MDEV-TEST-1"}, True, True),
			("admin", "block_device"): ({"device": "MDEV-TEST-1"}, True, True),
			("admin", "unblock_device"): ({"device": "MDEV-TEST-1"}, True, True),
			("admin", "mark_device_stale"): ({"device": "MDEV-TEST-1"}, True, True),
			("admin", "force_relogin_all"): ({}, True, True),
			("admin", "create_default_configuration"): ({}, True, False),
			("admin", "get_health"): ({}, True, False),
		}

		self.assertEqual(
			discovered,
			set(endpoint_cases.keys()),
			f"Unmapped api/v1 endpoints: {sorted(discovered - set(endpoint_cases.keys()))}",
		)

		expected_domain_excs = (
			self.frappe.ValidationError,
			self.frappe.PermissionError,
			self.frappe.AuthenticationError,
			self.frappe.DoesNotExistError,
			self.frappe.TooManyRequestsError,
		)

		for (mod_name, fn_name), (kwargs, is_admin, must_succeed) in sorted(endpoint_cases.items()):
			mod = importlib.reload(importlib.import_module(f"primer_mobile.api.v1.{mod_name}"))
			fn = getattr(mod, fn_name)
			self.frappe.local.response = self.frappe._dict(headers={}, http_status_code=200)
			# Ensure device stays active between calls
			self.devices["MDEV-TEST-1"]["enabled"] = 1
			self.devices["MDEV-TEST-1"]["status"] = "ACTIVE"

			if is_admin:
				# 1. Normal user MUST be rejected with PermissionError (no 500)
				self.roles = ["Employee"]
				with self.assertRaises(self.frappe.PermissionError, msg=f"{mod_name}.{fn_name} allowed Employee"):
					fn(**kwargs)
				# 2. Admin invocation exercises full handler body without AttributeError/NameError/500
				self.roles = ["System Manager"]
			else:
				self.roles = ["Employee"]

			try:
				res = fn(**kwargs)
			except (AttributeError, NameError, ImportError, UnboundLocalError) as fatal:
				self.fail(f"{mod_name}.{fn_name} raised {type(fatal).__name__}: {fatal}")
			except expected_domain_excs as exc:
				if must_succeed:
					self.fail(f"{mod_name}.{fn_name} unexpectedly raised {type(exc).__name__}: {exc}")
				status = getattr(self.frappe.local.response, "http_status_code", 400) or 400
				self.assertLess(int(status), 500, f"{mod_name}.{fn_name} set HTTP {status}")
			else:
				status = getattr(self.frappe.local.response, "http_status_code", 200) or 200
				self.assertLess(int(status), 500, f"{mod_name}.{fn_name} returned HTTP {status}: {res}")
				if must_succeed and isinstance(res, dict) and res.get("ok") is False:
					self.fail(f"{mod_name}.{fn_name} returned ok=False: {res}")

		# Confirm register_push_token & register_fcm stored encrypted password via password utils, then unregister removed it
		self.roles = ["Employee"]
		reg_res = importlib.import_module("primer_mobile.api.v1.device").register_push_token("final-fcm-tok")
		self.assertTrue(reg_res.get("registered"))
		self.assertEqual(self.encrypted_pw.get(("Mobile Device", "MDEV-TEST-1", "fcm_token")), "final-fcm-tok")
		unreg_res = importlib.import_module("primer_mobile.api.v1.device").unregister_push_token()
		self.assertTrue(unreg_res.get("unregistered"))
		self.assertNotIn(("Mobile Device", "MDEV-TEST-1", "fcm_token"), self.encrypted_pw)


if __name__ == "__main__":
	unittest.main()
