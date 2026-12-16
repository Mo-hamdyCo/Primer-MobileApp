"""Unit tests for Auth, Multi-Device Sessions, FCM Exclusivity, Migration v2_0, Cleanup & Doctor."""

from __future__ import annotations

import hashlib
import importlib
import secrets
import sys
import types
import unittest
from datetime import datetime, timedelta

from primer_mobile.tests.test_unit_regression import _install_frappe_stub


def _sha(val: str) -> str:
	return hashlib.sha256(val.encode()).hexdigest()


class _InMemoryEnv:
	"""Minimal in-memory Frappe DB/cache simulator for Mobile Device, User, Employee & SQL ops."""

	def __init__(self, frappe):
		self.frappe = frappe
		self._saved_frappe_attrs = {}
		self._saved_db_attrs = {}
		self._saved_utils_attrs = {}
		self._saved_sys_modules = {}
		self.devices: dict[str, dict] = {}
		self.users: dict[str, dict] = {
			"hamdy@primer.com": {"name": "hamdy@primer.com", "enabled": 1, "full_name": "Hamdy"},
			"userb@primer.com": {"name": "userb@primer.com", "enabled": 1, "full_name": "User B"},
		}
		self.employees: dict[str, dict] = {
			"HR-EMP-001": {"name": "HR-EMP-001", "user_id": "hamdy@primer.com", "status": "Active", "employee_name": "Hamdy"},
			"HR-EMP-002": {"name": "HR-EMP-002", "user_id": "userb@primer.com", "status": "Active", "employee_name": "User B"},
		}
		self.settings = frappe._dict(
			enabled=1,
			maintenance_mode=0,
			min_version_code=1,
			force_update=0,
			session_policy="Until revoked",
			access_token_ttl_minutes=60,
			max_active_devices_per_user=0,
			device_limit_policy="Revoke oldest",
			login_rate_limit_per_minute=20,
			session_epoch=1,
			log_retention_days=90,
			config_version=1,
			app_display_name="Primers Mobile",
			accent_color="#00BFFF",
		)
		self.cache: dict[str, object] = {}
		self.encrypted_passwords: dict[tuple[str, str, str], str] = {}
		self.indexes: set[str] = set()
		self.seq = 0
		self.sql_log: list[str] = []

	def install(self):
		frappe = self.frappe
		env = self
		import frappe.utils as _frappe_utils

		for k in ("session", "request", "local", "flags", "generate_hash", "get_request_header", "set_user", "get_roles", "get_installed_apps", "cache", "get_cached_doc", "get_single", "logger", "log_error", "only_for", "get_all", "get_doc", "delete_doc", "utils"):
			self._saved_frappe_attrs[k] = getattr(frappe, k, None)
		for k in ("commit", "rollback", "table_exists", "get_all", "get_value", "get_single_value", "set_value", "set_single_value", "get_default", "exists", "count", "sql"):
			self._saved_db_attrs[k] = getattr(frappe.db, k, None)
		for k in ("now_datetime", "get_datetime", "add_days", "add_to_date"):
			self._saved_utils_attrs[k] = getattr(_frappe_utils, k, None)
		for mod_name in ("frappe.utils.synchronization", "frappe.model.document", "frappe.utils.password"):
			self._saved_sys_modules[mod_name] = sys.modules.get(mod_name)

		frappe.session = frappe._dict(user="Administrator", data=frappe._dict())
		frappe.request = frappe._dict(headers={}, path="/api/method/primer_mobile.api.v1.app.bootstrap")
		frappe.local = frappe._dict(form_dict=frappe._dict(), response=frappe._dict(headers={}), request_ip="10.0.0.1")
		frappe.flags = frappe._dict()

		class _Lock:
			def __init__(self, *a, **kw):
				pass

			def __enter__(self):
				return self

			def __exit__(self, *a):
				return False

		sync_mod = types.ModuleType("frappe.utils.synchronization")
		sync_mod.filelock = _Lock
		sys.modules["frappe.utils.synchronization"] = sync_mod

		pw_mod = types.ModuleType("frappe.utils.password")

		def _set_encrypted_password(doctype, name, pwd, fieldname="password"):
			env.encrypted_passwords[(doctype, name, fieldname)] = pwd

		def _remove_encrypted_password(doctype, name, fieldname="password"):
			env.encrypted_passwords.pop((doctype, name, fieldname), None)

		def _get_decrypted_password(doctype, name, fieldname="password", raise_exception=True):
			val = env.encrypted_passwords.get((doctype, name, fieldname))
			if not val and raise_exception:
				frappe.throw("Password not found")
			return val

		pw_mod.set_encrypted_password = _set_encrypted_password
		pw_mod.remove_encrypted_password = _remove_encrypted_password
		pw_mod.get_decrypted_password = _get_decrypted_password
		sys.modules["frappe.utils.password"] = pw_mod

		frappe.generate_hash = lambda length=16: secrets.token_hex((length + 1) // 2)[:length]
		frappe.get_request_header = lambda k, default=None: frappe.request.headers.get(k, default)
		frappe.set_user = lambda u: setattr(frappe.session, "user", u)
		frappe.get_roles = lambda u=None: ["System Manager", "HR Manager", "Employee"]
		frappe.get_installed_apps = lambda: ["frappe", "erpnext", "hrms", "primer_mobile"]

		import frappe.utils as _frappe_utils

		def _now_fn():
			return datetime(2026, 12, 5, 10, 0, 0)

		def _parse_dt(val):
			if isinstance(val, datetime):
				return val
			if isinstance(val, str):
				for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
					try:
						return datetime.strptime(val[:26], fmt)
					except ValueError:
						continue
				try:
					return datetime.fromisoformat(val)
				except Exception:
					pass
			return _now_fn()

		_frappe_utils.now_datetime = _now_fn
		_frappe_utils.get_datetime = _parse_dt
		_frappe_utils.add_days = lambda dt, days: _parse_dt(dt) + timedelta(days=int(days or 0))
		_frappe_utils.add_to_date = lambda dt=None, days=0, minutes=0, seconds=0, **kw: (
			_parse_dt(dt or _now_fn()) + timedelta(days=int(days or 0), minutes=int(minutes or 0), seconds=int(seconds or 0))
		)
		frappe.utils = _frappe_utils

		def cache_get(k):
			return env.cache.get(k)

		def cache_set(k, v, **kw):
			env.cache[k] = v

		def cache_del(k):
			env.cache.pop(k, None)

		frappe.cache = frappe._dict(get_value=cache_get, set_value=cache_set, delete_value=cache_del)
		frappe.get_cached_doc = lambda dt, name=None: env.settings if dt == "Primers Mobile Settings" else frappe._dict()
		frappe.get_single = lambda dt: env.settings
		frappe.logger = lambda *a, **kw: frappe._dict(info=lambda *x, **y: None)
		frappe.log_error = lambda *a, **kw: None
		frappe.only_for = lambda *a, **kw: None
		frappe.db.commit = lambda: None
		frappe.db.rollback = lambda: None
		frappe.db.table_exists = lambda dt: dt in {
			"Mobile Device",
			"Mobile Log",
			"Mobile Checkin Attempt",
			"Mobile Push Log",
			"Mobile Notification",
			"Mobile Idempotency Record",
			"Mobile Temporary Upload",
			"Mobile Notification Category",
			"Custom Field",
			"Property Setter",
			"Workspace",
			"Workspace Link",
		}

		def _match(row: dict, filters) -> bool:
			if not filters:
				return True
			if isinstance(filters, dict):
				for k, v in filters.items():
					val = row.get(k)
					if isinstance(v, (list, tuple)) and len(v) == 2:
						op, target = str(v[0]).lower(), v[1]
						if op == "!=":
							if val == target or (target == "" and not val):
								return False
						elif op == ">=":
							if val is None or _parse_dt(val) < _parse_dt(target):
								return False
						elif op == "<=":
							if val is None or _parse_dt(val) > _parse_dt(target):
								return False
						elif op == "in":
							if val not in target and not (val is None and None in target):
								return False
						elif op == "<":
							if not (val is not None and _parse_dt(val) < _parse_dt(target)):
								return False
					else:
						if val != v:
							return False
				return True
			return True

		def get_all(dt, filters=None, fields=None, order_by=None, limit_page_length=None, pluck=None, **kw):
			rows = []
			if dt == "Mobile Device":
				rows = list(env.devices.values())
			elif dt == "User":
				rows = list(env.users.values())
			elif dt == "Employee":
				rows = list(env.employees.values())
			matched = [dict(r) for r in rows if _match(r, filters)]
			if order_by and "last_seen_at" in order_by:
				matched.sort(key=lambda x: str(x.get("last_seen_at") or x.get("modified") or ""))
			if limit_page_length:
				matched = matched[: int(limit_page_length)]
			if pluck:
				return [r.get(pluck) for r in matched]
			return [frappe._dict(r) for r in matched]

		def get_value(dt, filters, fieldname=None, as_dict=False):
			if dt == "Primers Mobile Settings":
				return getattr(env.settings, fieldname, None) if isinstance(fieldname, str) else None
			rows = get_all(dt, filters=filters if isinstance(filters, dict) else {"name": filters})
			if not rows:
				return None
			r = rows[0]
			if isinstance(fieldname, list):
				out = {k: r.get(k) for k in fieldname}
				return frappe._dict(out) if as_dict else tuple(out.values())
			if fieldname:
				return r.get(fieldname)
			return r.get("name")

		def set_value(dt, name, field, value=None, **kw):
			if dt == "Primers Mobile Settings":
				if isinstance(field, dict):
					for k, v in field.items():
						setattr(env.settings, k, v)
				else:
					setattr(env.settings, field, value)
				return
			row = env.devices.get(name)
			if not row:
				return
			updates = field if isinstance(field, dict) else {field: value}
			for k, v in updates.items():
				row[k] = v

		def exists(dt, filters):
			if dt in ("DocType", "Role", "Mobile Notification Category"):
				return True
			return bool(get_all(dt, filters=filters if isinstance(filters, dict) else {"name": filters}, limit_page_length=1))

		def count(dt, filters=None):
			return len(get_all(dt, filters=filters))

		class _Doc:
			def __init__(self, data: dict):
				self.__dict__.update(data)

			def __getattr__(self, k):
				return self.__dict__.get(k)

			def get(self, k, default=None):
				return self.__dict__.get(k, default)

			def get_password(self, k, raise_exception=True):
				dt = getattr(self, "doctype", None) or "Mobile Device"
				return _get_decrypted_password(dt, self.name, k, raise_exception=raise_exception)

			def insert(self, **kw):
				env.seq += 1
				name = f"MDEV-TEST-{env.seq:04d}"
				row = {
					k: v
					for k, v in self.__dict__.items()
					if not k.startswith("_") and k != "doctype"
				}
				row["name"] = name
				row.setdefault("modified", row.get("last_seen_at") or "2026-12-15 12:00:00")
				row.setdefault("creation", row["modified"])
				env.devices[name] = row
				self.name = name
				return self

			def save(self, **kw):
				if getattr(self, "name", None) and self.name in env.devices:
					for k, v in self.__dict__.items():
						if k != "doctype":
							env.devices[self.name][k] = v
				return self

			def reload(self):
				return self

		def get_doc(arg, name=None):
			if isinstance(arg, dict):
				return _Doc(arg)
			if arg == "Mobile Device" and name in env.devices:
				return _Doc(dict(env.devices[name]))
			if arg == "User" and name in env.users:
				return _Doc(dict(env.users[name]))
			if arg == "Primers Mobile Settings":
				return env.settings
			return _Doc({"doctype": arg, "name": name})

		def delete_doc(dt, name, **kw):
			if dt == "Mobile Device":
				env.devices.pop(name, None)

		def sql(query, values=None, as_dict=False):
			q = " ".join(query.split())
			env.sql_log.append(q)
			if q.startswith("SHOW INDEX FROM"):
				return [{"Key_name": k} for k in env.indexes]
			if q.startswith("ALTER TABLE"):
				for tok in ("uq_pm_mobile_device_user_dev", "idx_pm_mobile_device_fcm_hash", "idx_pm_mobile_device_access_hash", "idx_pm_mobile_device_refresh_hash", "idx_pm_mobile_device_prev_refresh_hash"):
					if tok in q:
						env.indexes.add(tok)
				return []
			if "GROUP BY user, device_id" in q:
				groups: dict[tuple[str, str], int] = {}
				for r in env.devices.values():
					k = (r.get("user"), r.get("device_id"))
					groups[k] = groups.get(k, 0) + 1
				return [frappe._dict({"user": k[0], "device_id": k[1], "cnt": c}) for k, c in groups.items() if c > 1]
			if "WHERE user = %s AND device_id = %s" in q:
				u, d_id = values
				matches = [dict(r) for r in env.devices.values() if r.get("user") == u and r.get("device_id") == d_id]
				matches.sort(
					key=lambda r: (
						1 if r.get("access_token_hash") else 0,
						1 if r.get("status") == "ACTIVE" else 0,
						str(r.get("last_seen_at") or r.get("modified") or ""),
					),
					reverse=True,
				)
				return [frappe._dict(m) for m in matches]
			if "GROUP BY fcm_token_hash" in q:
				groups = {}
				for r in env.devices.values():
					h = r.get("fcm_token_hash")
					if h:
						groups[h] = groups.get(h, 0) + 1
				return [frappe._dict({"fcm_token_hash": h, "cnt": c}) for h, c in groups.items() if c > 1]
			if "WHERE fcm_token_hash = %s" in q:
				(h,) = values
				matches = [dict(r) for r in env.devices.values() if r.get("fcm_token_hash") == h]
				matches.sort(
					key=lambda r: str(r.get("fcm_token_updated_at") or r.get("last_seen_at") or r.get("modified") or ""),
					reverse=True,
				)
				return [frappe._dict(m) for m in matches]
			return []

		frappe.get_all = get_all
		frappe.db.get_all = get_all
		frappe.db.get_value = get_value
		frappe.db.get_single_value = lambda dt, fld: getattr(env.settings, fld, None)
		frappe.db.set_value = set_value
		frappe.db.set_single_value = lambda dt, fld, v: setattr(env.settings, fld, v)
		frappe.db.get_default = lambda k: "EGP" if k == "currency" else None
		frappe.db.exists = exists
		frappe.db.count = count
		frappe.get_doc = get_doc
		frappe.delete_doc = delete_doc
		frappe.db.sql = sql

	def restore(self):
		frappe = self.frappe
		import frappe.utils as _frappe_utils

		for k, v in self._saved_frappe_attrs.items():
			setattr(frappe, k, v)
		for k, v in self._saved_db_attrs.items():
			setattr(frappe.db, k, v)
		for k, v in self._saved_utils_attrs.items():
			setattr(_frappe_utils, k, v)
		for mod_name, prev in self._saved_sys_modules.items():
			if prev is None:
				sys.modules.pop(mod_name, None)
			else:
				sys.modules[mod_name] = prev


class TestAuthMultiDeviceHardening(unittest.TestCase):
	def setUp(self):
		self._stub = _install_frappe_stub()
		self.frappe = sys.modules["frappe"]
		self.env = _InMemoryEnv(self.frappe)
		self.env.install()
		self.errors = importlib.reload(importlib.import_module("primer_mobile.core.errors"))
		self.auth_log = importlib.reload(importlib.import_module("primer_mobile.core.auth_log"))
		self.auth = importlib.reload(importlib.import_module("primer_mobile.core.auth"))
		self.access = importlib.reload(importlib.import_module("primer_mobile.core.access"))
		self.notif_svc = importlib.reload(importlib.import_module("primer_mobile.notifications.service"))
		self.admin_api = importlib.reload(importlib.import_module("primer_mobile.api.v1.admin"))
		self.purge = importlib.reload(importlib.import_module("primer_mobile.tasks.purge"))

		self._orig_resolve_profile = self.access.resolve_profile
		self.access.resolve_profile = lambda u: {"name": "All Employees", "checkin_mode": "GEOFENCE"}

	def tearDown(self):
		self.access.resolve_profile = self._orig_resolve_profile
		self.env.restore()

	def _bearer_request(self, access_token: str, device_id: str, path: str = "/api/method/primer_mobile.api.v1.hr.ping"):
		self.frappe.request.headers = {
			"Authorization": f"Bearer {access_token}",
			"X-Device-Id": device_id,
		}
		self.frappe.request.path = path
		self.auth.authenticate_mobile_bearer()

	def test_01_two_phones_stay_logged_in_and_refresh_independently(self):
		s_a = self.auth.issue_session("hamdy@primer.com", "phone-A", "ANDROID", 1, "Pixel A")
		s_b = self.auth.issue_session("hamdy@primer.com", "phone-B", "ANDROID", 1, "Xiaomi B")
		self.assertNotEqual(s_a["access_token"], s_b["access_token"])

		r_a = self.auth.rotate_refresh_session(s_a["refresh_token"], "phone-A")
		self.assertIn("access_token", r_a)
		self._bearer_request(s_b["access_token"], "phone-B")
		self.assertEqual(self.frappe.local.mobile_session["device_id"], "phone-B")

	def test_02_logout_device_a_leaves_device_b_valid(self):
		s_a = self.auth.issue_session("hamdy@primer.com", "phone-A", "ANDROID", 1)
		s_b = self.auth.issue_session("hamdy@primer.com", "phone-B", "ANDROID", 1)
		self._bearer_request(s_a["access_token"], "phone-A")
		self.auth.revoke_current_session()
		self.assertEqual(len([d for d in self.env.devices.values() if d["status"] == "ACTIVE"]), 1)
		with self.assertRaises(self.errors.StructuredMobileError) as ctx:
			self._bearer_request(s_a["access_token"], "phone-A")
		self.assertEqual(ctx.exception.code, "ACCESS_TOKEN_EXPIRED")
		self._bearer_request(s_b["access_token"], "phone-B")

	def test_03_fourth_device_revoke_oldest_clears_fcm(self):
		self.env.settings.max_active_devices_per_user = 3
		self.env.settings.device_limit_policy = "Revoke oldest"
		s1 = self.auth.issue_session("hamdy@primer.com", "dev-1", "ANDROID", 1, "Phone 1")
		self.notif_svc.register_fcm_token("hamdy@primer.com", "dev-1", "fcm-tok-1")
		d1 = [d for d in self.env.devices.values() if d["device_id"] == "dev-1"][0]
		d1["last_seen_at"] = "2026-12-01 08:00:00"
		self.auth.issue_session("hamdy@primer.com", "dev-2", "ANDROID", 1, "Phone 2")
		self.auth.issue_session("hamdy@primer.com", "dev-3", "ANDROID", 1, "Phone 3")
		s4 = self.auth.issue_session("hamdy@primer.com", "dev-4", "ANDROID", 1, "Phone 4")
		self.assertIn("access_token", s4)
		self.assertEqual(d1["status"], "REVOKED")
		self.assertEqual(d1["status_reason"], "DEVICE_LIMIT")
		self.assertEqual(d1["fcm_token_hash"], "")
		with self.assertRaises(self.errors.StructuredMobileError) as ctx:
			self._bearer_request(s1["access_token"], "dev-1")
		self.assertEqual(ctx.exception.code, "SESSION_REVOKED")

	def test_04_fourth_device_block_new_rejects_with_active_names(self):
		self.env.settings.max_active_devices_per_user = 3
		self.env.settings.device_limit_policy = "Block new"
		self.auth.issue_session("hamdy@primer.com", "dev-1", "ANDROID", 1, "Xiaomi 1")
		self.auth.issue_session("hamdy@primer.com", "dev-2", "ANDROID", 1, "Pixel 2")
		self.auth.issue_session("hamdy@primer.com", "dev-3", "ANDROID", 1, "Samsung 3")
		with self.assertRaises(self.errors.StructuredMobileError) as ctx:
			self.auth.issue_session("hamdy@primer.com", "dev-4", "ANDROID", 1, "OnePlus 4")
		self.assertEqual(ctx.exception.code, "DEVICE_LIMIT_REACHED")
		self.assertIn("active_devices", ctx.exception.details)
		self.assertEqual(len(ctx.exception.details["active_devices"]), 3)

	def test_05_same_phone_two_users_transfers_fcm_exclusively(self):
		self.auth.issue_session("hamdy@primer.com", "shared-hw", "ANDROID", 1)
		self.notif_svc.register_fcm_token("hamdy@primer.com", "shared-hw", "fcm-shared-xyz")
		self.auth.issue_session("userb@primer.com", "shared-hw", "ANDROID", 1)
		self.notif_svc.register_fcm_token("userb@primer.com", "shared-hw", "fcm-shared-xyz")

		d_a = [d for d in self.env.devices.values() if d["user"] == "hamdy@primer.com"][0]
		d_b = [d for d in self.env.devices.values() if d["user"] == "userb@primer.com"][0]
		self.assertEqual(d_a["fcm_token_hash"], "")
		self.assertEqual(d_b["fcm_token_hash"], _sha("fcm-shared-xyz"))

	def test_06_clear_data_ghost_device_marked_stale_and_ignored_by_limit(self):
		self.env.settings.max_active_devices_per_user = 1
		self.env.settings.device_limit_policy = "Block new"
		self.auth.issue_session("hamdy@primer.com", "old-uuid", "ANDROID", 1, "Old Install")
		old_row = [d for d in self.env.devices.values() if d["device_id"] == "old-uuid"][0]
		old_row["last_seen_at"] = "2026-10-01 09:00:00"  # > 30 days ago
		saved_hash = old_row["refresh_token_hash"]

		# Limit ignores >30d ghost so fresh clear-data install succeeds without conflict
		s_new = self.auth.issue_session("hamdy@primer.com", "new-uuid", "ANDROID", 1, "Fresh Install")
		self.assertIn("access_token", s_new)

		# Daily purge marks ghost STALE while preserving valid token hashes
		marked = self.purge._mark_ghost_devices_stale(now=datetime(2026, 12, 5, 12, 0, 0))
		self.assertEqual(marked, 1)
		self.assertEqual(old_row["status"], "STALE")
		self.assertEqual(old_row["refresh_token_hash"], saved_hash)

	def test_07_double_tap_same_device_id_upserts_one_row(self):
		s1 = self.auth.issue_session("hamdy@primer.com", "double-tap-1", "ANDROID", 1, "Xiaomi")
		s2 = self.auth.issue_session("hamdy@primer.com", "double-tap-1", "ANDROID", 1, "Xiaomi")
		rows = [d for d in self.env.devices.values() if d["device_id"] == "double-tap-1"]
		self.assertEqual(len(rows), 1)
		self.assertNotEqual(s1["access_token"], s2["access_token"])

	def test_08_concurrent_refresh_grace_window_120s_succeeds(self):
		s1 = self.auth.issue_session("hamdy@primer.com", "grace-dev", "ANDROID", 1)
		r1 = self.auth.rotate_refresh_session(s1["refresh_token"], "grace-dev")
		# Retry using previous refresh token within 120s grace succeeds cleanly
		r2 = self.auth.rotate_refresh_session(s1["refresh_token"], "grace-dev")
		self.assertIn("access_token", r1)
		self.assertIn("access_token", r2)
		dev = [d for d in self.env.devices.values() if d["device_id"] == "grace-dev"][0]
		self.assertEqual(dev["status"], "ACTIVE")

	def test_09_refresh_reuse_after_grace_revokes_only_that_device(self):
		s_a = self.auth.issue_session("hamdy@primer.com", "dev-replay", "ANDROID", 1)
		s_b = self.auth.issue_session("hamdy@primer.com", "dev-safe", "ANDROID", 1)
		self.auth.rotate_refresh_session(s_a["refresh_token"], "dev-replay")
		dev_a = [d for d in self.env.devices.values() if d["device_id"] == "dev-replay"][0]
		dev_b = [d for d in self.env.devices.values() if d["device_id"] == "dev-safe"][0]
		# Simulate grace window already expired
		dev_a["previous_refresh_valid_until"] = (datetime(2026, 12, 5, 10, 0, 0) - timedelta(seconds=10)).strftime("%Y-%m-%d %H:%M:%S")
		with self.assertRaises(self.errors.StructuredMobileError) as ctx:
			self.auth.rotate_refresh_session(s_a["refresh_token"], "dev-replay")
		self.assertEqual(ctx.exception.code, "SESSION_REVOKED")
		self.assertEqual(dev_a["status"], "REVOKED")
		self.assertEqual(dev_a["status_reason"], "REUSE_DETECTED")
		self.assertEqual(dev_b["status"], "ACTIVE")

	def test_10_admin_force_relogin_block_unblock_mark_stale_clear_fcm(self):
		self.auth.issue_session("hamdy@primer.com", "adm-1", "ANDROID", 1)
		self.auth.issue_session("userb@primer.com", "adm-2", "ANDROID", 1)
		self.notif_svc.register_fcm_token("hamdy@primer.com", "adm-1", "fcm-adm-1")
		self.notif_svc.register_fcm_token("userb@primer.com", "adm-2", "fcm-adm-2")
		d1 = [d for d in self.env.devices.values() if d["device_id"] == "adm-1"][0]
		d2 = [d for d in self.env.devices.values() if d["device_id"] == "adm-2"][0]

		self.admin_api.block_device(d1["name"])
		self.assertEqual(d1["enabled"], 0)
		self.assertEqual(d1["fcm_token_hash"], "")
		self.admin_api.unblock_device(d1["name"])
		self.assertEqual(d1["enabled"], 1)
		self.admin_api.mark_device_stale(d2["name"])
		self.assertEqual(d2["status"], "STALE")
		self.assertEqual(d2["fcm_token_hash"], "")

		self.auth.issue_session("hamdy@primer.com", "adm-1", "ANDROID", 1)
		res_all = self.admin_api.force_relogin(all_users=1)
		self.assertEqual(res_all["session_epoch"], 2)
		self.assertEqual(d1["status"], "REVOKED")

	def test_11_user_disabled_and_employee_left_reject_next_request(self):
		s1 = self.auth.issue_session("hamdy@primer.com", "emp-dev", "ANDROID", 1)
		self.env.cache.clear()
		self.env.users["hamdy@primer.com"]["enabled"] = 0
		with self.assertRaises(self.errors.StructuredMobileError) as ctx1:
			self._bearer_request(s1["access_token"], "emp-dev")
		self.assertEqual(ctx1.exception.code, "USER_DISABLED")

		# Re-enable user & login again, then set Employee Left
		self.env.users["hamdy@primer.com"]["enabled"] = 1
		self.env.cache.clear()
		s2 = self.auth.issue_session("hamdy@primer.com", "emp-dev", "ANDROID", 1)
		self.env.cache.clear()
		self.env.employees["HR-EMP-001"]["status"] = "Left"
		with self.assertRaises(self.errors.StructuredMobileError) as ctx2:
			self._bearer_request(s2["access_token"], "emp-dev")
		self.assertEqual(ctx2.exception.code, "NO_EMPLOYEE")

	def test_12_rate_limit_25_failures_blocks_ip_user_but_allows_other_ip(self):
		self.env.settings.login_rate_limit_per_minute = 20
		for _ in range(25):
			self.auth.record_login_failure("1.2.3.4", "hamdy@primer.com")
		with self.assertRaises(self.errors.StructuredMobileError) as ctx:
			self.auth.check_login_rate_limit("1.2.3.4", "hamdy@primer.com", limit=20)
		self.assertEqual(ctx.exception.code, "LOGIN_RATE_LIMITED")
		self.assertIn("retry_after_seconds", ctx.exception.details)

		# Another IP is unaffected
		self.auth.check_login_rate_limit("9.8.7.6", "hamdy@primer.com", limit=20)
		self.auth.clear_login_failures("1.2.3.4", "hamdy@primer.com")

	def test_13_employee_checkin_import_error_degrades_gracefully_in_bootstrap(self):
		doc_mod = types.ModuleType("frappe.model.document")

		def _broken_ctrl(dt):
			if dt == "Employee Checkin":
				raise ImportError("cannot import name 'get_distance_between_coordinates' from 'hrms.hr.utils'")
			return object

		doc_mod.get_controller = _broken_ctrl
		sys.modules["frappe.model.document"] = doc_mod
		self.frappe.cache.delete_value("pm:hrms_checkin_controller_ok")
		self.frappe.cache.delete_value("pm:bootstrap:hamdy@primer.com:v1")

		# Minimal stubs needed for resolve_bootstrap path
		self.access.profile_features = lambda p: [self.frappe._dict(feature_key="checkin")]
		self.access.get_checkin_policy = lambda p: {"mode": "GEOFENCE"}
		self.notif_svc.get_notification_prefs = lambda u: {"categories_detail": []}
		orig_get_all = self.frappe.get_all
		self.frappe.get_all = lambda dt, **kw: (
			[self.frappe._dict(feature_key="checkin", feature_name="Check-in", release_state="AVAILABLE", always_allowed=1, sort_order=1)]
			if dt == "Mobile Feature"
			else orig_get_all(dt, **kw)
		)
		try:
			payload = self.access.bootstrap("hamdy@primer.com")
			self.assertTrue(payload["access_granted"])
			self.assertEqual(payload["feature_availability"]["checkin"], "UNAVAILABLE")
			self.assertEqual(payload["checkin_unavailable_code"], "HRMS_CHECKIN_IMPORT_ERROR")
		finally:
			self.frappe.get_all = orig_get_all

	def test_14_migration_v2_0_idempotent_merges_dups_preserves_tokens(self):
		patch = importlib.import_module("primer_mobile.patches.v2_0_auth_device_hardening")
		self.env.devices["DUP-OLD"] = {
			"name": "DUP-OLD",
			"user": "hamdy@primer.com",
			"device_id": "dup-dev",
			"status": "",
			"enabled": 1,
			"access_token_hash": "",
			"fcm_token_hash": "hash-fcm-1",
			"last_seen_at": "2026-12-01 00:00:00",
			"modified": "2026-12-01 00:00:00",
		}
		self.env.devices["DUP-NEW"] = {
			"name": "DUP-NEW",
			"user": "hamdy@primer.com",
			"device_id": "dup-dev",
			"status": "ACTIVE",
			"enabled": 1,
			"access_token_hash": "valid-access-hash",
			"refresh_token_hash": "valid-refresh-hash",
			"fcm_token_hash": "",
			"last_seen_at": "2026-12-14 00:00:00",
			"modified": "2026-12-14 00:00:00",
		}
		self.env.devices["OTHER-FCM"] = {
			"name": "OTHER-FCM",
			"user": "userb@primer.com",
			"device_id": "other-dev",
			"status": "ACTIVE",
			"enabled": 1,
			"access_token_hash": "other-access-hash",
			"fcm_token_hash": "hash-fcm-1",
			"fcm_token_updated_at": "2026-12-12 00:00:00",
			"modified": "2026-12-12 00:00:00",
		}

		res1 = patch.execute()
		self.assertEqual(res1["device_dups_merged"], 1)
		self.assertNotIn("DUP-OLD", self.env.devices)
		self.assertEqual(self.env.devices["DUP-NEW"]["access_token_hash"], "valid-access-hash")
		self.assertEqual(len(res1["indexes_added"]), 5)

		res2 = patch.execute()
		self.assertEqual(res2["device_dups_merged"], 0)
		self.assertEqual(res2["fcm_dups_cleared"], 0)
		self.assertEqual(res2["indexes_added"], [])

	def test_15_doctor_target_user_and_cleanup_dry_run(self):
		doctor = importlib.reload(importlib.import_module("primer_mobile.health.doctor"))
		cleanup = importlib.reload(importlib.import_module("primer_mobile.health.cleanup"))
		c_res = cleanup.run(dry_run=1)
		self.assertTrue(c_res["dry_run"])
		self.assertEqual(c_res["deleted"], [])

		d_res = doctor.run("hamdy@primer.com")
		self.assertEqual(d_res["auth"]["target_user"]["user"], "hamdy@primer.com")
		self.assertIn("## E2. Auth & Multi-Device Health", d_res["report_md"])
		self.assertIn("## F. Summary", d_res["report_md"])

	def test_16_handshake_canonical_url_preserves_https_behind_proxy(self):
		public_mod = importlib.reload(importlib.import_module("primer_mobile.api.v1.public"))
		orig_get_url = public_mod.get_url
		try:
			public_mod.get_url = lambda: "http://primers.cloud"
			self.frappe.request.headers = {"X-Forwarded-Proto": "https"}
			self.frappe.request.scheme = "http"
			self.assertEqual(public_mod.handshake()["canonical_url"], "https://primers.cloud")

			public_mod.get_url = lambda: "http://localhost:8000"
			self.frappe.request.headers = {}
			self.frappe.request.scheme = "http"
			self.assertEqual(public_mod.handshake()["canonical_url"], "http://localhost:8000")
		finally:
			public_mod.get_url = orig_get_url


if __name__ == "__main__":
	unittest.main()
