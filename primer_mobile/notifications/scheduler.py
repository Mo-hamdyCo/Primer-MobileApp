"""Scheduled notification triggers (5-minute cron and daily jobs).

All queries are indexed and cheap. Employees on approved leave or holiday are skipped.
Every emission includes daily state (today/tomorrow date string) for strict idempotency.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

import frappe
from frappe.utils import add_days, cint, getdate, now_datetime

from primer_mobile.notifications.emitter import emit


def _now() -> datetime:
	return now_datetime()


def _parse_time_val(val) -> time | None:
	if isinstance(val, time):
		return val
	if isinstance(val, timedelta):
		total = int(val.total_seconds()) % 86400
		return time(total // 3600, (total % 3600) // 60)
	try:
		parts = str(val).strip().split(":")
		return time(int(parts[0]), int(parts[1]))
	except Exception:
		return None


def _is_on_holiday(employee_id: str, check_date) -> bool:
	"""Check HRMS holiday list (uses HRMS helper when available, falls back cleanly)."""
	try:
		from erpnext.setup.doctype.employee.employee import is_holiday

		return bool(is_holiday(employee_id, check_date))
	except Exception:
		pass

	hl = frappe.db.get_value("Employee", employee_id, "holiday_list")
	if not hl and frappe.db.exists("Employee", employee_id):
		comp = frappe.db.get_value("Employee", employee_id, "company")
		if comp:
			hl = frappe.db.get_value("Company", comp, "default_holiday_list")
	if not hl:
		return False
	return bool(frappe.db.exists("Holiday", {"parent": hl, "holiday_date": str(check_date)}))


def _is_on_approved_leave(employee_id: str, check_date) -> bool:
	return bool(
		frappe.db.exists(
			"Leave Application",
			{
				"employee": employee_id,
				"docstatus": 1,
				"status": "Approved",
				"from_date": ["<=", str(check_date)],
				"to_date": [">=", str(check_date)],
			},
		)
	)


def _should_skip_employee_today(employee_id: str, check_date) -> bool:
	return _is_on_approved_leave(employee_id, check_date) or _is_on_holiday(employee_id, check_date)


def _minutes_diff(dt_now: datetime, target_t: time) -> float:
	target_dt = dt_now.replace(hour=target_t.hour, minute=target_t.minute, second=0, microsecond=0)
	return (target_dt - dt_now).total_seconds() / 60.0


def run_five_minute_jobs() -> None:
	"""Cron every 5 minutes: check-in start reminder, missed check-out, scheduled announcements, digest."""
	try:
		process_scheduled_announcements()
	except Exception:
		frappe.log_error(title="Primers Mobile: process_scheduled_announcements failed")

	try:
		settings = frappe.get_cached_doc("Primers Mobile Settings")
		if cint(getattr(settings, "reminders_enabled", 1)):
			run_checkin_reminders(settings)
	except Exception:
		frappe.log_error(title="Primers Mobile: run_checkin_reminders failed")

	try:
		_maybe_run_digest()
	except Exception:
		frappe.log_error(title="Primers Mobile: _maybe_run_digest failed")


def run_checkin_reminders(settings=None) -> dict[str, int]:
	"""Emit checkin.reminder_start and checkin.missed_out safely with daily dedup."""
	settings = settings or frappe.get_cached_doc("Primers Mobile Settings")
	before_min = max(1, cint(getattr(settings, "reminder_checkin_minutes_before", 15) or 15))
	after_min = max(1, cint(getattr(settings, "reminder_checkout_minutes_after", 30) or 30))

	now = _now()
	today = now.date()
	today_str = today.strftime("%Y-%m-%d")

	if not frappe.db.table_exists("Shift Assignment") or not frappe.db.table_exists("Shift Type"):
		return {"start_reminders": 0, "missed_out": 0}

	assignments = frappe.get_all(
		"Shift Assignment",
		filters={"docstatus": 1, "status": "Active", "start_date": ["<=", today_str]},
		fields=["name", "employee", "shift_type", "end_date"],
		limit_page_length=1000,
	)

	shift_cache: dict[str, dict] = {}
	start_count = 0
	missed_count = 0

	for a in assignments:
		if a.get("end_date") and getdate(a["end_date"]) < today:
			continue
		st_name = a.get("shift_type")
		if not st_name:
			continue
		if st_name not in shift_cache:
			shift_cache[st_name] = frappe.db.get_value(
				"Shift Type", st_name, ["start_time", "end_time"], as_dict=True
			) or {}
		st = shift_cache[st_name]
		start_t = _parse_time_val(st.get("start_time"))
		end_t = _parse_time_val(st.get("end_time"))
		if not start_t or not end_t:
			continue

		emp_id = a["employee"]
		emp_user = frappe.db.get_value("Employee", emp_id, "user_id")
		if not emp_user:
			continue

		if _should_skip_employee_today(emp_id, today):
			continue

		# 1. Start reminder: shift starts in ~before_min (+/- 3 min window) and no checkin today
		diff_to_start = _minutes_diff(now, start_t)
		if (before_min - 3) <= diff_to_start <= (before_min + 3):
			has_checkin = frappe.db.exists(
				"Employee Checkin",
				{"employee": emp_id, "time": [">=", f"{today_str} 00:00:00"]},
			)
			if not has_checkin:
				res = emit(
					"checkin.reminder_start",
					emp_user,
					doc={"doctype": "Employee", "name": emp_id},
					context={"start_time": start_t.strftime("%H:%M"), "state": f"start:{today_str}"},
					state=f"start:{today_str}",
				)
				start_count += res.get("created", 0)

		# 2. Missed check-out: shift ended ~after_min ago (+/- 3 min window) and last checkin is IN
		diff_after_end = -_minutes_diff(now, end_t)
		if (after_min - 3) <= diff_after_end <= (after_min + 3):
			last_log = frappe.get_all(
				"Employee Checkin",
				filters={"employee": emp_id, "time": [">=", f"{today_str} 00:00:00"]},
				fields=["log_type"],
				order_by="time desc",
				limit_page_length=1,
			)
			if last_log and last_log[0].get("log_type") == "IN":
				res = emit(
					"checkin.missed_out",
					emp_user,
					doc={"doctype": "Employee", "name": emp_id},
					context={"end_time": end_t.strftime("%H:%M"), "state": f"out:{today_str}"},
					state=f"out:{today_str}",
				)
				missed_count += res.get("created", 0)

	return {"start_reminders": start_count, "missed_out": missed_count}


def process_scheduled_announcements() -> int:
	if not frappe.db.table_exists("Mobile Announcement"):
		return 0
	now = _now()
	due = frappe.get_all(
		"Mobile Announcement",
		filters={"status": "Scheduled", "send_at": ["<=", now]},
		pluck="name",
		limit_page_length=20,
	)
	sent = 0
	for name in due:
		try:
			from primer_mobile.primer_mobile_app.doctype.mobile_announcement.mobile_announcement import send_now

			send_now(name)
			sent += 1
		except Exception:
			frappe.log_error(title=f"Scheduled Mobile Announcement failed: {name}")
	return sent


def _maybe_run_digest() -> None:
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	digest_t = _parse_time_val(getattr(settings, "digest_time", None) or "09:00:00")
	if not digest_t:
		return
	now = _now()
	diff = abs(_minutes_diff(now, digest_t))
	if diff <= 5:
		run_approvals_digest()


def run_approvals_digest() -> int:
	"""Send daily pending approvals digest per approver (with daily dedup)."""
	today_str = _now().strftime("%Y-%m-%d")
	counts: dict[str, int] = {}

	if frappe.db.table_exists("Workflow Action"):
		for row in frappe.get_all("Workflow Action", filters={"status": "Open"}, fields=["user"]):
			u = row.get("user")
			if u:
				counts[u] = counts.get(u, 0) + 1

	if frappe.db.table_exists("Leave Application"):
		for row in frappe.get_all(
			"Leave Application",
			filters={"docstatus": 0, "status": "Open", "leave_approver": ["is", "set"]},
			fields=["leave_approver"],
		):
			u = row.get("leave_approver")
			if u:
				counts[u] = counts.get(u, 0) + 1

	created = 0
	for user, count in counts.items():
		if count <= 0:
			continue
		res = emit(
			"approvals.digest",
			user,
			context={"count": count, "state": today_str},
			state=today_str,
		)
		created += res.get("created", 0)
	return created


def run_daily_jobs() -> None:
	"""Daily notification jobs: holidays tomorrow, birthdays, anniversaries, contract/probation ending."""
	for fn in (
		run_upcoming_holiday_notices,
		run_birthday_and_anniversary_notices,
		run_hr_contract_probation_alerts,
	):
		try:
			fn()
		except Exception:
			frappe.log_error(title=f"Primers Mobile daily job {fn.__name__} failed")


def run_upcoming_holiday_notices() -> int:
	if not frappe.db.table_exists("Holiday"):
		return 0
	tomorrow = add_days(_now().date(), 1)
	tom_str = getdate(tomorrow).strftime("%Y-%m-%d")
	holidays = frappe.get_all(
		"Holiday",
		filters={"holiday_date": tom_str},
		fields=["parent", "description"],
	)
	if not holidays:
		return 0

	desc_by_list = {h["parent"]: (h.get("description") or "Official Holiday") for h in holidays}
	emps = frappe.get_all(
		"Employee",
		filters={"status": "Active", "holiday_list": ["in", list(desc_by_list.keys())], "user_id": ["is", "set"]},
		fields=["name", "user_id", "holiday_list"],
	)
	created = 0
	for e in emps:
		res = emit(
			"holiday.upcoming",
			e["user_id"],
			doc={"doctype": "Employee", "name": e["name"]},
			context={"description": desc_by_list.get(e["holiday_list"], ""), "state": tom_str},
			state=tom_str,
		)
		created += res.get("created", 0)
	return created


def run_birthday_and_anniversary_notices() -> int:
	today = _now().date()
	today_str = today.strftime("%Y-%m-%d")
	emps = frappe.get_all(
		"Employee",
		filters={"status": "Active", "user_id": ["is", "set"]},
		fields=["name", "employee_name", "user_id", "date_of_birth", "date_of_joining"],
	)
	created = 0
	for e in emps:
		dob = getdate(e["date_of_birth"]) if e.get("date_of_birth") else None
		if dob and dob.month == today.month and dob.day == today.day:
			res = emit(
				"employee.birthday",
				e["user_id"],
				doc={"doctype": "Employee", "name": e["name"], "employee_name": e.get("employee_name")},
				context={"employee_name": e.get("employee_name"), "state": today_str},
				state=today_str,
			)
			created += res.get("created", 0)

		doj = getdate(e["date_of_joining"]) if e.get("date_of_joining") else None
		if doj and doj.year < today.year and doj.month == today.month and doj.day == today.day:
			years = today.year - doj.year
			res = emit(
				"employee.anniversary",
				e["user_id"],
				doc={"doctype": "Employee", "name": e["name"], "employee_name": e.get("employee_name")},
				context={"years": years, "employee_name": e.get("employee_name"), "state": today_str},
				state=today_str,
			)
			created += res.get("created", 0)
	return created


def _get_hr_alert_users() -> list[str]:
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	raw_roles = getattr(settings, "hr_alert_roles", None) or "HR Manager"
	roles = [r.strip() for r in raw_roles.split(",") if r.strip()]
	if not roles:
		return []
	return list(set(frappe.get_all("Has Role", filters={"role": ["in", roles], "parenttype": "User"}, pluck="parent")))


def run_hr_contract_probation_alerts(days_ahead: int = 14) -> int:
	today = _now().date()
	today_str = today.strftime("%Y-%m-%d")
	horizon_str = getdate(add_days(today, days_ahead)).strftime("%Y-%m-%d")
	hr_users = _get_hr_alert_users()
	if not hr_users:
		return 0

	created = 0
	if frappe.db.has_column("Employee", "contract_end_date"):
		ending = frappe.get_all(
			"Employee",
			filters={"status": "Active", "contract_end_date": ["between", [today_str, horizon_str]]},
			fields=["name", "employee_name", "contract_end_date"],
		)
		for e in ending:
			res = emit(
				"employee.contract_ending",
				hr_users,
				doc={"doctype": "Employee", "name": e["name"], "employee_name": e.get("employee_name")},
				context={"end_date": str(e["contract_end_date"]), "employee_name": e.get("employee_name"), "state": today_str},
				state=f"contract:{today_str}",
			)
			created += res.get("created", 0)

	if frappe.db.has_column("Employee", "final_confirmation_date"):
		prob = frappe.get_all(
			"Employee",
			filters={"status": "Active", "final_confirmation_date": ["between", [today_str, horizon_str]]},
			fields=["name", "employee_name", "final_confirmation_date"],
		)
		for e in prob:
			res = emit(
				"employee.probation_ending",
				hr_users,
				doc={"doctype": "Employee", "name": e["name"], "employee_name": e.get("employee_name")},
				context={"end_date": str(e["final_confirmation_date"]), "employee_name": e.get("employee_name"), "state": today_str},
				state=f"probation:{today_str}",
			)
			created += res.get("created", 0)
	return created
