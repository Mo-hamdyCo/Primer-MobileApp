"""Opt-in demo data helper for manual QA of Attendance Deductions and Missions.

Usage:
  bench --site <site> execute primer_mobile.tests.seed_demo.run --kwargs "{'dry_run': True}"
  bench --site <site> execute primer_mobile.tests.seed_demo.run --kwargs "{'dry_run': False}"
  bench --site <site> execute primer_mobile.tests.seed_demo.cleanup
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe.utils import nowdate

from primer_mobile.hr import is_hrms_installed

TEST_SHIFT_NAME = "TEST-Day-Shift"
TEST_EMP_ID = "TEST-EMP-001"
TEST_MISSION_TITLE = "TEST-Client-Visit"


def run(dry_run: bool = True) -> dict[str, Any]:
	"""Create sample TEST- Shift Type, Employee, Shift Assignment, and Approved Mission (opt-in)."""
	if not is_hrms_installed():
		return {"ok": False, "reason": "HRMS app is not installed on this site.", "dry_run": bool(dry_run)}

	company = frappe.db.get_default("company") or frappe.db.get_value("Company", {}, "name")
	today = nowdate()
	plan = {
		"dry_run": bool(dry_run),
		"company": company,
		"shift_type": TEST_SHIFT_NAME,
		"employee": TEST_EMP_ID,
		"shift_assignment_start": today,
		"mission_title": TEST_MISSION_TITLE,
		"created": [],
		"skipped": [],
	}
	if dry_run:
		return plan

	# 1. Shift Type: TEST-Day-Shift (09:00 - 17:00, Monthly reset, thresholds 0)
	if not frappe.db.exists("Shift Type", TEST_SHIFT_NAME):
		st = frappe.get_doc(
			{
				"doctype": "Shift Type",
				"name": TEST_SHIFT_NAME,
				"__newname": TEST_SHIFT_NAME,
				"start_time": "09:00:00",
				"end_time": "17:00:00",
				"determine_check_in_and_check_out": "Alternating entries as IN and OUT during the same shift",
				"working_hours_calculation_based_on": "First Check-in and Last Check-out",
				"enable_entry_grace_period": 0,
				"enable_exit_grace_period": 0,
				"working_hours_threshold_for_half_day": 0,
				"working_hours_threshold_for_absent": 0,
				"enable_deduction_rules": 1,
				"reset_period": "Monthly",
				"deduction_rules": [
					{"rule_type": "Late Entry", "from_min": 1, "to_min": 15, "deduct_percent": 10, "frequency": 2},
					{"rule_type": "Late Entry", "from_min": 16, "to_min": 30, "deduct_percent": 25, "frequency": 2},
					{"rule_type": "Late Entry", "from_min": 31, "to_min": 60, "deduct_percent": 50, "frequency": 0},
					{"rule_type": "Missing Punch", "free_times": 2, "deduct_percent": 25},
				],
			}
		)
		st.insert(ignore_permissions=True)
		plan["created"].append(f"Shift Type: {st.name}")
	else:
		plan["skipped"].append(f"Shift Type: {TEST_SHIFT_NAME}")

	# 2. Employee: TEST-EMP-001
	if not frappe.db.exists("Employee", TEST_EMP_ID):
		gender = frappe.db.get_value("Gender", {}, "name") or "Male"
		emp = frappe.get_doc(
			{
				"doctype": "Employee",
				"employee": TEST_EMP_ID,
				"name": TEST_EMP_ID,
				"first_name": "TEST-Ahmed",
				"last_name": "QA",
				"gender": gender,
				"date_of_birth": "1995-01-01",
				"date_of_joining": today,
				"company": company,
				"status": "Active",
			}
		)
		emp.insert(ignore_permissions=True)
		emp_name = emp.name
		plan["created"].append(f"Employee: {emp_name}")
	else:
		emp_name = TEST_EMP_ID
		plan["skipped"].append(f"Employee: {emp_name}")

	# 3. Shift Assignment
	has_sa = frappe.db.exists(
		"Shift Assignment",
		{"employee": emp_name, "shift_type": TEST_SHIFT_NAME, "docstatus": 1},
	)
	if not has_sa:
		sa = frappe.get_doc(
			{
				"doctype": "Shift Assignment",
				"employee": emp_name,
				"shift_type": TEST_SHIFT_NAME,
				"start_date": today,
				"company": company,
				"status": "Active",
			}
		)
		sa.insert(ignore_permissions=True)
		sa.submit()
		plan["created"].append(f"Shift Assignment: {sa.name}")
	else:
		plan["skipped"].append(f"Shift Assignment: {has_sa}")

	# 4. Approved Mobile Mission (09:00 - 13:00)
	if frappe.db.table_exists("Mobile Mission") and not frappe.db.exists(
		"Mobile Mission", {"title": TEST_MISSION_TITLE, "employee": emp_name}
	):
		m_doc = frappe.get_doc(
			{
				"doctype": "Mobile Mission",
				"title": TEST_MISSION_TITLE,
				"employee": emp_name,
				"mission_date": today,
				"from_time": "09:00:00",
				"to_time": "13:00:00",
				"request_source": "Admin Assigned",
				"approval_status": "Approved",
				"status": "Planned",
				"allow_outdoor_checkin": 1,
				"notes": "TEST- Seeded demo mission (09:00 - 13:00)",
			}
		)
		m_doc.insert(ignore_permissions=True)
		plan["created"].append(f"Mobile Mission: {m_doc.name}")
	else:
		plan["skipped"].append(f"Mobile Mission: {TEST_MISSION_TITLE}")

	frappe.db.commit()
	return plan


def cleanup() -> dict[str, Any]:
	"""Remove ONLY TEST- records created by seed_demo.run(dry_run=False)."""
	deleted: list[str] = []

	# 1. TEST- Mobile Missions (+ synthetic Mission checkins)
	if frappe.db.table_exists("Mobile Mission"):
		for m_name in frappe.get_all("Mobile Mission", filters={"title": ["like", "TEST-%"]}, pluck="name"):
			frappe.delete_doc("Mobile Mission", m_name, ignore_permissions=True, force=True)
			deleted.append(f"Mobile Mission: {m_name}")

	if is_hrms_installed():
		# 2. Employee Checkins belonging to TEST- employees
		for c_name in frappe.get_all("Employee Checkin", filters={"employee": ["like", "TEST-%"]}, pluck="name"):
			frappe.delete_doc("Employee Checkin", c_name, ignore_permissions=True, force=True)
			deleted.append(f"Employee Checkin: {c_name}")

		# 3. Shift Assignments
		for sa_name in frappe.get_all("Shift Assignment", filters={"employee": ["like", "TEST-%"]}, fields=["name", "docstatus"]):
			doc = frappe.get_doc("Shift Assignment", sa_name["name"])
			if doc.docstatus == 1:
				doc.flags.ignore_permissions = True
				doc.cancel()
			frappe.delete_doc("Shift Assignment", doc.name, ignore_permissions=True, force=True)
			deleted.append(f"Shift Assignment: {doc.name}")

		# 4. Employee TEST-EMP-001
		if frappe.db.exists("Employee", TEST_EMP_ID):
			frappe.delete_doc("Employee", TEST_EMP_ID, ignore_permissions=True, force=True)
			deleted.append(f"Employee: {TEST_EMP_ID}")

		# 5. Shift Type TEST-Day-Shift
		if frappe.db.exists("Shift Type", TEST_SHIFT_NAME):
			frappe.delete_doc("Shift Type", TEST_SHIFT_NAME, ignore_permissions=True, force=True)
			deleted.append(f"Shift Type: {TEST_SHIFT_NAME}")

	frappe.db.commit()
	return {"ok": True, "deleted": deleted}
