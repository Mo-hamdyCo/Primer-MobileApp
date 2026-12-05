"""Phase 1 Frappe integration regression suite for primer_mobile."""

from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase

from primer_mobile.api.v1.app import bootstrap as api_bootstrap
from primer_mobile.api.v1.hr import checkin as api_checkin
from primer_mobile.api.v1.modules import list_docs as api_list_docs
from primer_mobile.core.auth import issue_session, revoke_current_session, rotate_refresh_session
from primer_mobile.install import bootstrap as seed_catalog


class TestRegressionV3(FrappeTestCase):
	def setUp(self):
		super().setUp()
		seed_catalog()
		frappe.db.set_single_value("Primers Mobile Settings", "enabled", 1)
		frappe.db.set_single_value("Primers Mobile Settings", "refresh_token_ttl_days", 0)

		if not frappe.db.exists("Mobile Access Profile", "RegTest Default"):
			frappe.get_doc(
				{
					"doctype": "Mobile Access Profile",
					"profile_name": "RegTest Default",
					"enabled": 1,
					"priority": 100,
					"assignments": [{"applies_to": "Everyone"}],
					"features": [
						{"feature": "checkin"},
						{"feature": "attendance"},
						{"feature": "approvals"},
					],
					"checkin_mode": "GEOFENCE",
					"block_mock_location": 1,
					"max_gps_accuracy_meters": 50,
				}
			).insert(ignore_permissions=True)

	def test_issue_refresh_and_revoke(self):
		session = issue_session("Administrator", "reg-dev-1", "ANDROID", 1, "Pixel")
		self.assertIn("access_token", session)
		self.assertIn("refresh_token", session)

		rotated = rotate_refresh_session(session["refresh_token"], "reg-dev-1")
		self.assertNotEqual(rotated["access_token"], session["access_token"])

		# Grace replay still succeeds within window
		grace = rotate_refresh_session(session["refresh_token"], "reg-dev-1")
		self.assertIn("access_token", grace)

		# Revoke via admin force_relogin pattern
		dev_name = frappe.db.get_value("Mobile Device", {"user": "Administrator", "device_id": "reg-dev-1"}, "name")
		frappe.db.set_value("Mobile Device", dev_name, "status", "REVOKED")
		with self.assertRaises(frappe.AuthenticationError):
			rotate_refresh_session(grace["refresh_token"], "reg-dev-1")

	def test_bootstrap_blocked_vs_allowed_profile(self):
		payload = api_bootstrap()
		self.assertTrue(payload["access_granted"])
		self.assertIn("checkin", payload["features"])

		# Disable all profiles for Administrator simulation via NO_PROFILE check
		frappe.db.set_value("Mobile Access Profile", "RegTest Default", "enabled", 0)
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api_bootstrap()
		frappe.set_user("Administrator")
		frappe.db.set_value("Mobile Access Profile", "RegTest Default", "enabled", 1)

	def test_checkin_rejections_and_permission_enforcement(self):
		# Outside geofence / no valid location / mock / low accuracy -> structured error
		res = api_checkin(latitude=30.0444, longitude=31.2357, accuracy_m=120.0, is_mock=0)
		self.assertFalse(res.get("ok", True))

		res_mock = api_checkin(latitude=30.0444, longitude=31.2357, accuracy_m=10.0, is_mock=1)
		self.assertFalse(res_mock.get("ok", True))

	def test_user_without_erpnext_permission_blocked_from_doc_config(self):
		# Guest or restricted user without Sales Invoice permission cannot call list_docs
		if frappe.db.exists("DocType", "Sales Invoice"):
			cfg_key = "regtest_sales_inv"
			if not frappe.db.exists("Mobile Doc Config", cfg_key):
				frappe.get_doc(
					{
						"doctype": "Mobile Doc Config",
						"config_key": cfg_key,
						"view_type": "DocType",
						"target_doctype": "Sales Invoice",
						"enabled": 1,
						"release_state": "AVAILABLE",
						"module_key": "sales",
						"label_en": "Sales Invoice",
						"label_ar": "فواتير المبيعات",
					}
				).insert(ignore_permissions=True)
			frappe.set_user("Guest")
			with self.assertRaises((frappe.PermissionError, frappe.AuthenticationError)):
				api_list_docs(doc_key=cfg_key)
			frappe.set_user("Administrator")
