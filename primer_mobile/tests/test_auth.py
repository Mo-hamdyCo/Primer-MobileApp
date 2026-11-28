"""Unit tests for mobile authentication, Mobile Device sessions, grace rotation, and device limits."""

from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from primer_mobile.core.auth import (
	_digest,
	issue_session,
	rotate_refresh_session,
)
from primer_mobile.install import bootstrap as seed_catalog


class TestMobileAuth(FrappeTestCase):
	def setUp(self):
		super().setUp()
		seed_catalog()
		frappe.db.set_single_value("Primers Mobile Settings", "enabled", 1)
		frappe.db.set_single_value("Primers Mobile Settings", "access_token_ttl_minutes", 60)
		frappe.db.set_single_value("Primers Mobile Settings", "refresh_token_ttl_days", 0)
		frappe.db.set_single_value("Primers Mobile Settings", "max_active_devices_per_user", 2)
		frappe.db.set_single_value("Primers Mobile Settings", "session_epoch", 1)

		if not frappe.db.exists("Mobile Access Profile", "Test Default Profile"):
			frappe.get_doc(
				{
					"doctype": "Mobile Access Profile",
					"profile_name": "Test Default Profile",
					"enabled": 1,
					"priority": 100,
					"assignments": [{"applies_to": "Everyone"}],
					"features": [{"feature": "checkin"}, {"feature": "attendance"}, {"feature": "leave"}],
				}
			).insert(ignore_permissions=True)

	def test_token_digest_is_sha256(self):
		token = "sample_test_token_12345"
		hashed = _digest(token)
		self.assertEqual(len(hashed), 64)
		self.assertEqual(hashed, _digest(token))
		self.assertNotEqual(hashed, token)

	def test_issue_session_stores_tokens_on_device(self):
		user = "Administrator"
		device_id = "test_dev_001"
		res = issue_session(user, device_id, platform="ANDROID", app_version_code=1, device_name="Pixel 8")

		self.assertIn("access_token", res)
		self.assertIn("refresh_token", res)
		self.assertEqual(res["device_id"], device_id)
		self.assertIsNone(res["refresh_expires_at"])

		dev = frappe.db.get_value(
			"Mobile Device",
			{"access_token_hash": _digest(res["access_token"])},
			["name", "user", "enabled", "status", "refresh_token_hash"],
			as_dict=True,
		)
		self.assertIsNotNone(dev)
		self.assertEqual(dev.user, user)
		self.assertEqual(dev.enabled, 1)
		self.assertEqual(dev.status, "ACTIVE")
		self.assertEqual(dev.refresh_token_hash, _digest(res["refresh_token"]))

	def test_rotate_refresh_grace_and_reuse_detection(self):
		user = "Administrator"
		device_id = "test_dev_rot_01"
		res1 = issue_session(user, device_id, platform="ANDROID", app_version_code=1)

		res2 = rotate_refresh_session(res1["refresh_token"], device_id)
		self.assertNotEqual(res1["access_token"], res2["access_token"])
		self.assertNotEqual(res1["refresh_token"], res2["refresh_token"])

		# Within 120s grace period, replayed previous token succeeds
		res3 = rotate_refresh_session(res1["refresh_token"], device_id)
		self.assertIn("access_token", res3)

		# After grace window expires, presenting previous refresh token triggers REUSE_DETECTED
		dev_name = frappe.db.get_value("Mobile Device", {"user": user, "device_id": device_id}, "name")
		frappe.db.set_value(
			"Mobile Device",
			dev_name,
			"previous_refresh_valid_until",
			add_to_date(now_datetime(), seconds=-300),
		)
		with self.assertRaises(frappe.AuthenticationError):
			rotate_refresh_session(res2["refresh_token"], device_id)

		status_reason = frappe.db.get_value("Mobile Device", dev_name, "status_reason")
		self.assertEqual(status_reason, "REUSE_DETECTED")

	def test_device_limit_revokes_oldest(self):
		user = "Administrator"
		frappe.db.set_single_value("Primers Mobile Settings", "max_active_devices_per_user", 1)
		d1 = issue_session(user, "limit_dev_1", platform="ANDROID", app_version_code=1)
		d2 = issue_session(user, "limit_dev_2", platform="IOS", app_version_code=1)
		self.assertEqual(d2["device_id"], "limit_dev_2")

		dev1 = frappe.db.get_value("Mobile Device", {"user": user, "device_id": "limit_dev_1"}, ["status", "status_reason"], as_dict=True)
		self.assertEqual(dev1.status, "REVOKED")
		self.assertEqual(dev1.status_reason, "DEVICE_LIMIT")

	def test_device_binding_mismatch_fails(self):
		user = "Administrator"
		device_id = "test_dev_bind_01"
		res = issue_session(user, device_id, platform="ANDROID", app_version_code=1)
		with self.assertRaises(frappe.AuthenticationError):
			rotate_refresh_session(res["refresh_token"], "completely_different_device_id")
