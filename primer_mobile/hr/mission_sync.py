"""Idempotent Mobile Mission <-> Employee Checkin synthetic punch sync."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import getdate

from primer_mobile.hr import is_hrms_installed
from primer_mobile.hr.deductions import get_employee_active_shift
from primer_mobile.primer_mobile_app.doctype.mobile_mission.mobile_mission import is_mission_effective


def _to_time(val) -> time | None:
	if val is None or val == "":
		return None
	if isinstance(val, time):
		return val
	if isinstance(val, timedelta):
		secs = int(val.total_seconds()) % 86400
		return time(secs // 3600, (secs % 3600) // 60, secs % 60)
	parts = [int(p) for p in str(val).strip().split(":")]
	return time(parts[0], parts[1] if len(parts) > 1 else 0, parts[2] if len(parts) > 2 else 0)


def _has_submitted_salary_slip(employee: str, att_date: str) -> str | None:
	if not frappe.db.table_exists("Salary Slip"):
		return None
	slips = frappe.get_all(
		"Salary Slip",
		filters={
			"employee": employee,
			"docstatus": 1,
			"start_date": ["<=", att_date],
			"end_date": [">=", att_date],
		},
		pluck="name",
		limit_page_length=1,
	)
	return slips[0] if slips else None


def sync_mission_checkins(mission_doc, *, is_trash: bool = False) -> None:
	"""Idempotently create or remove synthetic Mission Employee Checkin logs and refresh Attendance."""
	if not is_hrms_installed():
		return
	if not getattr(mission_doc, "employee", None) or not getattr(mission_doc, "mission_date", None):
		return

	employee = mission_doc.employee
	m_date_obj = getdate(mission_doc.mission_date)
	m_date = str(m_date_obj)

	existing_att = frappe.get_all(
		"Attendance",
		filters={"employee": employee, "attendance_date": m_date, "docstatus": 1},
		fields=["name", "shift"],
		limit_page_length=1,
	)
	if existing_att:
		slip_name = _has_submitted_salary_slip(employee, m_date)
		if slip_name:
			frappe.throw(
				_("Cannot modify mission check-ins: submitted Salary Slip {0} already covers {1}. / لا يمكن تعديل بصمات المأمورية لوجود قسيمة راتب معتمدة {0}.").format(
					slip_name, m_date
				),
				frappe.ValidationError,
			)

	cancelled_shift: str | None = None
	had_attendance = bool(existing_att)
	if existing_att:
		att_doc = frappe.get_doc("Attendance", existing_att[0]["name"])
		cancelled_shift = getattr(att_doc, "shift", None)
		att_doc.flags.ignore_permissions = True
		att_doc.cancel()
		frappe.db.set_value("Employee Checkin", {"attendance": att_doc.name}, "attendance", None, update_modified=False)

	# Delete existing synthetic Mission logs for this mission cleanly
	old_logs = frappe.get_all(
		"Employee Checkin",
		filters={"pm_mission": mission_doc.name, "pm_source": "Mission"},
		pluck="name",
	)
	for log_name in old_logs:
		frappe.delete_doc("Employee Checkin", log_name, ignore_permissions=True, force=True)

	# Create two synthetic logs if effective and not being trashed
	if not is_trash and is_mission_effective(mission_doc):
		ft = _to_time(getattr(mission_doc, "from_time", None))
		tt = _to_time(getattr(mission_doc, "to_time", None))
		if ft and tt:
			in_dt = datetime.combine(m_date_obj, ft)
			out_dt = datetime.combine(m_date_obj, tt)
			shift_name = cancelled_shift or get_employee_active_shift(employee, m_date_obj)
			for log_type, ts in (("IN", in_dt), ("OUT", out_dt)):
				cdict = {
					"doctype": "Employee Checkin",
					"employee": employee,
					"log_type": log_type,
					"time": ts,
					"device_id": f"MISSION-{mission_doc.name}",
					"skip_auto_attendance": 0,
					"pm_source": "Mission",
					"pm_mission": mission_doc.name,
					"location_status": "Mission",
					"late_minutes": 0,
				}
				if shift_name:
					cdict["shift"] = shift_name
				frappe.get_doc(cdict).insert(ignore_permissions=True)

	# Re-run HRMS v15 auto-attendance marking when an existing Attendance was cancelled
	if had_attendance:
		_remark_employee_day_attendance(employee, m_date_obj, preferred_shift=cancelled_shift)


def _remark_employee_day_attendance(employee: str, att_date, preferred_shift: str | None = None) -> None:
	d_str = str(att_date)
	logs = frappe.get_all(
		"Employee Checkin",
		filters={
			"employee": employee,
			"skip_auto_attendance": 0,
			"offshift": 0,
			"attendance": ("is", "not set"),
			"time": ["between", [f"{d_str} 00:00:00", f"{d_str} 23:59:59"]],
		},
		fields=["name", "employee", "log_type", "time", "shift", "shift_start", "shift_end", "shift_actual_start", "shift_actual_end", "device_id"],
		order_by="time asc",
	)
	if not logs:
		return

	shift_name = preferred_shift or logs[0].get("shift") or get_employee_active_shift(employee, att_date)
	if not shift_name or not frappe.db.exists("Shift Type", shift_name):
		return

	shift_doc = frappe.get_doc("Shift Type", shift_name)
	from hrms.hr.doctype.employee_checkin.employee_checkin import mark_attendance_and_link_log

	status, working_hours, late_entry, early_exit, in_time, out_time = shift_doc.get_attendance(logs)
	mark_attendance_and_link_log(
		logs,
		status,
		att_date,
		working_hours,
		late_entry,
		early_exit,
		in_time,
		out_time,
		shift_doc.name,
	)
