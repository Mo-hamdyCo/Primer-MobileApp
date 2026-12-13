"""Comprehensive offline unit tests for the unified notifications pipeline & FCM v1 hardening."""

from __future__ import annotations

import importlib
import json
import sys
import types
import unittest
from datetime import date, datetime, time, timedelta
from unittest.mock import MagicMock, patch

# Ensure frappe stub from test_unit_regression is loaded cleanly
import test_unit_regression  # noqa: F401


class _MemoryCache:
	def __init__(self):
		self.store = {}

	def get_value(self, key):
		return self.store.get(key)

	def set_value(self, key, val, expires_in_sec=None):
		self.store[key] = val

	def delete_value(self, key):
		self.store.pop(key, None)


class _DummyResp:
	def __init__(self, status_code: int, json_body: dict, headers: dict | None = None):
		self.status_code = status_code
		self._json = json_body
		self.headers = headers or {}

	def json(self):
		return self._json


class _RowDict(dict):
	def __getattr__(self, item):
		try:
			return self[item]
		except KeyError:
			return None

	def get(self, key, default=None):
		return super().get(key, default)


class TestNotificationsPipeline(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		test_unit_regression._install_frappe_stub()

	def setUp(self):
		if "frappe" not in sys.modules:
			test_unit_regression._install_frappe_stub()
		self.frappe = sys.modules["frappe"]
		self.cache = _MemoryCache()
		self.orig_cache = self.frappe.cache
		self.frappe.cache = self.cache

	def tearDown(self):
		self.frappe.cache = self.orig_cache

	def test_templates_render_missing_fields_both_languages_and_overrides(self):
		events = importlib.import_module("primer_mobile.notifications.events")
		# Missing fields must never raise
		rendered = events.render_event_text("leave.requested", doc={})
		self.assertIn("موافقتك", rendered["title_ar"])
		self.assertIn("approval", rendered["title_en"].lower())
		self.assertTrue(rendered["body_ar"])
		self.assertTrue(rendered["body_en"])

		# Valid doc fields + fmt_date
		rendered_full = events.render_event_text(
			"leave.requested",
			doc={
				"doctype": "Leave Application",
				"name": "HR-LAP-001",
				"employee_name": "Ahmed Ali",
				"leave_type": "Annual Leave",
				"from_date": date(2026, 12, 10),
				"to_date": date(2026, 12, 12),
			},
		)
		self.assertIn("2026-12-10", rendered_full["body_en"])
		self.assertIn("2026-12-12", rendered_full["body_ar"])

		# Admin override takes precedence
		overridden = events.render_event_text(
			"payslip.ready",
			doc={"name": "SAL-1"},
			override={"title_ar": "راتبك جاهز", "title_en": "Salary Ready"},
		)
		self.assertEqual(overridden["title_ar"], "راتبك جاهز")
		self.assertEqual(overridden["title_en"], "Salary Ready")

		# Bad Jinja syntax falls back safely without raising
		bad = events.render_event_text("test.push", override={"title_en": "{{ broken("})
		self.assertTrue(bad["title_en"])

	def test_payload_builder_hybrid_android_block_and_size_limit(self):
		fcm = importlib.import_module("primer_mobile.notifications.fcm")
		data = fcm.build_data_payload(
			nid="NOTIF-0001",
			event="leave.requested",
			cat="approvals",
			route="/approvals",
			ref_dt="Leave Application",
			ref_dn="HR-LAP-0001",
			ts="2026-12-06T12:00:00",
		)
		self.assertEqual(set(data.keys()), {"v", "nid", "event", "cat", "route", "ref_dt", "ref_dn", "ts"})
		self.assertTrue(all(isinstance(v, str) for v in data.values()))

		env = fcm.build_fcm_message(
			"fcm-tok-123",
			title="Leave Request",
			body="X" * 5000,  # Intentionally huge body to verify < 4096 enforcement
			data=data,
			category_key="approvals",
			ref_doctype="Leave Application",
			ref_name="HR-LAP-0001",
			high_priority=True,
			ttl_seconds=86400,
			accent_color="#112233",
		)
		msg = env["message"]
		self.assertIn("notification", msg)
		self.assertIn("data", msg)
		android = msg["android"]
		self.assertEqual(android["priority"], "HIGH")
		self.assertEqual(android["ttl"], "86400s")
		self.assertNotIn("collapse_key", android)
		self.assertEqual(android["notification"]["channel_id"], "primers_approvals")
		self.assertEqual(android["notification"]["icon"], "ic_notification")
		self.assertEqual(android["notification"]["color"], "#112233")
		self.assertTrue(android["notification"]["tag"])
		raw_bytes = len(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
		self.assertLess(raw_bytes, 4096)

	def test_fcm_error_table_and_401_retry(self):
		fcm = importlib.import_module("primer_mobile.notifications.fcm")
		disp = importlib.import_module("primer_mobile.notifications.dispatcher")

		# UNREGISTERED -> InvalidTokenError
		r404 = _DummyResp(404, {"error": {"status": "NOT_FOUND", "message": "not found", "details": [{"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", "errorCode": "UNREGISTERED"}]}})
		with self.assertRaises(fcm.InvalidTokenError):
			fcm._handle_requests_error(r404)

		# INVALID_ARGUMENT naming token -> InvalidTokenError (deletes token)
		r400_tok = _DummyResp(400, {"error": {"status": "INVALID_ARGUMENT", "message": "The registration token is not a valid FCM registration token"}})
		with self.assertRaises(fcm.InvalidTokenError):
			fcm._handle_requests_error(r400_tok)

		# INVALID_ARGUMENT payload bug -> FCMError(retryable=False), NOT InvalidTokenError
		r400_pay = _DummyResp(400, {"error": {"status": "INVALID_ARGUMENT", "message": "Invalid ttl format"}})
		with self.assertRaises(fcm.FCMError) as ctx_pay:
			fcm._handle_requests_error(r400_pay)
		self.assertFalse(isinstance(ctx_pay.exception, fcm.InvalidTokenError))
		self.assertFalse(ctx_pay.exception.retryable)

		# SENDER_ID_MISMATCH / PERMISSION_DENIED -> ConfigFCMError (non-retryable)
		r403 = _DummyResp(403, {"error": {"status": "PERMISSION_DENIED", "message": "SenderId mismatch", "details": [{"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", "errorCode": "SENDER_ID_MISMATCH"}]}})
		with self.assertRaises(fcm.ConfigFCMError):
			fcm._handle_requests_error(r403)

		# QUOTA_EXCEEDED -> retryable honoring Retry-After
		r429 = _DummyResp(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota"}}, headers={"Retry-After": "95"})
		with self.assertRaises(fcm.FCMError) as ctx_429:
			fcm._handle_requests_error(r429)
		self.assertTrue(ctx_429.exception.retryable)
		self.assertEqual(ctx_429.exception.retry_after_seconds, 95)

		# UNAVAILABLE -> retryable + backoff capped to TTL
		r503 = _DummyResp(503, {"error": {"status": "UNAVAILABLE", "message": "down"}})
		with self.assertRaises(fcm.FCMError) as ctx_503:
			fcm._handle_requests_error(r503)
		self.assertTrue(ctx_503.exception.retryable)
		with patch.object(disp, "add_to_date", side_effect=lambda dt, seconds=0, **kw: dt + timedelta(seconds=seconds)):
			stub_now = datetime(2026, 12, 5, 10, 0, 0)
			self.assertIsNone(disp._cap_retry_to_ttl(stub_now - timedelta(minutes=5), ttl_seconds=60, delay_seconds=120))
			self.assertIsNotNone(disp._cap_retry_to_ttl(stub_now, ttl_seconds=3600, delay_seconds=120))

		# UNAUTHENTICATED (401) refreshes OAuth token once and retries once
		session_mock = MagicMock()
		session_mock.post.side_effect = [
			_DummyResp(401, {"error": {"status": "UNAUTHENTICATED", "message": "expired"}}),
			_DummyResp(200, {"name": "projects/p/messages/m1"}),
		]
		settings = _RowDict({"firebase_project_id": "p"})
		with patch.object(fcm, "_get_http_session", return_value=session_mock), \
			patch.object(fcm, "_get_oauth_token", side_effect=["tok1", "tok2"]) as mock_tok:
			msg_id = fcm._send_direct("https://fcm.example", {"message": {}}, settings, "p")
		self.assertEqual(msg_id, "projects/p/messages/m1")
		self.assertEqual(mock_tok.call_count, 2)
		self.assertEqual(mock_tok.call_args_list[1].kwargs["force_refresh"], True)

	def test_recipient_resolution_dedup_bridge_suppression_and_throttle(self):
		emitter = importlib.import_module("primer_mobile.notifications.emitter")

		users_db = {
			"actor@example.com": {"enabled": 1},
			"active@example.com": {"enabled": 1},
			"disabled_u@example.com": {"enabled": 0},
			"inactive_emp_u@example.com": {"enabled": 1},
		}
		emp_status = {
			"active@example.com": "Active",
			"inactive_emp_u@example.com": "Left",
		}

		orig_exists = self.frappe.db.exists
		orig_get_value = self.frappe.db.get_value
		orig_get_cached = self.frappe.get_cached_doc
		orig_get_doc = self.frappe.get_doc
		orig_enqueue = self.frappe.enqueue
		orig_set_val = self.frappe.db.set_value

		created_notifs = []
		enqueued_jobs = []

		def fake_exists(dt, filt=None):
			if dt == "User":
				return filt in users_db
			if dt == "Employee":
				return False
			if dt == "Mobile Notification Category":
				return True
			return False

		def fake_get_value(dt, name_or_filt, field=None, as_dict=False):
			if dt == "User":
				u = users_db.get(name_or_filt)
				if not u:
					return None
				return u.get(field) if field else u
			if dt == "Employee":
				if isinstance(name_or_filt, dict) and "user_id" in name_or_filt and field == "status":
					return emp_status.get(name_or_filt["user_id"])
			if dt == "Mobile User Category Pref":
				return None
			if dt == "Mobile User Settings":
				return None
			return None

		settings_doc = _RowDict({"enabled": 1, "push_enabled": 1, "notification_events": []})
		cat_doc = _RowDict({"name": "approvals", "category_key": "approvals", "mandatory": 1, "default_enabled": 1, "bypass_quiet_hours": 0})

		def fake_get_cached(dt, name=None):
			if dt == "Primers Mobile Settings":
				return settings_doc
			return cat_doc

		def fake_get_doc(arg):
			d = _RowDict(arg)
			if d.get("doctype") == "Mobile Notification":
				d.name = f"MN-{len(created_notifs) + 1}"
				d.insert = lambda ignore_permissions=True: created_notifs.append(d)
			return d

		self.frappe.db.exists = fake_exists
		self.frappe.db.get_value = fake_get_value
		self.frappe.get_cached_doc = fake_get_cached
		self.frappe.get_doc = fake_get_doc
		self.frappe.enqueue = lambda method, **kw: enqueued_jobs.append((method, kw))
		self.frappe.db.set_value = lambda *a, **kw: None
		try:
			# 1. Recipient resolution excludes actor, disabled user, inactive employee
			rec = emitter.resolve_recipients(
				["actor@example.com", "active@example.com", "disabled_u@example.com", "inactive_emp_u@example.com"],
				actor="actor@example.com",
				allow_actor=False,
			)
			self.assertEqual(rec, ["active@example.com"])

			# 2. Specific event creates 1 inbox row, duplicate same event+state is deduped
			res1 = emitter.emit("leave.requested", ["active@example.com", "actor@example.com"], doc={"doctype": "Leave Application", "name": "LAP-1", "status": "Open"}, actor="actor@example.com")
			self.assertEqual(res1["created"], 1)
			res_dup = emitter.emit("leave.requested", ["active@example.com"], doc={"doctype": "Leave Application", "name": "LAP-1", "status": "Open"}, actor="actor@example.com")
			self.assertEqual(res_dup["created"], 0)

			# 3. Bridge event (workflow.action_required) for same ref + recipient within 60s is suppressed
			res_bridge = emitter.emit(
				"workflow.action_required",
				["active@example.com"],
				doc={"doctype": "Leave Application", "name": "LAP-1"},
				context={"ref_doctype": "Leave Application", "ref_name": "LAP-1", "_is_bridge": True},
				actor="actor@example.com",
			)
			self.assertEqual(res_bridge["created"], 0)

			# 4. Throttle: reset window counter, then 7 rapid unique events -> 7 inbox rows + 5 individual + 1 summary push
			self.cache.store.clear()
			before_notifs = len(created_notifs)
			before_jobs = len(enqueued_jobs)
			for idx in range(7):
				emitter.emit("leave.requested", ["active@example.com"], doc={"doctype": "Leave Application", "name": f"LAP-T-{idx}", "status": "Open"}, actor="actor@example.com")
			# 7 event inbox rows + 1 summary push inbox row = 8 created_notifs; 5 individual + 1 summary = 6 enqueued jobs
			self.assertEqual(len(created_notifs) - before_notifs, 8)
			self.assertEqual(len(enqueued_jobs) - before_jobs, 6)
			self.assertIn("summary:", enqueued_jobs[-1][1].get("tag_override", ""))
		finally:
			self.frappe.db.exists = orig_exists
			self.frappe.db.get_value = orig_get_value
			self.frappe.get_cached_doc = orig_get_cached
			self.frappe.get_doc = orig_get_doc
			self.frappe.enqueue = orig_enqueue
			self.frappe.db.set_value = orig_set_val

	def test_handlers_never_raise_on_broken_emit(self):
		handlers = importlib.import_module("primer_mobile.notifications.handlers")
		orig_log_err = self.frappe.log_error
		logged = []
		self.frappe.log_error = lambda **kw: logged.append(kw)
		try:
			with patch("primer_mobile.notifications.emitter.emit", side_effect=RuntimeError("boom")):
				doc = _RowDict({"doctype": "Leave Application", "name": "LAP-ERR", "status": "Open", "leave_approver": "mgr@example.com", "employee": "EMP-1"})
				handlers.on_leave_application_event(doc, "after_insert")
				handlers.on_salary_slip_submitted(doc, "on_submit")
				handlers.on_workflow_action_created(_RowDict({"status": "Open", "user": "mgr@example.com", "reference_doctype": "Sales Order", "reference_name": "SO-1"}), "after_insert")
			self.assertGreaterEqual(len(logged), 2)
		finally:
			self.frappe.log_error = orig_log_err

	def test_scheduler_reminders_idempotent_and_skips_leave_holiday(self):
		sched = importlib.import_module("primer_mobile.notifications.scheduler")
		now = datetime(2026, 12, 6, 8, 45, 0)  # 15 min before 09:00 shift start
		settings = _RowDict({"reminders_enabled": 1, "reminder_checkin_minutes_before": 15, "reminder_checkout_minutes_after": 30})

		orig_table_exists = self.frappe.db.table_exists
		orig_get_all = self.frappe.get_all
		orig_get_value = self.frappe.db.get_value
		orig_exists = self.frappe.db.exists

		self.frappe.db.table_exists = lambda dt: True
		self.frappe.db.get_value = lambda dt, name, fld, as_dict=False: (
			{"start_time": time(9, 0), "end_time": time(17, 0)} if dt == "Shift Type" else ("emp1@example.com" if name == "EMP-1" else "emp2@example.com")
		)
		self.frappe.get_all = lambda dt, **kw: [
			{"name": "SA-1", "employee": "EMP-1", "shift_type": "Day", "end_date": None},
			{"name": "SA-2", "employee": "EMP-2", "shift_type": "Day", "end_date": None},
		] if dt == "Shift Assignment" else []
		self.frappe.db.exists = lambda dt, filt=None: False

		sent_states = set()
		emitted_emps = []

		def fake_emit(ev, rec, **kw):
			key = (ev, rec, kw.get("state"))
			if key in sent_states:
				return {"created": 0}
			sent_states.add(key)
			emitted_emps.append((ev, rec))
			return {"created": 1}

		try:
			with patch.object(sched, "_now", return_value=now), \
				patch.object(sched, "_should_skip_employee_today", side_effect=lambda emp, d: emp == "EMP-2"), \
				patch.object(sched, "emit", side_effect=fake_emit):
				r1 = sched.run_checkin_reminders(settings)
				r2 = sched.run_checkin_reminders(settings)
			self.assertEqual(r1["start_reminders"], 1)
			self.assertEqual(r2["start_reminders"], 0)
			self.assertEqual(emitted_emps, [("checkin.reminder_start", "emp1@example.com")])
		finally:
			self.frappe.db.table_exists = orig_table_exists
			self.frappe.get_all = orig_get_all
			self.frappe.db.get_value = orig_get_value
			self.frappe.db.exists = orig_exists

	def test_seed_patch_idempotent_never_overwrites_admin_edits(self):
		patch_mod = importlib.import_module("primer_mobile.patches.v1_7_notifications_catalog")

		existing_cats = {}
		existing_events = [
			_RowDict({"event_key": "leave.requested", "enabled": 0, "send_push": 0, "title_en": "Custom Title"}),
		]
		settings_doc = _RowDict({
			"hr_alert_roles": "Custom Role",
			"reminder_checkin_minutes_before": 25,
			"reminder_checkout_minutes_after": 45,
			"digest_time": "10:00:00",
			"notification_events": existing_events,
			"append": lambda tbl, row: existing_events.append(_RowDict(row)),
			"save": lambda ignore_permissions=True: None,
		})

		orig_table_exists = self.frappe.db.table_exists
		orig_exists = self.frappe.db.exists
		orig_get_value = self.frappe.db.get_value
		orig_set_value = self.frappe.db.set_value
		orig_get_doc = self.frappe.get_doc
		orig_get_single = self.frappe.get_single

		self.frappe.db.table_exists = lambda dt: True
		self.frappe.db.exists = lambda dt, name=None: (dt == "Mobile Notification Category" and name in existing_cats)
		self.frappe.db.get_value = lambda dt, name, fld: existing_cats.get(name, {}).get(fld)
		self.frappe.db.set_value = lambda dt, name, upd, **kw: existing_cats.get(name, {}).update(upd)
		self.frappe.get_doc = lambda d: types.SimpleNamespace(insert=lambda ignore_permissions=True: existing_cats.setdefault(d["category_key"], dict(d)))
		self.frappe.get_single = lambda dt: settings_doc
		try:
			r1 = patch_mod.seed_notifications_catalog()
			r2 = patch_mod.seed_notifications_catalog()
			self.assertGreater(r1["categories_created"], 0)
			self.assertGreater(r1["events_created"], 0)
			self.assertEqual(r2["categories_created"], 0)
			self.assertEqual(r2["events_created"], 0)
			# Admin-customized event row must remain untouched
			custom_row = next(r for r in existing_events if r["event_key"] == "leave.requested")
			self.assertEqual(custom_row["enabled"], 0)
			self.assertEqual(custom_row["title_en"], "Custom Title")
		finally:
			self.frappe.db.table_exists = orig_table_exists
			self.frappe.db.exists = orig_exists
			self.frappe.db.get_value = orig_get_value
			self.frappe.db.set_value = orig_set_value
			self.frappe.get_doc = orig_get_doc
			self.frappe.get_single = orig_get_single

	def test_parse_google_services_json_and_file_loader(self):
		fcm = importlib.import_module("primer_mobile.notifications.fcm")

		sample = {
			"project_info": {
				"project_number": "694128752054",
				"project_id": "first-mobile-test",
				"storage_bucket": "first-mobile-test.firebasestorage.app",
			},
			"client": [
				{
					"client_info": {
						"mobilesdk_app_id": "1:694128752054:android:other00000",
						"android_client_info": {"package_name": "com.other.app"},
					},
					"api_key": [{"current_key": "AIzaOtherKey"}],
				},
				{
					"client_info": {
						"mobilesdk_app_id": "1:694128752054:android:73cb458256ffec891ebd17",
						"android_client_info": {"package_name": "com.primers.hr"},
					},
					"api_key": [{"current_key": "AIzaPrimersKey"}],
				},
			],
		}

		# Prefers com.primers.hr when multiple clients exist and handles UTF-8 BOM
		bom_bytes = ("\ufeff" + json.dumps(sample)).encode("utf-8")
		parsed = fcm.parse_google_services_json(bom_bytes)
		self.assertEqual(parsed["firebase_project_id"], "first-mobile-test")
		self.assertEqual(parsed["firebase_sender_id"], "694128752054")
		self.assertEqual(parsed["firebase_app_id"], "1:694128752054:android:73cb458256ffec891ebd17")
		self.assertEqual(parsed["firebase_api_key"], "AIzaPrimersKey")
		self.assertEqual(parsed["package_name"], "com.primers.hr")
		self.assertEqual(parsed["available_packages"], ["com.other.app", "com.primers.hr"])

		# Rejects Service Account JSON uploaded by mistake
		with self.assertRaises(ValueError) as ctx:
			fcm.parse_google_services_json(
				{
					"type": "service_account",
					"project_id": "first-mobile-test",
					"private_key": "-----BEGIN PRIVATE KEY-----",
					"client_email": "fcm@first-mobile-test.iam.gserviceaccount.com",
				}
			)
		self.assertIn("Service Account", str(ctx.exception))

		# File URL loader rejects traversal / external URLs
		with self.assertRaises(self.frappe.ValidationError):
			fcm.load_google_services_from_file_url("https://evil.example/google-services.json")
		with self.assertRaises(self.frappe.ValidationError):
			fcm.load_google_services_from_file_url("/private/files/../site_config.json")

		# File URL loader reads attached File doc cleanly
		orig_get_all = self.frappe.get_all
		orig_get_doc = self.frappe.get_doc
		self.frappe.get_all = lambda dt, **kw: [
			{"name": "FILE-001", "file_size": len(bom_bytes), "attached_to_doctype": "Primers Mobile Settings"}
		] if dt == "File" else []
		self.frappe.get_doc = lambda dt, name=None: types.SimpleNamespace(get_content=lambda: bom_bytes)
		try:
			loaded = fcm.load_google_services_from_file_url("/private/files/google-services.json")
			self.assertEqual(loaded["firebase_project_id"], "first-mobile-test")
			self.assertEqual(loaded["firebase_api_key"], "AIzaPrimersKey")
		finally:
			self.frappe.get_all = orig_get_all
			self.frappe.get_doc = orig_get_doc

	def test_settings_validate_autofills_google_services_without_overwriting_manual_edits(self):
		settings_mod = importlib.import_module(
			"primer_mobile.primer_mobile_app.doctype.primers_mobile_settings.primers_mobile_settings"
		)
		sample_bytes = json.dumps(
			{
				"project_info": {"project_number": "123456", "project_id": "demo-proj"},
				"client": [
					{
						"client_info": {
							"mobilesdk_app_id": "1:123456:android:abc",
							"android_client_info": {"package_name": "com.primers.hr"},
						},
						"api_key": [{"current_key": "AIzaDemo"}],
					}
				],
			}
		).encode("utf-8")

		orig_get_all = self.frappe.get_all
		orig_get_doc = self.frappe.get_doc
		self.frappe.get_all = lambda dt, **kw: [
			{"name": "FILE-GS", "file_size": len(sample_bytes), "attached_to_doctype": "Primers Mobile Settings"}
		] if dt == "File" else []
		self.frappe.get_doc = lambda dt, name=None: types.SimpleNamespace(get_content=lambda: sample_bytes)
		try:
			doc = settings_mod.PrimersMobileSettings()
			for attr, val in {
				"session_epoch": 1,
				"access_token_ttl_minutes": 60,
				"session_policy": "Until revoked",
				"refresh_token_ttl_days": 0,
				"max_active_devices_per_user": 2,
				"log_retention_days": 90,
				"default_radius_m": 500,
				"max_accuracy_m": 50,
				"push_concurrency": 10,
				"fcm_transport": "DIRECT",
				"map_tile_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
				"map_attribution": "© OpenStreetMap contributors",
				"firebase_google_services_file": "/private/files/google-services.json",
				"firebase_project_id": "",
				"firebase_app_id": "",
				"firebase_sender_id": "",
				"firebase_api_key": "",
			}.items():
				setattr(doc, attr, val)
			doc.has_value_changed = lambda fn: fn == "firebase_google_services_file"
			doc.validate()
			self.assertEqual(doc.firebase_project_id, "demo-proj")
			self.assertEqual(doc.firebase_sender_id, "123456")
			self.assertEqual(doc.firebase_app_id, "1:123456:android:abc")
			self.assertEqual(doc.firebase_api_key, "AIzaDemo")

			# On subsequent save where attachment didn't change, manual edit is preserved
			doc.firebase_api_key = "AIzaManualOverride"
			doc.has_value_changed = lambda fn: False
			doc.validate()
			self.assertEqual(doc.firebase_api_key, "AIzaManualOverride")
		finally:
			self.frappe.get_all = orig_get_all
			self.frappe.get_doc = orig_get_doc

	def test_bump_version_preserves_settings_modified_timestamp(self):
		config_mod = importlib.import_module("primer_mobile.core.config")

		calls = []
		orig_get_single = self.frappe.db.get_single_value
		orig_set_single = self.frappe.db.get("set_single_value")

		self.frappe.db.get_single_value = lambda dt, fn: 4
		self.frappe.db.set_single_value = lambda dt, fn, val, **kw: calls.append((dt, fn, val, kw))
		try:
			before = _RowDict({"enabled": 1, "firebase_project_id": "old", "config_version": 4})
			current = _RowDict({"doctype": "Primers Mobile Settings", "enabled": 1, "firebase_project_id": "new", "config_version": 4})
			current.as_dict = lambda: dict(current)
			before.as_dict = lambda: dict(before)
			current.get_doc_before_save = lambda: before

			config_mod.bump_version(current, "on_update")
			self.assertEqual(len(calls), 1)
			dt, fn, val, kw = calls[0]
			self.assertEqual((dt, fn, val), ("Primers Mobile Settings", "config_version", 5))
			self.assertIs(kw.get("update_modified"), False)
			self.assertEqual(current.config_version, 5)
		finally:
			self.frappe.db.get_single_value = orig_get_single
			if orig_set_single is not None:
				self.frappe.db.set_single_value = orig_set_single
			elif "set_single_value" in self.frappe.db:
				del self.frappe.db["set_single_value"]


if __name__ == "__main__":
	unittest.main()
