"""Fast standalone unit regression suite (runs offline via python -m unittest)."""

from __future__ import annotations

import hashlib
import importlib
import sys
import types
import unittest
from datetime import datetime, timezone


def _install_frappe_stub():
	"""Install a minimal frappe stub so pure core helpers can be imported and tested offline."""
	if "frappe" in sys.modules and (getattr(sys.modules["frappe"], "__file__", None) or getattr(sys.modules["frappe"], "_is_pm_stub", False)):
		return False  # real frappe or existing stub already present

	frappe = types.ModuleType("frappe")
	frappe._is_pm_stub = True

	class _Dict(dict):
		def __getattr__(self, k):
			return self.get(k)

		def __setattr__(self, k, v):
			self[k] = v

	class AuthenticationError(Exception):
		pass

	class PermissionError(Exception):
		pass

	class ValidationError(Exception):
		pass

	class DoesNotExistError(Exception):
		pass

	class TooManyRequestsError(Exception):
		pass

	frappe._dict = _Dict
	frappe.AuthenticationError = AuthenticationError
	frappe.PermissionError = PermissionError
	frappe.ValidationError = ValidationError
	frappe.DoesNotExistError = DoesNotExistError
	frappe.TooManyRequestsError = TooManyRequestsError
	frappe._ = lambda msg, *a, **kw: msg
	frappe.local = _Dict(
		response=_Dict(),
		session=_Dict(user="emp@example.com"),
		form_dict=_Dict(),
		lang="ar",
	)
	frappe.session = frappe.local.session
	frappe.request = _Dict(path="/api/method/primer_mobile.api.v1.hr.get_home")
	frappe.flags = _Dict(in_test=False)
	frappe.whitelist = lambda *a, **kw: (lambda fn: fn)
	frappe.throw = lambda msg, exc=ValidationError, **kw: (_ for _ in ()).throw(exc(msg))
	frappe.generate_hash = lambda length=16: ("a" * length)[:length]
	frappe.scrub = lambda s: str(s).strip().lower().replace(" ", "_").replace("-", "_")
	frappe.log_error = lambda *a, **kw: None
	frappe.get_request_header = lambda name, default=None: default
	frappe.has_permission = lambda *a, **kw: False
	frappe.get_roles = lambda *a, **kw: ["Employee"]
	frappe.enqueue = lambda *a, **kw: None
	frappe.cache = _Dict(get_value=lambda k: None, set_value=lambda k, v, **kw: None, delete_value=lambda k: None)
	frappe.db = _Dict(
		exists=lambda *a, **kw: False,
		get_value=lambda *a, **kw: None,
		get_single_value=lambda *a, **kw: None,
		set_value=lambda *a, **kw: None,
		delete=lambda *a, **kw: None,
		escape=lambda v: f"'{v}'",
		count=lambda *a, **kw: 0,
		has_column=lambda *a, **kw: False,
		table_exists=lambda *a, **kw: True,
		commit=lambda: None,
		sql=lambda *a, **kw: [],
	)
	frappe.get_all = lambda *a, **kw: []
	frappe.get_list = lambda *a, **kw: []
	frappe.get_doc = lambda *a, **kw: _Dict(insert=lambda **ikw: _Dict(name="CHK-001", time=datetime.now(), log_type="IN"), set=lambda *sa, **sk: None, save=lambda **skw: None, flags=_Dict())
	frappe.get_single = lambda *a, **kw: frappe.get_doc()
	frappe.get_cached_doc = lambda *a, **kw: frappe.get_doc()
	frappe.reload_doc = lambda *a, **kw: None
	frappe.get_meta = lambda *a, **kw: _Dict(has_field=lambda fn: True)

	utils = types.ModuleType("frappe.utils")
	utils.cint = lambda v, default=0: int(float(v)) if v not in (None, "") else default
	utils.flt = lambda v, precision=None: float(v) if v not in (None, "") else 0.0
	utils.now_datetime = lambda: datetime(2026, 12, 5, 10, 0, 0)
	utils.nowdate = lambda: "2026-12-05"
	utils.getdate = lambda v=None: datetime.strptime(str(v)[:10], "%Y-%m-%d").date() if v else datetime(2026, 12, 5).date()
	utils.get_datetime = lambda v=None: (
		v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
	)
	utils.add_to_date = lambda dt, **kw: dt
	utils.add_days = lambda dt, days=0: dt
	utils.get_system_timezone = lambda: "Africa/Cairo"
	utils.get_url = lambda *a, **kw: "https://primers.cloud"
	import re as _re
	utils.strip_html = lambda text: _re.sub(r"<[^>]+>", "", str(text or ""))

	if "requests" not in sys.modules:
		req_mod = types.ModuleType("requests")
		req_mod.Response = object
		req_mod.Session = object
		req_adp = types.ModuleType("requests.adapters")
		req_adp.HTTPAdapter = lambda *a, **kw: None
		req_mod.adapters = req_adp
		sys.modules["requests"] = req_mod
		sys.modules["requests.adapters"] = req_adp

	model_mod = types.ModuleType("frappe.model")
	doc_mod = types.ModuleType("frappe.model.document")
	doc_mod.Document = object

	frappe.utils = utils
	frappe.model = model_mod
	sys.modules["frappe"] = frappe
	sys.modules["frappe.utils"] = utils
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = doc_mod
	return True


class TestUnitRegressionV3(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls._stub_installed = _install_frappe_stub()

	def test_auth_digest_and_form_dict_preservation(self):
		auth_mod = importlib.import_module("primer_mobile.core.auth")
		digest = auth_mod._digest("secret-token")
		self.assertEqual(digest, hashlib.sha256(b"secret-token").hexdigest())
		self.assertGreaterEqual(auth_mod.REFRESH_GRACE_SECONDS, 60)

	def test_checkin_haversine_and_geofence_validation(self):
		frappe = sys.modules["frappe"]
		checkin_mod = importlib.import_module("primer_mobile.core.checkin")

		# Zero distance at identical point
		self.assertAlmostEqual(checkin_mod._distance_meters(30.0444, 31.2357, 30.0444, 31.2357), 0.0, places=3)
		# ~180km between Cairo and Alexandria
		d = checkin_mod._distance_meters(30.0444, 31.2357, 31.2001, 29.9187)
		self.assertTrue(160000 < d < 210000)

		# Mocked location array of Mobile Location records
		hq = frappe._dict(
			name="LOC-HQ",
			location_name="HQ",
			latitude=30.0444,
			longitude=31.2357,
			radius_meters=500,
			valid_from=None,
			valid_to=None,
		)
		orig_get_all = frappe.get_all
		frappe.get_all = lambda *a, **kw: [hq]
		try:
			loc_id, dist, details = checkin_mod._validate_location(
				{"checkin_mode": "GEOFENCE", "locations": ["LOC-HQ"]},
				{"name": "EMP-001"},
				30.0445,
				31.2358,
			)
			self.assertEqual(loc_id, "LOC-HQ")
			self.assertLess(dist, 50)
			self.assertEqual(details["radius_m"], 500.0)

			# Outside geofence raises OUTSIDE_GEOFENCE
			with self.assertRaises(ValueError) as ctx:
				checkin_mod._validate_location(
					{"checkin_mode": "GEOFENCE", "locations": ["LOC-HQ"]},
					{"name": "EMP-001"},
					30.1000,
					31.3000,
				)
			self.assertEqual(str(ctx.exception), "OUTSIDE_GEOFENCE")

			# ANYWHERE_WITH_GPS allows check-in anywhere
			loc2, dist2, _ = checkin_mod._validate_location(
				{"checkin_mode": "ANYWHERE_WITH_GPS", "locations": ["LOC-HQ"]},
				{"name": "EMP-001"},
				30.1000,
				31.3000,
			)
			self.assertIsNone(loc2)
			self.assertGreater(dist2, 500)
		finally:
			frappe.get_all = orig_get_all

	def test_checkin_policy_shape_and_feature_aliases(self):
		access_mod = importlib.import_module("primer_mobile.core.access")
		checkin_mod = importlib.import_module("primer_mobile.core.checkin")

		policy = access_mod.get_checkin_policy(
			{
				"name": "Default",
				"checkin_mode": "GEOFENCE",
				"require_selfie": 1,
				"require_reason": 0,
				"block_mock_location": 1,
				"max_gps_accuracy_meters": 50,
				"minimum_interval_minutes": 2,
				"locations": [{"location": "LOC-HQ"}],
			}
		)
		self.assertTrue(policy["enforce_geofence"])
		self.assertTrue(policy["requires_selfie"])
		self.assertEqual(policy["max_gps_accuracy_meters"], 50)
		self.assertEqual(policy["locations"], ["LOC-HQ"])

		frappe = sys.modules["frappe"]
		orig_get_all = frappe.get_all
		frappe.get_all = lambda *a, **kw: [
			frappe._dict(feature_key="hr_checkin", route_key="hr_checkin", release_state="AVAILABLE", always_allowed=1)
		]
		try:
			self.assertTrue(checkin_mod._feature_available({"name": "Default", "features": []}, "checkin"))
		finally:
			frappe.get_all = orig_get_all

	def test_unauthorized_user_blocked_from_module_doc_view(self):
		frappe = sys.modules["frappe"]
		modules_mod = importlib.import_module("primer_mobile.api.v1.modules")
		orig_has_perm = frappe.has_permission
		orig_exists = frappe.db.exists
		orig_get_doc = frappe.get_doc
		orig_get_all = frappe.get_all

		frappe.local.mobile_session = frappe._dict(user="no_perm@example.com", device="DEV-1")
		frappe.db.exists = lambda dt, name=None: dt == "Mobile Doc Config" or dt == "DocType"
		frappe.get_all = lambda *a, **kw: [
			frappe._dict(name="Standard", enabled=1, priority=100, assignments=[])
		]
		frappe.get_doc = lambda dt, name=None: frappe._dict(
			name="sales_invoice",
			config_key="sales_invoice",
			view_type="DocType",
			target_doctype="Sales Invoice",
			enabled=1,
			release_state="AVAILABLE",
			required_feature=None,
			assignments=[frappe._dict(applies_to="Everyone")],
			features=[],
		)
		frappe.has_permission = lambda dt, ptype="read", **kw: False
		try:
			with self.assertRaises(frappe.PermissionError):
				modules_mod.list_docs(doc_key="sales_invoice")
		finally:
			frappe.has_permission = orig_has_perm
			frappe.db.exists = orig_exists
			frappe.get_doc = orig_get_doc
			frappe.get_all = orig_get_all

	def test_quiet_hours_and_dedup_key(self):
		frappe = sys.modules["frappe"]
		disp = importlib.import_module("primer_mobile.notifications.dispatcher")
		notif = frappe._dict(
			category="leave_status",
			reference_doctype="Leave Application",
			reference_name="HR-LAP-001",
			notification_type="status_update",
		)
		k1 = disp._build_dedup_key("DEV-1", notif)
		k2 = disp._build_dedup_key("DEV-1", notif)
		self.assertEqual(k1, k2)
		self.assertEqual(len(k1), 64)

		orig_get_value = frappe.db.get_value
		frappe.db.get_value = lambda *a, **kw: None
		try:
			self.assertFalse(disp._in_quiet_hours("user@example.com", "DEV-1"))
		finally:
			frappe.db.get_value = orig_get_value

	def test_phase2_migration_idempotent_and_checkbox_sync(self):
		frappe = sys.modules["frappe"]
		patch_mod = importlib.import_module("primer_mobile.patches.v1_2_simplify_v3")
		access_mod = importlib.import_module("primer_mobile.core.access")
		meta = frappe._dict(has_field=lambda fn: True)
		frappe.get_meta = lambda dt: meta
		# Double-run must not raise even with empty DB stubs
		patch_mod.execute()
		patch_mod.execute()

		# Verify GEOFENCE_STRICT / FIELD normalization
		self.assertEqual(access_mod.normalize_checkin_mode("GEOFENCE_STRICT"), "GEOFENCE")
		self.assertEqual(access_mod.normalize_checkin_mode("FIELD"), "ANYWHERE_WITH_GPS")
		self.assertEqual(access_mod.normalize_checkin_mode("ANY_WITH_LOCATION"), "ANYWHERE_WITH_GPS")
		self.assertEqual(access_mod.normalize_checkin_mode("ANY_WITH_REASON"), "ANYWHERE_WITH_REASON")

	def test_phase3_auth_cache_hit_and_invalidation(self):
		frappe = sys.modules["frappe"]
		auth_mod = importlib.import_module("primer_mobile.core.auth")
		mem: dict[str, object] = {}
		orig_cache = frappe.cache
		orig_header = frappe.get_request_header
		orig_get_cached = frappe.get_cached_doc
		orig_set_user = getattr(frappe, "set_user", None)
		orig_get_value = frappe.db.get_value
		orig_set_value = frappe.db.set_value

		tok = "secret_token_value"
		tok_hash = auth_mod._digest(tok)
		mem[f"pm:auth:{tok_hash}"] = {
			"name": "MDEV-01",
			"user": "emp@example.com",
			"device_id": "DEV-01",
			"enabled": 1,
			"status": "ACTIVE",
			"access_expires_at": "2030-01-01 00:00:00",
			"session_epoch": 1,
			"last_seen_at": "2026-12-05 09:59:00",
		}
		frappe.cache = frappe._dict(
			get_value=lambda k: mem.get(k),
			set_value=lambda k, v, **kw: mem.__setitem__(k, v),
			delete_value=lambda k: mem.pop(k, None),
		)
		frappe.get_request_header = lambda k, default=None: f"Bearer {tok}" if k == "Authorization" else ("DEV-01" if k == "X-Device-Id" else default)
		frappe.get_cached_doc = lambda dt, name=None: frappe._dict(session_epoch=1)
		frappe.set_user = lambda u: setattr(frappe.session, "user", u)
		# Fail DB lookup if called on cache hit
		frappe.db.get_value = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("DB queried on cache hit!"))
		frappe.db.set_value = lambda *a, **kw: None
		try:
			auth_mod.authenticate_mobile_bearer()
			self.assertEqual(frappe.local.mobile_session["device"], "MDEV-01")

			# Invalidating cache clears Redis key
			auth_mod.invalidate_token_cache(tok_hash)
			self.assertNotIn(f"pm:auth:{tok_hash}", mem)
		finally:
			frappe.cache = orig_cache
			frappe.get_request_header = orig_header
			frappe.get_cached_doc = orig_get_cached
			frappe.set_user = orig_set_user
			frappe.db.get_value = orig_get_value
			frappe.db.set_value = orig_set_value

	def test_phase3_notify_users_chunks_200(self):
		frappe = sys.modules["frappe"]
		disp = importlib.import_module("primer_mobile.notifications.dispatcher")
		calls = []
		orig_enqueue = frappe.enqueue
		frappe.enqueue = lambda method, **kw: calls.append((method, kw.get("queue"), len(kw.get("users", []))))
		try:
			users = [f"u{i}@example.com" for i in range(450)] + ["u0@example.com"]
			res = disp.notify_users(users, "Title", "Body")
			self.assertEqual(res["total_users"], 450)
			self.assertEqual(res["queued_chunks"], 3)
			self.assertEqual([c[2] for c in calls], [200, 200, 50])
			self.assertTrue(all(c[1] == "long" for c in calls))
		finally:
			frappe.enqueue = orig_enqueue

	def test_phase3_admin_get_health_and_batched_purge(self):
		frappe = sys.modules["frappe"]
		admin_mod = importlib.import_module("primer_mobile.api.v1.admin")
		purge_mod = importlib.import_module("primer_mobile.tasks.purge")

		mem = {}
		orig_cache = frappe.cache
		orig_roles = frappe.get_roles
		orig_get_cached = frappe.get_cached_doc
		orig_count = frappe.db.count
		orig_get_all = frappe.get_all
		orig_delete = frappe.db.delete
		orig_commit = frappe.db.commit

		frappe.cache = frappe._dict(
			get_value=lambda k: mem.get(k),
			set_value=lambda k, v, **kw: mem.__setitem__(k, v),
			delete_value=lambda k: mem.__popitem__ if False else mem.pop(k, None),
		)
		frappe.get_roles = lambda: ["System Manager"]
		frappe.get_cached_doc = lambda dt, name=None: frappe._dict(
			enabled=1,
			default_profile="All",
			firebase_project_id="proj-1",
			get_password=lambda k: '{"type":"service_account"}',
		)
		frappe.db.count = lambda dt, filters=None: 5
		deleted_batches = []
		commits = []

		batch_calls = [0]

		def _fake_get_all(doctype, filters=None, pluck=None, limit_page_length=None, **kw):
			batch_calls[0] += 1
			if batch_calls[0] == 1:
				return ["ROW-1", "ROW-2"]
			return []

		frappe.get_all = _fake_get_all
		frappe.db.delete = lambda dt, flt: deleted_batches.append((dt, flt))
		frappe.db.commit = lambda: commits.append(1)
		try:
			health = admin_mod.get_health()
			self.assertTrue(health["ok"])
			self.assertTrue(health["metrics"]["redis_ok"])
			self.assertGreaterEqual(len(health["checks"]), 5)

			deleted = purge_mod._delete_in_batches("Mobile Log", {"modified": ["<", "2026-01-01"]}, chunk_size=2)
			self.assertEqual(deleted, 2)
			self.assertEqual(len(commits), 1)
			self.assertEqual(len(deleted_batches), 1)
		finally:
			frappe.cache = orig_cache
			frappe.get_roles = orig_roles
			frappe.get_cached_doc = orig_get_cached
			frappe.db.count = orig_count
			frappe.get_all = orig_get_all
			frappe.db.delete = orig_delete
			frappe.db.commit = orig_commit

	def test_phase3_checkin_idempotency_short_circuit(self):
		frappe = sys.modules["frappe"]
		checkin_mod = importlib.import_module("primer_mobile.core.checkin")
		orig_cache = frappe.cache
		expected = {
			"accepted": True,
			"employee_checkin": "EMP-CHK-99",
			"time": "2026-12-05 09:00:00",
			"log_type": "IN",
			"matched_location": "LOC-HQ",
			"distance_meters": 5.0,
		}
		frappe.cache = frappe._dict(
			get_value=lambda k: expected if k == "pm:idem:emp@example.com:IDEM-1" else None,
			set_value=lambda *a, **kw: None,
			delete_value=lambda *a, **kw: None,
		)
		try:
			out = checkin_mod.checkin("emp@example.com", "DEV-1", 30.0, 31.0, idempotency_key="IDEM-1")
			self.assertEqual(out["employee_checkin"], "EMP-CHK-99")
		finally:
			frappe.cache = orig_cache

	def test_phase4_public_handshake_additive_fields(self):
		frappe = sys.modules["frappe"]
		public_mod = importlib.import_module("primer_mobile.api.v1.public")
		orig_get_cached = frappe.get_cached_doc
		frappe.get_cached_doc = lambda dt, name=None: frappe._dict(
			enabled=1,
			maintenance_mode=0,
			api_version=1,
			min_version_code=1,
			latest_version_code=1,
			latest_version_name="1.0.0",
			force_update=0,
			app_display_name="Primers HR",
			company_logo="/files/logo.png",
		)
		try:
			res = public_mod.handshake(app_version_code=1)
			self.assertEqual(res["status"], "OK")
			self.assertEqual(res["canonical_url"], "https://primers.cloud")
			self.assertEqual(res["company_name"], "Primers HR")
			self.assertEqual(res["logo_url"], "/files/logo.png")
		finally:
			frappe.get_cached_doc = orig_get_cached

	def test_phase5_location_applies_to_and_radius_bounds(self):
		frappe = sys.modules["frappe"]
		checkin_mod = importlib.import_module("primer_mobile.core.checkin")
		loc_mod = importlib.import_module(
			"primer_mobile.primer_mobile_app.doctype.mobile_location.mobile_location"
		)
		doc = loc_mod.MobileLocation()
		doc.location = None
		doc.latitude = 30.0444
		doc.longitude = 31.2357
		doc.radius_meters = 0
		doc.enabled = 1
		doc.valid_from = None
		doc.valid_to = None
		doc.validate()
		self.assertEqual(doc.radius_meters, 500)

		doc.radius_meters = 20
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

		orig_get_all = frappe.get_all
		locs = [
			frappe._dict(
				name="LOC-BR",
				location_name="Alex Branch",
				latitude=30.0444,
				longitude=31.2357,
				radius_meters=500,
				valid_from=None,
				valid_to=None,
				applies_to="Branch",
				branch="Alex",
				department=None,
			),
			frappe._dict(
				name="LOC-EMP",
				location_name="VIP Site",
				latitude=30.0444,
				longitude=31.2357,
				radius_meters=500,
				valid_from=None,
				valid_to=None,
				applies_to="Specific employees",
				branch=None,
				department=None,
			),
		]

		def _fake_get_all(doctype, filters=None, pluck=None, **kw):
			if doctype == "Mobile Location":
				return locs
			if doctype == "Mobile Location Employee":
				return ["LOC-EMP"]
			return []

		frappe.get_all = _fake_get_all
		try:
			loc_id, dist, details = checkin_mod._validate_location(
				{"checkin_mode": "GEOFENCE", "locations": []},
				{"name": "EMP-01", "branch": "Cairo", "department": "Sales"},
				30.0444,
				31.2357,
			)
			self.assertEqual(loc_id, "LOC-EMP")
			self.assertEqual(details["location_name"], "VIP Site")
			self.assertEqual(details["radius_m"], 500.0)
		finally:
			frappe.get_all = orig_get_all

	def test_phase5_checkin_returns_osm_maps_link(self):
		frappe = sys.modules["frappe"]
		checkin_mod = importlib.import_module("primer_mobile.core.checkin")
		orig_get_value = frappe.db.get_value
		orig_get_all = frappe.get_all
		orig_get_list = frappe.get_list
		orig_get_cached = frappe.get_cached_doc
		orig_has_col = frappe.db.has_column

		profile_data = {
			"name": "Default",
			"enabled": 1,
			"priority": 1,
			"checkin_mode": "ANYWHERE_WITH_REASON",
			"require_reason": 0,
			"require_selfie": 0,
			"block_mock_location": 1,
			"max_gps_accuracy_meters": 50,
			"feat_checkin": 1,
			"features": [frappe._dict(feature="hr_checkin")],
			"locations": [],
			"assignments": [frappe._dict(applies_to="Everyone")],
		}
		profile_doc = frappe._dict(**profile_data, as_dict=lambda: profile_data)
		frappe.get_cached_doc = lambda dt, name=None: profile_doc
		frappe.get_all = lambda dt, **kw: (
			[frappe._dict(name="Default", priority=1)]
			if dt == "Mobile Access Profile"
			else (
				[frappe._dict(parent="Default", applies_to="Everyone", target="", idx=1)]
				if dt == "Mobile Profile Assignment"
				else (
					[frappe._dict(feature_key="hr_checkin", route_key="hr_checkin", release_state="AVAILABLE", always_allowed=1)]
					if dt == "Mobile Feature"
					else (
						[{"name": "EMP-1", "employee_name": "Ali", "branch": "Cairo", "department": "Ops", "company": "Primers", "status": "Active"}]
						if dt == "Employee"
						else []
					)
				)
			)
		)
		frappe.get_list = lambda dt, **kw: (
			[{"name": "EMP-1", "employee_name": "Ali", "branch": "Cairo", "department": "Ops", "company": "Primers", "status": "Active"}]
			if dt == "Employee"
			else []
		)
		frappe.db.get_value = lambda dt, flt, fn=None, **kw: 1 if dt == "User" else ("MDEV-1" if dt == "Mobile Device" else None)
		frappe.db.has_column = lambda dt, fn: True
		try:
			out = checkin_mod.checkin("emp@example.com", "DEV-1", 30.0444, 31.2357, reason="Customer visit")
			self.assertTrue(out["accepted"], f"Expected accepted checkin, got: {out}")
			self.assertIn("openstreetmap.org/?mlat=30.0444000&mlon=31.2357000", out["maps_link"])
		finally:
			frappe.db.get_value = orig_get_value
			frappe.get_all = orig_get_all
			frappe.get_list = orig_get_list
			frappe.get_cached_doc = orig_get_cached
			frappe.db.has_column = orig_has_col

	def test_phase6_doc_config_blacklist_and_pdf_perm(self):
		frappe = sys.modules["frappe"]
		cfg_mod = importlib.import_module(
			"primer_mobile.primer_mobile_app.doctype.mobile_doc_config.mobile_doc_config"
		)
		modules_mod = importlib.import_module("primer_mobile.api.v1.modules")

		orig_exists = frappe.db.exists
		frappe.db.exists = lambda dt, name=None: True
		try:
			doc = cfg_mod.MobileDocConfig()
			doc.view_type = "DocType"
			doc.target_doctype = "User"
			doc.title_field = "full_name"
			doc.detail_fields = "email, api_secret"
			with self.assertRaises(frappe.ValidationError):
				doc.validate()

			doc.detail_fields = "email, full_name"
			doc.doc_fields = [frappe._dict(fieldname="firebase_service_account")]
			with self.assertRaises(frappe.ValidationError):
				doc.validate()

			# Valid config passes
			doc.doc_fields = [frappe._dict(fieldname="email")]
			doc.validate()
		finally:
			frappe.db.exists = orig_exists

		# get_pdf rejects unauthorized user
		orig_has_perm = frappe.has_permission
		orig_get_doc = frappe.get_doc
		orig_get_all = frappe.get_all
		frappe.local.mobile_session = frappe._dict(user="emp@example.com", device="DEV-1")
		frappe.db.exists = lambda dt, name=None: True
		frappe.get_all = lambda *a, **kw: [frappe._dict(name="Standard", enabled=1, priority=1, assignments=[])]
		frappe.get_doc = lambda dt, name=None: frappe._dict(
			name="sales_invoice",
			config_key="sales_invoice",
			view_type="DocType",
			target_doctype="Sales Invoice",
			enabled=1,
			release_state="AVAILABLE",
			required_feature=None,
			assignments=[frappe._dict(applies_to="Everyone")],
			features=[],
		)
		frappe.has_permission = lambda *a, **kw: False
		try:
			with self.assertRaises(frappe.PermissionError):
				modules_mod.get_pdf(doc_key="sales_invoice", name="SINV-001")
		finally:
			frappe.has_permission = orig_has_perm
			frappe.get_doc = orig_get_doc
			frappe.get_all = orig_get_all
			frappe.db.exists = orig_exists

	def test_phase8_mission_permissions_and_total_expenses(self):
		frappe = sys.modules["frappe"]
		mm_mod = importlib.import_module(
			"primer_mobile.primer_mobile_app.doctype.mobile_mission.mobile_mission"
		)

		orig_roles = frappe.get_roles
		orig_get_value = frappe.db.get_value
		frappe.get_roles = lambda u=None: ["Employee"]
		frappe.db.get_value = lambda dt, flt, fn=None, **kw: "EMP-01" if dt == "Employee" else None
		try:
			cond = mm_mod.get_permission_query_conditions("emp@example.com")
			self.assertIn("EMP-01", cond)
			self.assertTrue(mm_mod.has_permission({"employee": "EMP-01"}, user="emp@example.com"))
			self.assertFalse(mm_mod.has_permission({"employee": "EMP-02"}, user="emp@example.com"))
		finally:
			frappe.get_roles = orig_roles
			frappe.db.get_value = orig_get_value

		doc = mm_mod.MobileMission()
		doc.from_time = "09:00:00"
		doc.to_time = "17:00:00"
		doc.expenses = [frappe._dict(amount=120.5), frappe._dict(amount=79.5)]
		doc.validate()
		self.assertEqual(doc.total_expenses, 200.0)

	def test_phase8_outdoor_checkin_mission_bypass(self):
		frappe = sys.modules["frappe"]
		checkin_mod = importlib.import_module("primer_mobile.core.checkin")
		orig_exists = frappe.db.exists
		orig_get_value = frappe.db.get_value
		orig_get_all = frappe.get_all
		orig_get_list = frappe.get_list
		orig_get_cached = frappe.get_cached_doc
		orig_get_doc = frappe.get_doc
		orig_has_col = frappe.db.has_column

		profile_data = {
			"name": "Strict",
			"enabled": 1,
			"priority": 1,
			"checkin_mode": "GEOFENCE_STRICT",
			"require_reason": 0,
			"require_selfie": 0,
			"block_mock_location": 1,
			"max_gps_accuracy_meters": 50,
			"feat_checkin": 1,
			"features": [frappe._dict(feature="hr_checkin")],
			"locations": [],
			"assignments": [frappe._dict(applies_to="Everyone")],
		}
		profile_doc = frappe._dict(**profile_data, as_dict=lambda: profile_data)
		frappe.get_cached_doc = lambda dt, name=None: profile_doc
		frappe.db.exists = lambda dt, name=None: dt == "Mobile Mission" and name == "MM-2026-00001"
		frappe.db.get_value = lambda dt, flt, fn=None, **kw: 1 if dt == "User" else ("MDEV-1" if dt == "Mobile Device" else None)
		frappe.db.has_column = lambda dt, fn: True
		frappe.get_all = lambda dt, **kw: (
			[frappe._dict(name="Strict", priority=1)]
			if dt == "Mobile Access Profile"
			else (
				[frappe._dict(parent="Strict", applies_to="Everyone", target="", idx=1)]
				if dt == "Mobile Profile Assignment"
				else (
					[frappe._dict(feature_key="hr_checkin", route_key="hr_checkin", release_state="AVAILABLE", always_allowed=1)]
					if dt == "Mobile Feature"
					else (
						[{"name": "EMP-1", "employee_name": "Ali", "branch": "Cairo", "department": "Ops", "company": "Primers", "status": "Active"}]
						if dt == "Employee"
						else []
					)
				)
			)
		)
		frappe.get_list = lambda dt, **kw: (
			[{"name": "EMP-1", "employee_name": "Ali", "branch": "Cairo", "department": "Ops", "company": "Primers", "status": "Active"}]
			if dt == "Employee"
			else []
		)
		frappe.get_doc = lambda dt, name=None: (
			frappe._dict(name="MM-2026-00001", employee="EMP-1", status="In Progress", allow_outdoor_checkin=1)
			if dt == "Mobile Mission"
			else orig_get_doc(dt, name)
		)
		try:
			out = checkin_mod.checkin("emp@example.com", "DEV-1", 30.0444, 31.2357, mission="MM-2026-00001")
			self.assertTrue(out["accepted"], f"Expected mission bypass accepted, got: {out}")
			self.assertEqual(out["mission"], "MM-2026-00001")
		finally:
			frappe.db.exists = orig_exists
			frappe.db.get_value = orig_get_value
			frappe.get_all = orig_get_all
			frappe.get_list = orig_get_list
			frappe.get_cached_doc = orig_get_cached
			frappe.get_doc = orig_get_doc
			frappe.db.has_column = orig_has_col

	def test_all_doctypes_have_arabic_descriptions_and_workspace_card_breaks(self):
		import glob
		import json
		import os

		app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
		dt_paths = sorted(glob.glob(os.path.join(app_dir, "primer_mobile_app", "doctype", "*", "*.json")))
		self.assertGreaterEqual(len(dt_paths), 30)

		expected_help_banner_dts = {
			"Mobile Access Profile",
			"Mobile Location",
			"Mobile Doc Config",
			"Mobile Mission",
			"Mobile Mission Type",
			"Mobile Device",
			"Mobile Log",
			"Mobile Notification",
			"Mobile Notification Category",
			"Mobile Approval Source",
			"Mobile User Settings",
			"Mobile Feature",
			"Mobile KPI",
		}
		valid_dt_names = set()
		for p in dt_paths:
			with open(p, encoding="utf-8") as f:
				data = json.load(f)
			dt_name = data.get("name")
			valid_dt_names.add(dt_name)
			self.assertTrue(data.get("description"), f"Missing description on DocType {dt_name}")
			self.assertGreaterEqual(str(data.get("modified") or ""), "2026-12-06", f"Stale modified on {dt_name}")
			if not data.get("istable") and not data.get("issingle"):
				self.assertTrue(data.get("autoname"), f"Missing autoname on {dt_name}")
			if dt_name in expected_help_banner_dts:
				self.assertEqual(data["field_order"][0], "help_intro", f"Missing leading help_intro on {dt_name}")
				self.assertEqual(data["fields"][0]["fieldtype"], "HTML")

		ws_path = os.path.join(app_dir, "primer_mobile_app", "workspace", "primers_mobile", "primers_mobile.json")
		with open(ws_path, encoding="utf-8") as f:
			ws = json.load(f)
		card_names_in_content = {
			block["data"]["card_name"]
			for block in json.loads(ws["content"])
			if block.get("type") == "card"
		}
		card_breaks = [lnk for lnk in ws["links"] if lnk.get("type") == "Card Break"]
		self.assertGreaterEqual(len(card_breaks), 5)
		self.assertEqual({cb["label"] for cb in card_breaks}, card_names_in_content)
		for cb in card_breaks:
			self.assertTrue(cb.get("description"), f"Missing Card Break description on {cb['label']}")

		# Check link_count matches actual Links following each Card Break, and no plural target exists
		cur_cb = None
		cur_count = 0
		for lnk in ws["links"]:
			if lnk.get("type") == "Card Break":
				if cur_cb is not None:
					self.assertEqual(cur_cb["link_count"], cur_count, f"Mismatch link_count for {cur_cb['label']}")
				cur_cb = lnk
				cur_count = 0
			elif lnk.get("type") == "Link":
				cur_count += 1
				target = lnk.get("link_to")
				if target != "Employee Checkin":
					self.assertIn(target, valid_dt_names, f"Invalid Workspace link target: {target}")
		if cur_cb is not None:
			self.assertEqual(cur_cb["link_count"], cur_count, f"Mismatch link_count for {cur_cb['label']}")

		js_path = os.path.join(app_dir, "public", "js", "primer_mobile.js")
		self.assertTrue(os.path.exists(js_path))
		with open(js_path, encoding="utf-8") as f:
			js_src = f.read()
		self.assertIn('"mobile-logs": "mobile-log"', js_src)

		sync_patch = importlib.import_module("primer_mobile.patches.v1_6_sync_workspace_and_doctypes")
		sync_patch.execute()
		sync_patch.execute()

	def test_missions_no_false_403_and_dual_workflow_lock(self):
		frappe = sys.modules["frappe"]
		missions_mod = importlib.import_module("primer_mobile.api.v1.missions")
		mm_cls = importlib.import_module("primer_mobile.primer_mobile_app.doctype.mobile_mission.mobile_mission").MobileMission

		orig_get_cached = frappe.get_cached_doc
		orig_get_all = frappe.get_all
		orig_get_doc = frappe.get_doc
		orig_exists = frappe.db.exists
		orig_get_value = frappe.db.get_value
		orig_roles = frappe.get_roles
		orig_user = frappe.session.user

		# Case 1: missions_enabled=None on legacy settings row must NOT throw 403
		frappe.get_cached_doc = lambda dt, name=None: frappe._dict(enabled=1, missions_enabled=None)
		frappe.local.mobile_session = frappe._dict(user="emp@example.com", device="DEV-1")
		missions_mod._require_missions_enabled()

		# Case 2: Employee creates Pending Approval mission request -> edits -> manager approves -> edit blocked (403)
		store: dict[str, object] = {}
		frappe.session.user = "emp@example.com"
		frappe.get_roles = lambda u=None: ["Employee"]
		frappe.get_all = lambda dt, **kw: (
			[{"name": "EMP-1", "employee_name": "Ali", "branch": "Cairo", "department": "Ops", "company": "Primers", "status": "Active"}]
			if (dt == "Employee" and kw.get("filters", {}).get("user_id") == "emp@example.com")
			else (
				[{"name": "EMP-MGR", "employee_name": "Manager", "status": "Active"}]
				if (dt == "Employee" and kw.get("filters", {}).get("user_id") == "mgr@example.com")
				else []
			)
		)
		frappe.db.get_value = lambda dt, name=None, fieldname=None, **kw: (
			{"leave_approver": "mgr@example.com", "reports_to": None}
			if dt == "Employee"
			else None
		)
		frappe.db.exists = lambda dt, name=None: dt == "Mobile Mission" and name in store

		def _fake_get_doc(dt, name=None):
			if isinstance(dt, dict):
				d = mm_cls()
				for k, v in dt.items():
					setattr(d, k, v)
				d.name = "MM-2026-00009"
				d.is_new = lambda: False
				d.flags = frappe._dict()
				d.insert = lambda **ikw: store.__setitem__(d.name, d) or d
				d.save = lambda **skw: d.validate()
				return d
			if dt == "Mobile Mission" and isinstance(name, str) and name in store:
				return store[name]
			return orig_get_doc(dt, name)

		frappe.get_doc = _fake_get_doc
		try:
			res = missions_mod.create_mission_request(
				title="زيارة عميل المعادي",
				mission_date="2026-12-06",
				from_time="10:00",
				to_time="13:00",
				notes="تسليم عرض السعر",
				expenses=[{"expense_type": "Fuel", "amount": 150}],
			)
			self.assertTrue(res["ok"])
			m = res["mission"]
			self.assertEqual(m["request_source"], "Employee Request")
			self.assertEqual(m["approval_status"], "Pending Approval")
			self.assertEqual(m["approver"], "mgr@example.com")
			self.assertTrue(m["can_edit"])

			# Edit allowed while pending
			upd = missions_mod.update_mission_request("MM-2026-00009", title="زيارة عميل المعادي - معدّل", to_time="14:00")
			self.assertEqual(upd["mission"]["title"], "زيارة عميل المعادي - معدّل")

			# Manager approves -> mission becomes Approved & Locked for employee
			frappe.session.user = "mgr@example.com"
			app_res = missions_mod.approve_mission("MM-2026-00009")
			self.assertEqual(app_res["mission"]["approval_status"], "Approved")
			self.assertTrue(app_res["mission"]["is_locked_for_employee"])

			# Employee cannot edit after approval
			frappe.session.user = "emp@example.com"
			with self.assertRaises(frappe.PermissionError):
				missions_mod.update_mission_request("MM-2026-00009", title="محاولة تعديل")
		finally:
			frappe.get_cached_doc = orig_get_cached
			frappe.get_all = orig_get_all
			frappe.get_doc = orig_get_doc
			frappe.db.exists = orig_exists
			frappe.db.get_value = orig_get_value
			frappe.get_roles = orig_roles
			frappe.session.user = orig_user

	def test_modules_get_doc_checkbox_yes_and_omit_unchecked(self):
		frappe = sys.modules["frappe"]
		modules_mod = importlib.import_module("primer_mobile.api.v1.modules")
		orig_exists = frappe.db.exists
		orig_get_doc = frappe.get_doc
		orig_get_cached = frappe.get_cached_doc
		orig_get_value = frappe.db.get_value
		orig_get_all = frappe.get_all
		orig_has_perm = frappe.has_permission
		orig_get_meta = frappe.get_meta
		orig_roles = frappe.get_roles

		frappe.local.mobile_session = frappe._dict(user="emp@example.com", device="DEV-1")
		frappe.local.lang = "ar"
		frappe.get_roles = lambda: ["Sales User"]
		frappe.has_permission = lambda *a, **kw: True
		frappe.db.exists = lambda *a, **kw: True
		frappe.db.get_value = lambda dt, flt, fn=None, **kw: 1 if dt == "User" else None
		profile_data = {"name": "Standard", "enabled": 1, "priority": 1, "features": []}
		profile_doc = frappe._dict(**profile_data, as_dict=lambda: profile_data)
		frappe.get_cached_doc = lambda dt, name=None: profile_doc if dt == "Mobile Access Profile" else frappe._dict(enabled=1)
		frappe.get_all = lambda dt, **kw: (
			[frappe._dict(name="Standard", enabled=1, priority=1, assignments=[])]
			if dt == "Mobile Access Profile"
			else [frappe._dict(parent="Standard", applies_to="Everyone", target="", idx=1)]
		)
		frappe.get_meta = lambda dt: frappe._dict(
			fields=[
				frappe._dict(fieldname="customer_name", label="Customer", fieldtype="Data", hidden=0, permlevel=0),
				frappe._dict(fieldname="is_pos", label="Include POS", fieldtype="Check", hidden=0, permlevel=0),
				frappe._dict(fieldname="is_return", label="Is Return", fieldtype="Check", hidden=0, permlevel=0),
				frappe._dict(fieldname="terms", label="Terms", fieldtype="Text Editor", hidden=0, permlevel=0),
			]
		)

		sample_doc = frappe._dict(
			name="SINV-001",
			customer_name="شركة النور",
			is_pos=1,
			is_return=0,
			status="Paid",
			grand_total=1500.0,
			currency="EGP",
			terms="<p>الدفع <b>فوراً</b></p>",
			has_permission=lambda *a, **kw: True,
			get_permlevel_access=lambda *a, **kw: [0],
		)
		cfg_doc = frappe._dict(
			name="sales_invoice",
			config_key="sales_invoice",
			view_type="DocType",
			target_doctype="Sales Invoice",
			enabled=1,
			release_state="AVAILABLE",
			required_feature=None,
			title_field="customer_name",
			status_field="status",
			amount_field="grand_total",
			detail_fields=None,
			doc_fields=[],
		)
		frappe.get_doc = lambda dt, name=None: cfg_doc if dt == "Mobile Doc Config" else sample_doc
		try:
			out = modules_mod.get_doc(doc_key="sales_invoice", name="SINV-001")
			fnames = [f["fieldname"] for f in out["fields"]]
			self.assertIn("is_pos", fnames)
			self.assertNotIn("is_return", fnames)
			pos_field = next(f for f in out["fields"] if f["fieldname"] == "is_pos")
			self.assertEqual(pos_field["display_value"], "نعم")
			terms_field = next(f for f in out["fields"] if f["fieldname"] == "terms")
			self.assertEqual(terms_field["display_value"], "الدفع فوراً")
			self.assertEqual(out["summary"]["title"], "شركة النور")
		finally:
			frappe.db.exists = orig_exists
			frappe.get_doc = orig_get_doc
			frappe.get_cached_doc = orig_get_cached
			frappe.db.get_value = orig_get_value
			frappe.get_all = orig_get_all
			frappe.has_permission = orig_has_perm
			frappe.get_meta = orig_get_meta
			frappe.get_roles = orig_roles
