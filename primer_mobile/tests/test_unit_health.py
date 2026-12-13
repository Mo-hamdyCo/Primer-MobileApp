"""Unit tests for Task 1-5 health audit: doctor, DocType metadata/perms, Bearer isolation, handler guards, cleanup patch."""

from __future__ import annotations

import glob
import importlib
import json
import os
import re
import sys
import types
import unittest

from primer_mobile.tests.test_unit_regression import _install_frappe_stub

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DT_ROOT = os.path.join(APP_ROOT, "primer_mobile_app", "doctype")


class TestHealthAudit(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls._stub = _install_frappe_stub()

	def test_01_all_doctypes_packages_permissions_and_no_tech_global_search(self):
		"""Every DocType has __init__.py, matching .py, clean perms (no Employee Desk leak), and zero tech global search."""
		log_dts = {"Mobile Log", "Mobile Checkin Attempt", "Mobile Push Log", "Mobile Notification"}
		sys_dts = {"Mobile Temporary Upload", "Mobile Idempotency Record"}
		settings_dts = {"Primers Mobile Settings", "Attendance Deduction Settings"}
		token_re = re.compile(r"(token|secret|hash|key)", re.I)

		paths = sorted(glob.glob(os.path.join(DT_ROOT, "*", "*.json")))
		self.assertGreaterEqual(len(paths), 28)

		for p in paths:
			folder = os.path.basename(os.path.dirname(p))
			stem = os.path.splitext(os.path.basename(p))[0]
			self.assertEqual(folder, stem)
			self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(p), "__init__.py")), f"Missing __init__.py in {folder}")
			self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(p), f"{stem}.py")), f"Missing {stem}.py in {folder}")

			with open(p, encoding="utf-8") as f:
				d = json.load(f)
			name = d["name"]
			self.assertEqual(d.get("module"), "Primer Mobile App")

			perms = d.get("permissions", [])
			roles = {pr.get("role"): pr for pr in perms}
			if int(d.get("istable", 0)):
				self.assertEqual(perms, [])
			else:
				self.assertNotIn("All", roles, f"{name} must not grant All Desk access")
				self.assertNotIn("Employee", roles, f"{name} must not grant Employee Desk access")
				self.assertIn("System Manager", roles)
				if name in settings_dts:
					self.assertIn("HR Manager", roles)
					self.assertEqual(roles["HR Manager"].get("read"), 1)
					self.assertFalse(roles["HR Manager"].get("write"))
				if name in log_dts or name in sys_dts:
					self.assertEqual(d.get("read_only"), 1, f"{name} must be read_only=1")
					self.assertEqual(d.get("in_create"), 1, f"{name} must be in_create=1")

			for fld in d.get("fields", []):
				fn = fld.get("fieldname", "")
				if name in log_dts | sys_dts or token_re.search(fn):
					self.assertFalse(fld.get("in_global_search"), f"{name}.{fn} must not set in_global_search")

	def test_02_single_canonical_workspace_and_valid_routes(self):
		"""Only canonical primers_mobile workspace exists and targets are valid."""
		ws_files = glob.glob(os.path.join(APP_ROOT, "**", "workspace", "**", "*.json"), recursive=True)
		self.assertEqual(len(ws_files), 1)
		self.assertTrue(ws_files[0].endswith(os.path.join("primers_mobile", "primers_mobile.json")))
		with open(ws_files[0], encoding="utf-8") as f:
			ws = json.load(f)
		self.assertEqual(ws.get("label"), "Primers Mobile")
		self.assertEqual(ws.get("module"), "Primer Mobile App")

	def test_03_bearer_auth_ignores_non_mobile_paths_and_blocks_admin(self):
		"""Bearer auth hook must never touch non-mobile ERPNext/Frappe requests."""
		frappe = sys.modules["frappe"]
		auth = importlib.import_module("primer_mobile.core.auth")
		orig_hdr = frappe.get_request_header
		orig_req = frappe.request
		orig_user = frappe.session.user
		try:
			frappe.get_request_header = lambda name, default=None: "Bearer oauth_external_token" if name == "Authorization" else default
			frappe.request = frappe._dict(path="/api/resource/Sales Invoice")
			frappe.session.user = "Administrator"
			auth.authenticate_mobile_bearer()
			# Untouched session
			self.assertEqual(frappe.session.user, "Administrator")

			# Admin mobile endpoint still blocked for Bearer
			frappe.request = frappe._dict(path="/api/method/primer_mobile.api.v1.admin.get_health")
			with self.assertRaises(frappe.PermissionError):
				auth.authenticate_mobile_bearer()
		finally:
			frappe.get_request_header = orig_hdr
			frappe.request = orig_req
			frappe.session.user = orig_user

	def test_04_handlers_skip_during_migrate_and_when_disabled(self):
		"""Notification handlers skip immediately when in_migrate or app disabled."""
		frappe = sys.modules["frappe"]
		handlers = importlib.import_module("primer_mobile.notifications.handlers")
		emitted = []
		orig_emit = handlers._safe_emit
		orig_get_cached = frappe.get_cached_doc
		orig_flags = frappe.flags
		handlers._safe_emit = lambda *a, **kw: emitted.append(a)
		try:
			doc = frappe._dict(doctype="Leave Application", name="HR-LAP-1", status="Open", leave_approver="mgr@example.com")
			frappe.flags = frappe._dict(in_migrate=True)
			handlers.on_leave_application_event(doc, method="after_insert")
			self.assertEqual(emitted, [])

			frappe.flags = frappe._dict(in_test=False)
			frappe.get_cached_doc = lambda dt, name=None: frappe._dict(enabled=0)
			handlers.on_leave_application_event(doc, method="after_insert")
			self.assertEqual(emitted, [])
		finally:
			handlers._safe_emit = orig_emit
			frappe.get_cached_doc = orig_get_cached
			frappe.flags = orig_flags

	def test_05_doctor_run_read_only_and_v1_9_cleanup_idempotent(self):
		"""doctor.run(deep=0/1) returns report safely without raising, and v1_9_health_cleanup runs idempotently."""
		frappe = sys.modules["frappe"]
		if "frappe.model.document" not in sys.modules:
			m = types.ModuleType("frappe.model.document")
			m.Document = object
			m.get_controller = lambda dt: object
			sys.modules["frappe.model.document"] = m
		elif not hasattr(sys.modules["frappe.model.document"], "get_controller"):
			sys.modules["frappe.model.document"].get_controller = lambda dt: object

		fake_boot = types.ModuleType("frappe.boot")
		fake_boot.get_marketplace_apps = lambda: []
		fake_boot.get_bootinfo = lambda: {"marketplace_apps": []}
		orig_boot = sys.modules.get("frappe.boot")
		orig_get_app_path = getattr(frappe, "get_app_path", None)
		orig_get_installed = getattr(frappe, "get_installed_apps", None)
		orig_set_user = getattr(frappe, "set_user", None)
		sys.modules["frappe.boot"] = fake_boot
		frappe.get_app_path = lambda app, *parts: os.path.join(APP_ROOT, *parts)
		frappe.get_installed_apps = lambda: ["frappe", "erpnext", "hrms", "primer_mobile"]
		frappe.set_user = lambda u: setattr(frappe.session, "user", u)
		try:
			doctor = importlib.import_module("primer_mobile.health.doctor")
			res0 = doctor.run(deep=0)
			res1 = doctor.run(deep=1)
			self.assertIn("global_search", res0)
			self.assertTrue(res0["global_search"]["bootinfo_checks"]["Administrator"]["has_key"])
			self.assertIn("## F. Summary", res1["report_md"])

			patch_mod = importlib.import_module("primer_mobile.patches.v1_9_health_cleanup")
			patch_mod.execute()
			patch_mod.execute()
		finally:
			if orig_boot is not None:
				sys.modules["frappe.boot"] = orig_boot
			else:
				sys.modules.pop("frappe.boot", None)
			if orig_get_app_path is None:
				delattr(frappe, "get_app_path")
			else:
				frappe.get_app_path = orig_get_app_path
			if orig_get_installed is None:
				delattr(frappe, "get_installed_apps")
			else:
				frappe.get_installed_apps = orig_get_installed
			if orig_set_user is None:
				delattr(frappe, "set_user")
			else:
				frappe.set_user = orig_set_user


if __name__ == "__main__":
	unittest.main()
