"""Employee Checkin & Attendance hooks for Google Maps links, mission coverage, late/early/missing facts."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import frappe
from frappe.utils import cint, flt, get_datetime, getdate

from primer_mobile.hr import is_hrms_installed
from primer_mobile.hr.deductions import get_employee_active_shift


def _to_time(val) -> time | None:
	if val is None or val == "":
		return None
	if isinstance(val, time):
		return val
	if isinstance(val, timedelta):
		secs = int(val.total_seconds()) % 86400
		return time(secs // 3600, (secs % 3600) // 60, secs % 60)
	if isinstance(val, datetime):
		return val.time()
	try:
		parts = [int(p) for p in str(val).strip().split(":")]
		return time(parts[0], parts[1] if len(parts) > 1 else 0, parts[2] if len(parts) > 2 else 0)
	except Exception:
		return None


def find_covering_effective_mission(employee: str, punch_dt: datetime) -> dict | None:
	"""Return active Approved non-cancelled Mobile Mission covering punch_dt if any."""
	if not employee or not punch_dt or not frappe.db.table_exists("Mobile Mission"):
		return None
	m_date = str(getdate(punch_dt))
	candidates = frappe.get_all(
		"Mobile Mission",
		filters={
			"employee": employee,
			"mission_date": m_date,
			"approval_status": "Approved",
			"status": ["!=", "Cancelled"],
		},
		fields=["name", "title", "mission_date", "from_time", "to_time", "allow_outdoor_checkin"],
		order_by="from_time asc",
	)
	punch_t = punch_dt.time()
	for m in candidates:
		ft = _to_time(m.get("from_time"))
		tt = _to_time(m.get("to_time"))
		if ft and tt and ft <= punch_t <= tt:
			return m
	return None


def _resolve_shift_start_dt(employee: str, punch_dt: datetime, shift_name: str | None = None, shift_start=None) -> datetime | None:
	if shift_start:
		return get_datetime(shift_start)
	st = shift_name or get_employee_active_shift(employee, getdate(punch_dt))
	if not st or not frappe.db.exists("Shift Type", st):
		return None
	st_time = frappe.db.get_value("Shift Type", st, "start_time")
	t = _to_time(st_time)
	if not t:
		return None
	return datetime.combine(getdate(punch_dt), t)


def on_employee_checkin_before_save(doc, method: str | None = None) -> None:
	flags = getattr(frappe, "flags", None)
	if flags and (getattr(flags, "in_install", False) or getattr(flags, "in_migrate", False) or getattr(flags, "in_patch", False)):
		return
	if not is_hrms_installed():
		return
	lat = getattr(doc, "latitude", None)
	lon = getattr(doc, "longitude", None)
	if lat not in (None, "") and lon not in (None, "") and (flt(lat) != 0.0 or flt(lon) != 0.0):
		doc.pm_maps_link = f"https://www.google.com/maps?q={flt(lat)},{flt(lon)}"


def on_employee_checkin_validate(doc, method: str | None = None) -> None:
	"""Employee Checkin before_insert / validate hook."""
	flags = getattr(frappe, "flags", None)
	if flags and (getattr(flags, "in_install", False) or getattr(flags, "in_migrate", False) or getattr(flags, "in_patch", False)):
		return
	if not is_hrms_installed():
		return

	on_employee_checkin_before_save(doc, method)

	employee = getattr(doc, "employee", None)
	raw_time = getattr(doc, "time", None)
	if not employee or not raw_time:
		return

	punch_dt = get_datetime(raw_time)

	# Cover by effective Mobile Mission if not already linked
	mission_row = None
	if getattr(doc, "pm_mission", None):
		if frappe.db.exists("Mobile Mission", doc.pm_mission):
			m_vals = frappe.db.get_value(
				"Mobile Mission",
				doc.pm_mission,
				["name", "title", "approval_status", "status", "allow_outdoor_checkin", "from_time", "to_time"],
				as_dict=True,
			)
			if m_vals and m_vals.get("approval_status") == "Approved" and m_vals.get("status") != "Cancelled":
				mission_row = m_vals
	else:
		mission_row = find_covering_effective_mission(employee, punch_dt)
		if mission_row:
			doc.pm_mission = mission_row["name"]

	if mission_row and cint(mission_row.get("allow_outdoor_checkin", 0)):
		if (getattr(doc, "location_status", None) or "") == "Outside Radius" or getattr(doc, "pm_source", None) == "Mission":
			doc.location_status = "Mission"

	# Compute late_minutes ONLY on first IN of shift day, never for pm_source == "Mission"
	if getattr(doc, "pm_source", None) == "Mission" or getattr(doc, "log_type", None) != "IN":
		doc.late_minutes = 0
		return

	# Check for any earlier IN punch on the same shift day (including synthetic Mission IN logs)
	day_str = str(getdate(punch_dt))
	day_start = getattr(doc, "shift_actual_start", None) or f"{day_str} 00:00:00"
	earlier_filters: dict = {
		"employee": employee,
		"log_type": "IN",
		"time": ["between", [str(day_start), str(punch_dt)]],
	}
	if getattr(doc, "name", None) and not getattr(doc, "__islocal", False):
		earlier_filters["name"] = ["!=", doc.name]

	earlier_ins = frappe.get_all("Employee Checkin", filters=earlier_filters, fields=["name", "time"], order_by="time asc", limit_page_length=1)
	if earlier_ins and get_datetime(earlier_ins[0]["time"]) <= punch_dt:
		# Not the first IN of the shift day -> e.g. real IN at 10:30 after Mission IN at 09:00
		doc.late_minutes = 0
		return

	shift_start_dt = _resolve_shift_start_dt(
		employee,
		punch_dt,
		shift_name=getattr(doc, "shift", None),
		shift_start=getattr(doc, "shift_start", None),
	)
	if shift_start_dt and punch_dt > shift_start_dt:
		doc.late_minutes = max(0, int((punch_dt - shift_start_dt).total_seconds() // 60))
	else:
		doc.late_minutes = 0


def on_attendance_before_validate(doc, method: str | None = None) -> None:
	"""Attendance before_validate hook (HRMS): populate late_minutes, early_exit_minutes, missing_punch, mission."""
	flags = getattr(frappe, "flags", None)
	if flags and (getattr(flags, "in_install", False) or getattr(flags, "in_migrate", False) or getattr(flags, "in_patch", False)):
		return
	if not is_hrms_installed():
		return

	# Attendance Request amnesty path: never count as missing punch
	if getattr(doc, "attendance_request", None):
		doc.missing_punch = "None"
		doc.late_minutes = 0
		doc.early_exit_minutes = 0
		return

	employee = getattr(doc, "employee", None)
	att_date = getattr(doc, "attendance_date", None)
	if not employee or not att_date:
		return

	d_obj = getdate(att_date)
	d_str = str(d_obj)

	# Fetch linked logs, or fallback to unlinked day logs (HRMS creates Attendance before linking checkins)
	logs = []
	if getattr(doc, "name", None):
		logs = frappe.get_all(
			"Employee Checkin",
			filters={"attendance": doc.name, "skip_auto_attendance": 0},
			fields=["name", "log_type", "time", "shift", "shift_start", "shift_end", "pm_mission", "pm_source"],
			order_by="time asc",
		)
	if not logs:
		day_filters: dict = {
			"employee": employee,
			"skip_auto_attendance": 0,
			"offshift": 0,
			"time": ["between", [f"{d_str} 00:00:00", f"{d_str} 23:59:59"]],
		}
		if getattr(doc, "shift", None):
			day_filters["shift"] = doc.shift
		logs = frappe.get_all(
			"Employee Checkin",
			filters=day_filters,
			fields=["name", "log_type", "time", "shift", "shift_start", "shift_end", "pm_mission", "pm_source"],
			order_by="time asc",
		)

	shift_name = getattr(doc, "shift", None) or (logs[0].get("shift") if logs else None) or get_employee_active_shift(employee, d_obj)
	shift_doc = frappe.get_cached_doc("Shift Type", shift_name) if (shift_name and frappe.db.exists("Shift Type", shift_name)) else None

	# Determine shift start / end datetimes
	shift_start_dt = get_datetime(logs[0]["shift_start"]) if (logs and logs[0].get("shift_start")) else None
	shift_end_dt = get_datetime(logs[0]["shift_end"]) if (logs and logs[0].get("shift_end")) else None
	if shift_doc:
		if not shift_start_dt and getattr(shift_doc, "start_time", None):
			st = _to_time(shift_doc.start_time)
			if st:
				shift_start_dt = datetime.combine(d_obj, st)
		if not shift_end_dt and getattr(shift_doc, "end_time", None):
			et = _to_time(shift_doc.end_time)
			if et:
				shift_end_dt = datetime.combine(d_obj, et)
				if shift_start_dt and shift_end_dt <= shift_start_dt:
					shift_end_dt += timedelta(days=1)

	in_dt = get_datetime(doc.in_time) if getattr(doc, "in_time", None) else (get_datetime(logs[0]["time"]) if logs else None)
	out_dt = get_datetime(doc.out_time) if getattr(doc, "out_time", None) else (get_datetime(logs[-1]["time"]) if len(logs) > 1 else None)

	doc.late_minutes = max(0, int((in_dt - shift_start_dt).total_seconds() // 60)) if (in_dt and shift_start_dt and in_dt > shift_start_dt) else 0
	doc.early_exit_minutes = max(0, int((shift_end_dt - out_dt).total_seconds() // 60)) if (out_dt and shift_end_dt and shift_end_dt > out_dt) else 0

	# Missing punch determination
	if not logs:
		doc.missing_punch = "None"
	else:
		det_mode = (getattr(shift_doc, "determine_check_in_and_check_out", None) or "") if shift_doc else ""
		is_strict = "Strictly based on Log Type" in det_mode
		if is_strict:
			n_in = sum(1 for l in logs if l.get("log_type") == "IN")
			n_out = sum(1 for l in logs if l.get("log_type") == "OUT")
			if n_in > n_out:
				doc.missing_punch = "Missing OUT"
			elif n_out > n_in:
				doc.missing_punch = "Missing IN"
			else:
				doc.missing_punch = "None"
		else:
			if len(logs) == 1:
				doc.missing_punch = "Missing IN" if logs[0].get("log_type") == "OUT" else "Missing OUT"
			elif len(logs) % 2 == 1:
				doc.missing_punch = "Missing OUT"
			else:
				doc.missing_punch = "None"

	doc.mission = next((l.get("pm_mission") for l in logs if l.get("pm_mission")), None)
