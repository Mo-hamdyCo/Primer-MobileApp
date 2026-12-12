"""Unit tests for attendance deduction calculation, mission check-in sync, field visibility, and naming audit."""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from datetime import date, datetime, timedelta

from primer_mobile.tests.test_unit_regression import _install_frappe_stub


def _make_shift(
	name: str = "Day Shift",
	*,
	reset_period: str = "Monthly",
	rules: list[dict] | None = None,
	start_time: str = "09:00:00",
	end_time: str = "17:00:00",
):
	frappe = sys.modules["frappe"]
	default_rules = [
		{"rule_type": "Late Entry", "from_min": 1, "to_min": 15, "deduct_percent": 10, "frequency": 2},
		{"rule_type": "Late Entry", "from_min": 16, "to_min": 30, "deduct_percent": 25, "frequency": 2},
		{"rule_type": "Late Entry", "from_min": 31, "to_min": 60, "deduct_percent": 50, "frequency": 0},
	]
	doc = frappe._dict(
		name=name,
		enable_deduction_rules=1,
		reset_period=reset_period,
		start_time=start_time,
		end_time=end_time,
		deduction_rules=[frappe._dict(r) for r in (rules if rules is not None else default_rules)],
	)
	return doc


class TestAttendanceDeductions(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls._stub = _install_frappe_stub()

	def _with_env(self, *, shift_docs=None, attendances=None, checkins=None, settings_overrides=None):
		frappe = sys.modules["frappe"]
		shifts = shift_docs or {}
		atts = attendances or []
		logs = checkins or []
		settings = frappe._dict(
			deduction_basis="Base",
			days_divisor=30,
			max_deduction_per_day=100.0,
			apply_on_status=[
				frappe._dict(status="Present"),
				frappe._dict(status="Work From Home"),
				frappe._dict(status="Half Day"),
			],
		)
		if settings_overrides:
			settings.update(settings_overrides)

		saved = {
			"get_installed_apps": getattr(frappe, "get_installed_apps", None),
			"get_all": frappe.get_all,
			"get_cached_doc": frappe.get_cached_doc,
			"get_single": frappe.get_single,
			"get_doc": frappe.get_doc,
			"delete_doc": getattr(frappe, "delete_doc", None),
			"exists": frappe.db.exists,
			"get_value": frappe.db.get_value,
			"get_single_value": frappe.db.get_single_value,
			"set_value": frappe.db.set_value,
			"table_exists": frappe.db.table_exists,
		}

		def _filter_att(filters):
			res = []
			for a in atts:
				if filters.get("employee") and a.get("employee") != filters["employee"]:
					continue
				if filters.get("docstatus") is not None and a.get("docstatus", 1) != filters["docstatus"]:
					continue
				ad = filters.get("attendance_date")
				if isinstance(ad, list) and ad[0] == "between":
					lo, hi = ad[1]
					if not (lo <= str(a.get("attendance_date")) <= hi):
						continue
				st = filters.get("status")
				if isinstance(st, list) and st[0] == "in":
					if a.get("status") not in st[1]:
						continue
				res.append(frappe._dict(a))
			res.sort(key=lambda r: (str(r.get("attendance_date")), str(r.get("name"))))
			return res

		def _filter_logs(filters):
			res = []
			for l in logs:
				ok = True
				for k, v in (filters or {}).items():
					if k == "time" and isinstance(v, list) and v[0] == "between":
						lo, hi = v[1]
						if not (lo <= str(l.get("time")) <= hi):
							ok = False
							break
					elif k == "name" and isinstance(v, list) and v[0] == "!=":
						if l.get("name") == v[1]:
							ok = False
							break
					elif l.get(k) != v:
						ok = False
						break
				if ok:
					res.append(frappe._dict(l))
			res.sort(key=lambda r: str(r.get("time")))
			return res

		def _fake_get_all(doctype, filters=None, **kw):
			filters = filters or {}
			if doctype == "Attendance":
				return _filter_att(filters)
			if doctype == "Employee Checkin":
				rows = _filter_logs(filters)
				if kw.get("pluck"):
					return [r.get(kw["pluck"]) for r in rows]
				return rows
			if doctype == "Salary Structure Assignment":
				return [frappe._dict(base=9000.0)]
			if doctype == "Shift Assignment":
				return [frappe._dict(shift_type=next(iter(shifts.keys()), "Day Shift"), end_date=None)]
			return []

		class _Ctx:
			def __enter__(self_ctx):
				frappe.get_installed_apps = lambda: ["frappe", "erpnext", "hrms"]
				frappe.get_all = _fake_get_all
				frappe.get_cached_doc = lambda dt, name=None: shifts.get(name, frappe._dict()) if dt == "Shift Type" else frappe._dict()
				frappe.get_single = lambda dt: settings if dt == "Attendance Deduction Settings" else frappe._dict()
				frappe.db.exists = lambda dt, flt=None: (
					(flt in shifts)
					if dt == "Shift Type" and isinstance(flt, str)
					else bool(shifts)
					if dt == "Shift Type"
					else False
				)
				frappe.db.get_value = lambda dt, name, fn=None, **kw: (
					shifts[name].get(fn) if dt == "Shift Type" and name in shifts and isinstance(fn, str) else None
				)
				frappe.db.get_single_value = lambda dt, fn: "Sunday" if (dt == "System Settings" and fn == "first_day_of_the_week") else None
				frappe.db.table_exists = lambda dt: True
				return self_ctx

			def __exit__(self_ctx, *exc):
				if saved["get_installed_apps"] is None:
					if hasattr(frappe, "get_installed_apps"):
						delattr(frappe, "get_installed_apps")
				else:
					frappe.get_installed_apps = saved["get_installed_apps"]
				frappe.get_all = saved["get_all"]
				frappe.get_cached_doc = saved["get_cached_doc"]
				frappe.get_single = saved["get_single"]
				frappe.get_doc = saved["get_doc"]
				if saved["delete_doc"] is None:
					if hasattr(frappe, "delete_doc"):
						delattr(frappe, "delete_doc")
				else:
					frappe.delete_doc = saved["delete_doc"]
				frappe.db.exists = saved["exists"]
				frappe.db.get_value = saved["get_value"]
				frappe.db.get_single_value = saved["get_single_value"]
				frappe.db.set_value = saved["set_value"]
				frappe.db.table_exists = saved["table_exists"]

		return _Ctx()

	def test_01_late_escalation_and_stay_on_last_bracket(self):
		"""Late 20 min with 1-15@10%/f2, 16-30@25%/f2, 31-60@50% escalates after 2 occurrences and stays on 50%."""
		ded = importlib.import_module("primer_mobile.hr.deductions")
		shift = _make_shift("Day Shift")
		atts = [
			{"name": "ATT-1", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-01", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
			{"name": "ATT-2", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-02", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
			{"name": "ATT-3", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-03", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
			{"name": "ATT-4", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-04", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
		]
		with self._with_env(shift_docs={"Day Shift": shift}, attendances=atts):
			rows, total_days = ded.compute_attendance_deductions("EMP-1", "2026-12-01", "2026-12-31")
		percents = [r["percent"] for r in rows]
		self.assertEqual(percents, [25.0, 25.0, 50.0, 50.0])
		self.assertAlmostEqual(total_days, 1.5, places=4)

	def test_02_frequency_reset_weekly_half_month_monthly(self):
		"""Frequency counters reset when crossing Weekly, Half Month, and Monthly period boundaries."""
		ded = importlib.import_module("primer_mobile.hr.deductions")
		# Check get_period boundaries first
		with self._with_env():
			ws, we = ded.get_period("2026-12-09", "Weekly")  # Wednesday (Sunday week start -> Dec 6..12)
			self.assertEqual((ws, we), (date(2026, 12, 6), date(2026, 12, 12)))
			hs1, he1 = ded.get_period("2026-12-10", "Half Month")
			hs2, he2 = ded.get_period("2026-12-20", "Half Month")
			self.assertEqual((hs1, he1), (date(2026, 12, 1), date(2026, 12, 15)))
			self.assertEqual((hs2, he2), (date(2026, 12, 16), date(2026, 12, 31)))

		# Half Month escalation resets on Dec 16
		shift_hm = _make_shift("HM Shift", reset_period="Half Month")
		atts = [
			{"name": "ATT-1", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-02", "shift": "HM Shift", "status": "Present", "late_minutes": 20},
			{"name": "ATT-2", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-04", "shift": "HM Shift", "status": "Present", "late_minutes": 20},
			{"name": "ATT-3", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-06", "shift": "HM Shift", "status": "Present", "late_minutes": 20},
			# New half-month period Dec 16 -> counter back to 0 => 25% again!
			{"name": "ATT-4", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-17", "shift": "HM Shift", "status": "Present", "late_minutes": 20},
		]
		with self._with_env(shift_docs={"HM Shift": shift_hm}, attendances=atts):
			rows, _ = ded.compute_attendance_deductions("EMP-1", "2026-12-01", "2026-12-31")
		self.assertEqual([r["percent"] for r in rows], [25.0, 25.0, 50.0, 25.0])

	def test_03_missing_punch_free_times_two_then_deducts(self):
		"""First 2 Missing Punch days cost 0, 3rd deducts."""
		ded = importlib.import_module("primer_mobile.hr.deductions")
		shift = _make_shift(
			"MP Shift",
			rules=[{"rule_type": "Missing Punch", "free_times": 2, "deduct_percent": 25}],
		)
		atts = [
			{"name": "ATT-1", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-01", "shift": "MP Shift", "status": "Present", "missing_punch": "Missing OUT"},
			{"name": "ATT-2", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-02", "shift": "MP Shift", "status": "Present", "missing_punch": "Missing OUT"},
			{"name": "ATT-3", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-03", "shift": "MP Shift", "status": "Present", "missing_punch": "Missing IN"},
		]
		with self._with_env(shift_docs={"MP Shift": shift}, attendances=atts):
			rows, total_days = ded.compute_attendance_deductions("EMP-1", "2026-12-01", "2026-12-31")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["attendance"], "ATT-3")
		self.assertEqual(rows[0]["percent"], 25.0)
		self.assertAlmostEqual(total_days, 0.25, places=4)

	def test_04_mission_09_13_real_in_at_1030_has_no_late(self):
		"""Mission 09:00-13:00 places synthetic IN at 09:00 so first real IN at 10:30 produces late_minutes = 0."""
		hooks = importlib.import_module("primer_mobile.hr.checkin_hooks")
		frappe = sys.modules["frappe"]
		shift = _make_shift("Day Shift", start_time="09:00:00", end_time="17:00:00")
		logs = [
			{
				"name": "CHK-MIS-IN",
				"employee": "EMP-1",
				"log_type": "IN",
				"time": "2026-12-05 09:00:00",
				"pm_source": "Mission",
				"pm_mission": "MM-2026-00001",
			}
		]
		real_in = frappe._dict(
			name="CHK-REAL-IN",
			employee="EMP-1",
			log_type="IN",
			time="2026-12-05 10:30:00",
			shift="Day Shift",
			pm_source="Mobile",
			latitude=30.0444,
			longitude=31.2357,
		)
		with self._with_env(shift_docs={"Day Shift": shift}, checkins=logs):
			hooks.on_employee_checkin_validate(real_in)
		self.assertEqual(real_in.late_minutes, 0)

	def test_05_employee_mission_cannot_self_approve_and_reject_removes_logs(self):
		"""Employee request forced Pending Approval, self-approve denied, and reject deletes synthetic Mission logs."""
		frappe = sys.modules["frappe"]
		mm_mod = importlib.import_module("primer_mobile.primer_mobile_app.doctype.mobile_mission.mobile_mission")
		missions_api = importlib.import_module("primer_mobile.api.v1.missions")
		msync = importlib.import_module("primer_mobile.hr.mission_sync")

		# 1) before_insert forces Pending Approval for non-privileged Employee Request
		doc = mm_mod.MobileMission()
		doc.request_source = "Employee Request"
		doc.approval_status = "Approved"
		doc.approved_by = "emp@example.com"
		doc.from_time = "09:00:00"
		doc.to_time = "13:00:00"
		orig_roles = frappe.get_roles
		frappe.get_roles = lambda u=None: ["Employee"]
		try:
			doc.before_insert()
		finally:
			frappe.get_roles = orig_roles
		self.assertEqual(doc.approval_status, "Pending Approval")
		self.assertIsNone(doc.approved_by)

		# 2) Employee cannot self-approve even in approve_mission API
		orig_session_user = frappe.session.user
		orig_req_enabled = missions_api._require_missions_enabled
		orig_emp = missions_api.get_employee
		orig_load = missions_api._load_accessible_mission
		orig_priv = missions_api._is_privileged
		frappe.session.user = "manager_self@example.com"
		missions_api._require_missions_enabled = lambda: frappe._dict(mission_auto_create_expense_claim=0)
		missions_api.get_employee = lambda u=None: {"name": "EMP-SELF"}
		missions_api._is_privileged = lambda u=None: True
		missions_api._load_accessible_mission = lambda name, emp=None: frappe._dict(
			name=name, employee="EMP-SELF", approver="manager_self@example.com", approval_status="Pending Approval"
		)
		try:
			with self.assertRaises(frappe.PermissionError):
				missions_api.approve_mission("MM-2026-00009")
		finally:
			frappe.session.user = orig_session_user
			missions_api._require_missions_enabled = orig_req_enabled
			missions_api.get_employee = orig_emp
			missions_api._load_accessible_mission = orig_load
			missions_api._is_privileged = orig_priv

		# 3) sync_mission_checkins when Rejected removes synthetic logs and inserts none
		deleted = []
		created = []
		m_rej = frappe._dict(
			name="MM-2026-00009",
			employee="EMP-1",
			mission_date="2026-12-05",
			from_time="09:00:00",
			to_time="13:00:00",
			approval_status="Rejected",
			status="Cancelled",
		)
		syn_logs = [
			{"name": "CHK-M1", "employee": "EMP-1", "pm_mission": "MM-2026-00009", "pm_source": "Mission"},
			{"name": "CHK-M2", "employee": "EMP-1", "pm_mission": "MM-2026-00009", "pm_source": "Mission"},
		]
		with self._with_env(checkins=syn_logs):
			frappe.delete_doc = lambda dt, nm, **kw: deleted.append((dt, nm))
			frappe.get_doc = lambda d=None, *a, **kw: frappe._dict(
				insert=lambda **ikw: created.append(d)
			)
			msync.sync_mission_checkins(m_rej)
		self.assertEqual(len(deleted), 2)
		self.assertEqual(len(created), 0)

	def test_06_attendance_request_day_not_counted_as_missing_punch(self):
		"""Attendance created from Attendance Request has no logs and gets missing_punch = 'None'."""
		hooks = importlib.import_module("primer_mobile.hr.checkin_hooks")
		frappe = sys.modules["frappe"]
		att = frappe._dict(
			name="ATT-REQ-1",
			employee="EMP-1",
			attendance_date="2026-12-06",
			attendance_request="HR-ARQ-001",
		)
		with self._with_env():
			hooks.on_attendance_before_validate(att)
		self.assertEqual(att.missing_punch, "None")
		self.assertEqual(att.late_minutes, 0)
		self.assertEqual(att.early_exit_minutes, 0)

	def test_07_daily_cap_limits_combined_day_deduction(self):
		"""Late + Early Exit + Missing Punch on the same day are capped at max_deduction_per_day."""
		ded = importlib.import_module("primer_mobile.hr.deductions")
		shift = _make_shift(
			"Cap Shift",
			rules=[
				{"rule_type": "Late Entry", "from_min": 1, "to_min": 60, "deduct_percent": 50, "frequency": 0},
				{"rule_type": "Early Exit", "from_min": 1, "to_min": 60, "deduct_percent": 50, "frequency": 0},
				{"rule_type": "Missing Punch", "free_times": 0, "deduct_percent": 50},
			],
		)
		atts = [
			{
				"name": "ATT-CAP",
				"employee": "EMP-1",
				"docstatus": 1,
				"attendance_date": "2026-12-07",
				"shift": "Cap Shift",
				"status": "Present",
				"late_minutes": 40,
				"early_exit_minutes": 40,
				"missing_punch": "Missing OUT",
			}
		]
		with self._with_env(shift_docs={"Cap Shift": shift}, attendances=atts, settings_overrides={"max_deduction_per_day": 100.0}):
			rows, total_days = ded.compute_attendance_deductions("EMP-1", "2026-12-01", "2026-12-31")
		self.assertAlmostEqual(sum(r["percent"] for r in rows), 100.0, places=4)
		self.assertAlmostEqual(total_days, 1.0, places=4)

	def test_08_salary_slip_idempotent_and_submitted_untouched(self):
		"""Validate twice produces same amount & single row; docstatus=1 is untouched."""
		ded = importlib.import_module("primer_mobile.hr.deductions")
		frappe = sys.modules["frappe"]
		shift = _make_shift("Day Shift")
		atts = [
			{"name": "ATT-1", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-01", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
		]

		class _Slip(frappe._dict):
			def set(self, field, val):
				self[field] = list(val)

			def append(self, field, row):
				self.setdefault(field, []).append(frappe._dict(row) if isinstance(row, dict) else row)

			def precision(self, _field):
				return 2

			def set_net_pay(self):
				self["recomputed"] = self.get("recomputed", 0) + 1

			def compute_year_to_date(self):
				return None

			def compute_month_to_date(self):
				return None

			def compute_component_wise_year_to_date(self):
				return None

		slip = _Slip(
			name="SAL-001",
			docstatus=0,
			employee="EMP-1",
			start_date="2026-12-01",
			end_date="2026-12-31",
			gross_pay=12000.0,
			deductions=[frappe._dict(salary_component="Tax", amount=100.0)],
		)
		with self._with_env(shift_docs={"Day Shift": shift}, attendances=atts):
			ded.on_salary_slip_validate(slip)
			amt_1 = slip.attendance_deduction_amount
			ded.on_salary_slip_validate(slip)
			amt_2 = slip.attendance_deduction_amount

		# 25% of (9000 / 30 = 300) = 75.0
		self.assertAlmostEqual(amt_1, 75.0, places=2)
		self.assertEqual(amt_1, amt_2)
		att_ded_rows = [d for d in slip.deductions if d.get("salary_component") == "Attendance Deduction"]
		self.assertEqual(len(att_ded_rows), 1)
		self.assertEqual(len(slip.attendance_deduction_details), 1)

		# Submitted slip untouched
		submitted = _Slip(
			name="SAL-SUB",
			docstatus=1,
			employee="EMP-1",
			start_date="2026-12-01",
			end_date="2026-12-31",
			attendance_deduction_amount=123.45,
			deductions=[],
		)
		with self._with_env(shift_docs={"Day Shift": shift}, attendances=atts):
			ded.on_salary_slip_validate(submitted)
		self.assertEqual(submitted.attendance_deduction_amount, 123.45)

	def test_09_slip_period_shorter_than_monthly_reset_period(self):
		"""Weekly slip with Monthly rules includes prior month occurrences for escalation, outputs only slip window."""
		ded = importlib.import_module("primer_mobile.hr.deductions")
		shift = _make_shift("Day Shift", reset_period="Monthly")
		atts = [
			{"name": "ATT-W1", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-02", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
			{"name": "ATT-W2", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-04", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
			# Slip spans only Dec 14..20 -> this 3rd monthly occurrence must escalate to 50%!
			{"name": "ATT-W3", "employee": "EMP-1", "docstatus": 1, "attendance_date": "2026-12-15", "shift": "Day Shift", "status": "Present", "late_minutes": 20},
		]
		with self._with_env(shift_docs={"Day Shift": shift}, attendances=atts):
			rows, total_days = ded.compute_attendance_deductions("EMP-1", "2026-12-14", "2026-12-20")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["attendance"], "ATT-W3")
		self.assertEqual(rows[0]["percent"], 50.0)
		self.assertAlmostEqual(total_days, 0.5, places=4)

	def test_10_api_summary_permissions_employee_sees_only_self(self):
		"""get_my_attendance_summary resolves active employee from session user and ignores external params."""
		frappe = sys.modules["frappe"]
		if not hasattr(frappe.utils, "get_first_day"):
			frappe.utils.get_first_day = lambda d: frappe.utils.getdate(d).replace(day=1)
		if not hasattr(frappe.utils, "get_last_day"):
			import calendar as _cal
			frappe.utils.get_last_day = lambda d: frappe.utils.getdate(d).replace(
				day=_cal.monthrange(frappe.utils.getdate(d).year, frappe.utils.getdate(d).month)[1]
			)
		hr_api = importlib.import_module("primer_mobile.api.v1.hr")
		orig_req = hr_api.require_mobile_session
		orig_emp = hr_api._get_active_employee
		orig_feat = hr_api._require_feature
		hr_api.require_mobile_session = lambda: None
		hr_api._get_active_employee = lambda: {"name": "EMP-OWN", "employee_name": "Self User"}
		hr_api._require_feature = lambda f: None
		seen_emp_filters = []
		shift = _make_shift("Day Shift")
		try:
			with self._with_env(shift_docs={"Day Shift": shift}):
				orig_fa = frappe.get_all
				def _cap_get_all(dt, filters=None, **kw):
					if dt == "Attendance":
						seen_emp_filters.append((filters or {}).get("employee"))
					return orig_fa(dt, filters=filters, **kw)
				frappe.get_all = _cap_get_all
				out = hr_api.get_my_attendance_summary(period_date="2026-12-10")
			self.assertEqual(out["employee"], "EMP-OWN")
			self.assertTrue(all(e == "EMP-OWN" for e in seen_emp_filters))
			self.assertTrue(out["estimated"])
		finally:
			hr_api.require_mobile_session = orig_req
			hr_api._get_active_employee = orig_emp
			hr_api._require_feature = orig_feat

	def test_11_field_visibility_default_deny_and_overrides(self):
		"""Default-deny hides technical suffixes/standard fields, keeps reqd, and honors overrides."""
		fv = importlib.import_module("primer_mobile.core.field_visibility")
		frappe = sys.modules["frappe"]

		self.assertTrue(fv.is_default_hidden(frappe._dict(fieldname="owner", fieldtype="Data"))[0])
		self.assertTrue(fv.is_default_hidden(frappe._dict(fieldname="employee_id", fieldtype="Data"))[0])
		self.assertTrue(fv.is_default_hidden(frappe._dict(fieldname="api_token", fieldtype="Data"))[0])
		self.assertTrue(fv.is_default_hidden(frappe._dict(fieldname="connection_url", fieldtype="Data"))[0])
		self.assertTrue(fv.is_default_hidden(frappe._dict(fieldname="empty_ro", fieldtype="Data", read_only=1), "", is_form_view=True)[0])
		# Required field is never hidden
		self.assertFalse(fv.is_default_hidden(frappe._dict(fieldname="customer_id", fieldtype="Data", reqd=1))[0])
		# Override forces visible
		self.assertTrue(fv.should_show_field(frappe._dict(fieldname="employee_id", fieldtype="Data"), override={"hidden": 0, "force_show": 1}, value="EMP-1"))

	def test_12_rename_legacy_names_dry_run(self):
		"""rename_legacy_names.run(dry_run=True) audits legacy hash names without mutating DB."""
		if "frappe.model.naming" not in sys.modules:
			naming_mod = types.ModuleType("frappe.model.naming")
			naming_mod.make_autoname = lambda s: s
			sys.modules["frappe.model.naming"] = naming_mod
			sys.modules["frappe.model"].naming = naming_mod
		renamer = importlib.import_module("primer_mobile.patches.rename_legacy_names")
		frappe = sys.modules["frappe"]
		self.assertTrue(renamer.looks_legacy_or_random("a1b2c3d4e5", expected_prefix="MDEV-.YYYY.-.#####"))
		self.assertFalse(renamer.looks_legacy_or_random("MDEV-2026-00001", expected_prefix="MDEV-.YYYY.-.#####"))
		orig_fa = frappe.get_all
		frappe.get_all = lambda dt, **kw: [{"name": "a1b2c3d4e5", "location_name": "HQ"}] if dt == "Mobile Location" else []
		try:
			res = renamer.run(dry_run=True)
		finally:
			frappe.get_all = orig_fa
		self.assertTrue(res["dry_run"])
		self.assertEqual(res["doctypes"]["Mobile Location"]["legacy_count"], 1)
		self.assertEqual(res["doctypes"]["Mobile Location"]["renamed"], 0)


if __name__ == "__main__":
	unittest.main()
