"""Unit tests for profile resolution, assignment specificity weighting, and bootstrap payload."""

from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase

from primer_mobile.core.access import bootstrap, get_checkin_policy, resolve_profile
from primer_mobile.install import bootstrap as seed_catalog


class TestMobileAccess(FrappeTestCase):
	def setUp(self):
		super().setUp()
		seed_catalog()
		frappe.db.set_single_value("Primers Mobile Settings", "enabled", 1)

		if not frappe.db.exists("Mobile Access Profile", "Standard Test Profile"):
			frappe.get_doc(
				{
					"doctype": "Mobile Access Profile",
					"profile_name": "Standard Test Profile",
					"enabled": 1,
					"priority": 100,
					"assignments": [{"applies_to": "Everyone"}],
					"features": [
						{"feature": "checkin"},
						{"feature": "attendance"},
						{"feature": "leave"},
						{"feature": "holidays"},
						{"feature": "payslip"},
						{"feature": "approvals"},
					],
					"show_salary_amounts": 1,
					"allow_payslip_pdf": 1,
					"allow_leave_cancellation": 1,
					"app_lock_timeout_minutes": 5,
					"checkin_mode": "GEOFENCE",
				}
			).insert(ignore_permissions=True)

	def test_resolve_profile_assignment_specificity(self):
		# Create a higher-specificity User assignment profile
		user_prof = "User Specific Test Profile"
		if not frappe.db.exists("Mobile Access Profile", user_prof):
			frappe.get_doc(
				{
					"doctype": "Mobile Access Profile",
					"profile_name": user_prof,
					"enabled": 1,
					"priority": 200,  # Worse priority, but higher weight (User=50 > Everyone=0)
					"assignments": [{"applies_to": "User", "target": "Administrator"}],
					"features": [{"feature": "checkin"}],
				}
			).insert(ignore_permissions=True)

		profile = resolve_profile("Administrator")
		self.assertIsNotNone(profile)
		self.assertEqual(profile["name"], user_prof)

		policy = get_checkin_policy(profile)
		self.assertIsNotNone(policy)
		self.assertEqual(policy["checkin_mode"], "GEOFENCE")
		self.assertIn("requires_selfie", policy)

	def test_bootstrap_payload_structure(self):
		data = bootstrap("Administrator")
		self.assertTrue(data.get("access_granted"))

		required_keys = [
			"config_version",
			"server_timezone",
			"currency",
			"week_start",
			"user",
			"profile",
			"features",
			"feature_availability",
			"modules",
			"menu",
			"checkin_policy",
			"lock",
			"ui",
			"maps",
			"branding",
			"support",
			"notification_categories",
			"notification_prefs",
		]
		for key in required_keys:
			self.assertIn(key, data, f"Missing key in bootstrap: {key}")

		self.assertIn("roles_flags", data["user"])
		ui = data["ui"]
		for f in ("show_salary_amounts", "allow_payslip_pdf", "allow_leave_cancel", "allow_quiet_hours"):
			self.assertIn(f, ui)
