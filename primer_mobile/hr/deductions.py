"""Attendance deduction rule validation, deterministic period calculation, Salary Slip hook, and Setup Check."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from primer_mobile.hr import is_hrms_installed

_WEEKDAY_MAP = {
	"Monday": 0,
	"Tuesday": 1,
	"Wednesday": 2,
	"Thursday": 3,
	"Friday": 4,
	"Saturday": 5,
	"Sunday": 6,
}

_RULE_ORDER = {"Late Entry": 0, "Early Exit": 1, "Missing Punch": 2}


def validate_shift_type_deduction_rules(doc, method: str | None = None) -> None:
	"""Shift Type validate hook: validate ranges, overlaps, percents, max 1 Missing Punch, and sort."""
	flags = getattr(frappe, "flags", None)
	if flags and (getattr(flags, "in_install", False) or getattr(flags, "in_migrate", False) or getattr(flags, "in_patch", False)):
		return
	if not is_hrms_installed():
		return

	rules = list(getattr(doc, "deduction_rules", None) or [])
	if not rules:
		return

	missing_punch_rows = []
	by_type: dict[str, list] = {"Late Entry": [], "Early Exit": []}

	for row in rules:
		rt = getattr(row, "rule_type", None) or ""
		pct = flt(getattr(row, "deduct_percent", 0))
		if pct < 0 or pct > 100:
			frappe.throw(
				_("Deduct % must be between 0 and 100 (row rule_type={0}). / نسبة الخصم يجب أن تكون بين 0 و 100%.").format(rt),
				frappe.ValidationError,
			)

		if rt == "Missing Punch":
			if cint(getattr(row, "free_times", 0)) < 0:
				frappe.throw(
					_("Free Times cannot be negative. / عدد مرات السماح لا يمكن أن يكون سالباً."),
					frappe.ValidationError,
				)
			missing_punch_rows.append(row)
			continue

		if rt not in by_type:
			frappe.throw(_("Invalid deduction rule type: {0}").format(rt), frappe.ValidationError)

		f_min = cint(getattr(row, "from_min", 0))
		t_min = cint(getattr(row, "to_min", 0))
		freq = cint(getattr(row, "frequency", 0))
		if f_min < 0:
			frappe.throw(
				_("From (Min) cannot be negative for {0}. / دقيقة البداية لا يمكن أن تكون سالبة.").format(rt),
				frappe.ValidationError,
			)
		if t_min <= f_min:
			frappe.throw(
				_("To (Min) ({0}) must be strictly greater than From (Min) ({1}) for {2}. / نهاية الشريحة يجب أن تكون أكبر من بدايتها.").format(
					t_min, f_min, rt
				),
				frappe.ValidationError,
			)
		if freq < 0:
			frappe.throw(_("Frequency cannot be negative. / التكرار لا يمكن أن يكون سالباً."), frappe.ValidationError)
		by_type[rt].append(row)

	if len(missing_punch_rows) > 1:
		frappe.throw(
			_("At most one Missing Punch rule row is allowed per Shift Type. / يُسمح بصف واحد فقط لقاعدة نسيان البصمة لكل وردية."),
			frappe.ValidationError,
		)

	sorted_all = []
	for rt in ("Late Entry", "Early Exit"):
		group = sorted(by_type[rt], key=lambda r: cint(getattr(r, "from_min", 0)))
		prev_to = None
		for row in group:
			f_min = cint(getattr(row, "from_min", 0))
			t_min = cint(getattr(row, "to_min", 0))
			if prev_to is not None and f_min <= prev_to:
				frappe.throw(
					_("Overlapping {0} brackets near {1}-{2} min. / شرائح متداخلة في {0} عند {1}-{2} دقيقة.").format(
						rt, f_min, t_min
					),
					frappe.ValidationError,
				)
			prev_to = t_min
			sorted_all.append(row)

	sorted_all.extend(missing_punch_rows)
	for i, row in enumerate(sorted_all, 1):
		if isinstance(row, dict):
			row["idx"] = i
		else:
			row.idx = i

	if hasattr(doc, "set"):
		doc.set("deduction_rules", sorted_all)
	else:
		doc.deduction_rules = sorted_all


def _first_weekday_num() -> int:
	try:
		first_day = frappe.db.get_single_value("System Settings", "first_day_of_the_week") or "Sunday"
		return _WEEKDAY_MAP.get(str(first_day).strip(), 6)
	except Exception:
		return 6


def get_period(target_date: date | str, reset_period: str = "Monthly") -> tuple[date, date]:
	"""Return inclusive (period_start, period_end) for Weekly, Half Month, or Monthly."""
	d = getdate(target_date)
	rp = (reset_period or "Monthly").strip()

	if rp == "Weekly":
		start_wd = _first_weekday_num()
		delta = (d.weekday() - start_wd) % 7
		start = d - timedelta(days=delta)
		return start, start + timedelta(days=6)

	if rp == "Half Month":
		last_dom = calendar.monthrange(d.year, d.month)[1]
		if d.day <= 15:
			return d.replace(day=1), d.replace(day=15)
		return d.replace(day=16), d.replace(day=last_dom)

	# Monthly (default)
	last_dom = calendar.monthrange(d.year, d.month)[1]
	return d.replace(day=1), d.replace(day=last_dom)


def _load_settings() -> dict[str, Any]:
	defaults = {
		"deduction_basis": "Base",
		"days_divisor": 30,
		"max_deduction_per_day": 100.0,
		"apply_on_status": {"Present", "Work From Home", "Half Day"},
	}
	try:
		if not frappe.db.table_exists("Attendance Deduction Settings"):
			return defaults
		doc = frappe.get_single("Attendance Deduction Settings")
		statuses = {
			row.get("status") if isinstance(row, dict) else getattr(row, "status", None)
			for row in (doc.get("apply_on_status") or [])
		}
		statuses.discard(None)
		statuses.discard("")
		return {
			"deduction_basis": getattr(doc, "deduction_basis", None) or "Base",
			"days_divisor": cint(getattr(doc, "days_divisor", None) or 30) or 30,
			"max_deduction_per_day": flt(getattr(doc, "max_deduction_per_day", None) or 100.0) or 100.0,
			"apply_on_status": statuses or defaults["apply_on_status"],
		}
	except Exception:
		return defaults


def _match_and_escalate(minutes: int, brackets: list[dict[str, Any]], counter_before: int) -> tuple[int | None, dict[str, Any] | None]:
	"""Find natural bracket index and escalated bracket for Late Entry / Early Exit."""
	if minutes <= 0 or not brackets:
		return None, None

	nat_idx: int | None = None
	for idx, b in enumerate(brackets):
		if b["from_min"] <= minutes <= b["to_min"]:
			nat_idx = idx
			break
	if nat_idx is None:
		if minutes > brackets[-1]["to_min"]:
			nat_idx = len(brackets) - 1
		else:
			# Below first from_min OR inside gap between brackets -> no deduction
			return None, None

	eff_idx = nat_idx
	rem = counter_before
	while eff_idx + 1 < len(brackets):
		freq = brackets[eff_idx]["frequency"]
		if freq > 0 and rem >= freq:
			rem -= freq
			eff_idx += 1
		else:
			break

	return nat_idx, brackets[eff_idx]


def _extract_shift_rules(shift_doc) -> tuple[str, dict[str, list[dict[str, Any]]], dict[str, Any] | None]:
	rp = getattr(shift_doc, "reset_period", None) or "Monthly"
	grouped: dict[str, list[dict[str, Any]]] = {"Late Entry": [], "Early Exit": []}
	missing_rule: dict[str, Any] | None = None

	for r in getattr(shift_doc, "deduction_rules", None) or []:
		rt = r.get("rule_type") if isinstance(r, dict) else getattr(r, "rule_type", "")
		pct = flt(r.get("deduct_percent") if isinstance(r, dict) else getattr(r, "deduct_percent", 0))
		if rt in grouped:
			grouped[rt].append(
				{
					"from_min": cint(r.get("from_min") if isinstance(r, dict) else getattr(r, "from_min", 0)),
					"to_min": cint(r.get("to_min") if isinstance(r, dict) else getattr(r, "to_min", 0)),
					"deduct_percent": pct,
					"frequency": cint(r.get("frequency") if isinstance(r, dict) else getattr(r, "frequency", 0)),
				}
			)
		elif rt == "Missing Punch" and missing_rule is None:
			missing_rule = {
				"free_times": cint(r.get("free_times") if isinstance(r, dict) else getattr(r, "free_times", 0)),
				"deduct_percent": pct,
			}

	for rt in grouped:
		grouped[rt].sort(key=lambda x: x["from_min"])
	return rp, grouped, missing_rule


def compute_attendance_deductions(
	employee: str,
	start_date: date | str,
	end_date: date | str,
) -> tuple[list[dict[str, Any]], float]:
	"""Compute deterministic attendance deduction rows and total deduction days for [start_date, end_date].

	Includes earlier days in the same reset period to evaluate period counters accurately,
	while emitting detail rows only for attendance_date inside [start_date, end_date].
	"""
	if not is_hrms_installed() or not employee:
		return [], 0.0

	s_date = getdate(start_date)
	e_date = getdate(end_date)
	if e_date < s_date:
		return [], 0.0

	settings = _load_settings()
	apply_statuses = list(settings["apply_on_status"])
	max_per_day = flt(settings["max_deduction_per_day"])

	earliest_start = min(
		get_period(s_date, "Weekly")[0],
		get_period(s_date, "Half Month")[0],
		get_period(s_date, "Monthly")[0],
	)

	attendances = frappe.get_all(
		"Attendance",
		filters={
			"employee": employee,
			"docstatus": 1,
			"attendance_date": ["between", [str(earliest_start), str(e_date)]],
			"status": ["in", apply_statuses],
		},
		fields=[
			"name",
			"attendance_date",
			"shift",
			"status",
			"late_minutes",
			"early_exit_minutes",
			"missing_punch",
		],
		order_by="attendance_date asc, name asc",
	)
	if not attendances:
		return [], 0.0

	shift_cache: dict[str, Any] = {}
	bracket_counters: dict[tuple[str, date, str, int], int] = {}
	missing_counters: dict[tuple[str, date], int] = {}

	out_rows: list[dict[str, Any]] = []
	total_days = 0.0

	for att in attendances:
		shift_name = att.get("shift")
		if not shift_name:
			continue
		if shift_name not in shift_cache:
			shift_cache[shift_name] = frappe.get_cached_doc("Shift Type", shift_name) if frappe.db.exists("Shift Type", shift_name) else None
		shift_doc = shift_cache[shift_name]
		if not shift_doc or not cint(getattr(shift_doc, "enable_deduction_rules", 0)):
			continue

		att_date = getdate(att.get("attendance_date"))
		rp, grouped, mp_rule = _extract_shift_rules(shift_doc)
		p_start, _p_end = get_period(att_date, rp)

		day_candidates: list[dict[str, Any]] = []

		# 1. Late Entry
		late_min = cint(att.get("late_minutes") or 0)
		if late_min > 0 and grouped["Late Entry"]:
			brackets = grouped["Late Entry"]
			# Lookup natural bracket first
			nat_idx_probe, _ = _match_and_escalate(late_min, brackets, 0)
			if nat_idx_probe is not None:
				ckey = (shift_name, p_start, "Late Entry", nat_idx_probe)
				c_before = bracket_counters.get(ckey, 0)
				bracket_counters[ckey] = c_before + 1
				_, eff_bracket = _match_and_escalate(late_min, brackets, c_before)
				if eff_bracket and eff_bracket["deduct_percent"] > 0:
					pct = flt(eff_bracket["deduct_percent"])
					label = f"{eff_bracket['from_min']}-{eff_bracket['to_min']}m @ {pct:g}%"
					if c_before > 0:
						label += f" (#{c_before + 1})"
					day_candidates.append(
						{
							"attendance": att.get("name"),
							"date": str(att_date),
							"type": "Late Entry",
							"minutes": late_min,
							"rule_applied": label,
							"percent": pct,
						}
					)

		# 2. Early Exit
		early_min = cint(att.get("early_exit_minutes") or 0)
		if early_min > 0 and grouped["Early Exit"]:
			brackets = grouped["Early Exit"]
			nat_idx_probe, _ = _match_and_escalate(early_min, brackets, 0)
			if nat_idx_probe is not None:
				ckey = (shift_name, p_start, "Early Exit", nat_idx_probe)
				c_before = bracket_counters.get(ckey, 0)
				bracket_counters[ckey] = c_before + 1
				_, eff_bracket = _match_and_escalate(early_min, brackets, c_before)
				if eff_bracket and eff_bracket["deduct_percent"] > 0:
					pct = flt(eff_bracket["deduct_percent"])
					label = f"{eff_bracket['from_min']}-{eff_bracket['to_min']}m @ {pct:g}%"
					if c_before > 0:
						label += f" (#{c_before + 1})"
					day_candidates.append(
						{
							"attendance": att.get("name"),
							"date": str(att_date),
							"type": "Early Exit",
							"minutes": early_min,
							"rule_applied": label,
							"percent": pct,
						}
					)

		# 3. Missing Punch
		mp = att.get("missing_punch") or "None"
		if mp in ("Missing IN", "Missing OUT") and mp_rule:
			mkey = (shift_name, p_start)
			m_before = missing_counters.get(mkey, 0)
			missing_counters[mkey] = m_before + 1
			if m_before >= mp_rule["free_times"] and mp_rule["deduct_percent"] > 0:
				pct = flt(mp_rule["deduct_percent"])
				day_candidates.append(
					{
						"attendance": att.get("name"),
						"date": str(att_date),
						"type": mp,
						"minutes": 0,
						"rule_applied": f"Missing Punch #{m_before + 1} (free {mp_rule['free_times']}) @ {pct:g}%",
						"percent": pct,
					}
				)

		# Emit rows ONLY inside [s_date, e_date], honoring max_deduction_per_day cap
		if s_date <= att_date <= e_date and day_candidates:
			remaining = max_per_day
			for row in day_candidates:
				if remaining <= 0:
					break
				applied_pct = min(flt(row["percent"]), remaining)
				remaining -= applied_pct
				if applied_pct <= 0:
					continue
				days_val = round(applied_pct / 100.0, 4)
				out_rows.append(
					{
						**row,
						"percent": round(applied_pct, 2),
						"days": days_val,
					}
				)
				total_days += days_val

	return out_rows, round(total_days, 4)


def get_employee_active_shift(employee: str, target_date: date | str | None = None) -> str | None:
	if not employee or not frappe.db.table_exists("Shift Assignment"):
		return None
	d_str = str(getdate(target_date or nowdate()))
	rows = frappe.get_all(
		"Shift Assignment",
		filters={"employee": employee, "docstatus": 1, "status": "Active", "start_date": ["<=", d_str]},
		fields=["shift_type", "end_date"],
		order_by="start_date desc",
		limit_page_length=5,
	)
	for r in rows:
		if not r.get("end_date") or str(r["end_date"]) >= d_str:
			return r.get("shift_type")
	return None


def get_deduction_preview(employee: str, target_date: date | str | None = None) -> dict[str, Any]:
	"""Return non-persistent attendance deduction estimate for the period containing target_date."""
	if not is_hrms_installed() or not employee:
		return {"estimated": True, "period_start": None, "period_end": None, "reset_period": "Monthly", "total_days": 0.0, "rows": []}

	d = getdate(target_date or nowdate())
	shift_name = get_employee_active_shift(employee, d)
	reset_period = "Monthly"
	if shift_name and frappe.db.exists("Shift Type", shift_name):
		reset_period = frappe.db.get_value("Shift Type", shift_name, "reset_period") or "Monthly"

	p_start, p_end = get_period(d, reset_period)
	rows, total_days = compute_attendance_deductions(employee, p_start, p_end)
	return {
		"estimated": True,
		"shift": shift_name,
		"reset_period": reset_period,
		"period_start": str(p_start),
		"period_end": str(p_end),
		"total_days": total_days,
		"rows": rows,
	}


def estimate_punch_deduction(
	employee: str,
	target_date: date | str | None,
	shift_name: str | None,
	late_minutes: int,
) -> dict[str, Any]:
	"""Return immediate estimated deduction for a live IN punch with late_minutes."""
	base = {
		"estimated": True,
		"percent": 0.0,
		"days": 0.0,
		"rule_applied": None,
		"period_total_days": 0.0,
	}
	if not is_hrms_installed() or not employee:
		return base
	d = getdate(target_date or nowdate())
	preview = get_deduction_preview(employee, d)
	base["period_total_days"] = flt(preview.get("total_days") or 0)
	if cint(late_minutes) <= 0:
		return base

	resolved_shift = shift_name or preview.get("shift") or get_employee_active_shift(employee, d)
	if not resolved_shift or not frappe.db.exists("Shift Type", resolved_shift):
		return base
	shift_doc = frappe.get_cached_doc("Shift Type", resolved_shift)
	if not cint(getattr(shift_doc, "enable_deduction_rules", 0)):
		return base

	rp, grouped, _mp = _extract_shift_rules(shift_doc)
	brackets = grouped.get("Late Entry") or []
	if not brackets:
		return base
	nat_idx, _b = _match_and_escalate(cint(late_minutes), brackets, 0)
	if nat_idx is None:
		return base

	p_start, p_end = get_period(d, rp)
	prior_rows = [
		r
		for r in preview.get("rows") or []
		if r.get("type") == "Late Entry"
		and str(p_start) <= str(r.get("date")) < str(d)
		and _match_and_escalate(cint(r.get("minutes") or 0), brackets, 0)[0] == nat_idx
	]
	c_before = len(prior_rows)
	_, eff_bracket = _match_and_escalate(cint(late_minutes), brackets, c_before)
	if not eff_bracket or flt(eff_bracket["deduct_percent"]) <= 0:
		return base

	pct = flt(eff_bracket["deduct_percent"])
	label = f"{eff_bracket['from_min']}-{eff_bracket['to_min']}m @ {pct:g}%"
	if c_before > 0:
		label += f" (#{c_before + 1})"
	return {
		"estimated": True,
		"percent": pct,
		"days": round(pct / 100.0, 4),
		"rule_applied": label,
		"period_total_days": round(base["period_total_days"] + (pct / 100.0), 4),
	}


def on_salary_slip_validate(slip, method: str | None = None) -> None:
	"""Salary Slip validate hook — runs AFTER SalarySlip.validate() / calculate_net_pay().

	NOTE ON TAXABLE INCOME: Because this hook runs after HRMS calculate_net_pay() and tax
	breakup calculation, the appended "Attendance Deduction" row reduces net_pay/rounded_total
	and does NOT reduce taxable income.
	Never modifies submitted slips (docstatus != 0).
	"""
	flags = getattr(frappe, "flags", None)
	if flags and (getattr(flags, "in_install", False) or getattr(flags, "in_migrate", False) or getattr(flags, "in_patch", False)):
		return
	if not is_hrms_installed():
		return
	if cint(getattr(slip, "docstatus", 0)) != 0:
		return
	if not getattr(slip, "employee", None) or not getattr(slip, "start_date", None) or not getattr(slip, "end_date", None):
		return

	# Check whether any shift has deduction rules enabled cleanly before scanning
	if not frappe.db.exists("Shift Type", {"enable_deduction_rules": 1}):
		return

	rows, total_days = compute_attendance_deductions(slip.employee, slip.start_date, slip.end_date)
	settings = _load_settings()
	divisor = cint(settings["days_divisor"]) or 30

	amount = 0.0
	if total_days > 0:
		if settings["deduction_basis"] == "Gross":
			basis = flt(getattr(slip, "gross_pay", 0))
		else:
			ssa = frappe.get_all(
				"Salary Structure Assignment",
				filters={"employee": slip.employee, "docstatus": 1, "from_date": ["<=", str(slip.start_date)]},
				fields=["base"],
				order_by="from_date desc",
				limit_page_length=1,
			)
			if not ssa:
				frappe.throw(
					_("Cannot compute Base attendance deduction: no submitted Salary Structure Assignment found for employee {0} on {1}. / لا يوجد تخصيص هيكل راتب معتمد لحساب خصم الحضور.").format(
						slip.employee, slip.start_date
					),
					frappe.ValidationError,
				)
			basis = flt(ssa[0].get("base"))
		prec = slip.precision("net_pay") if hasattr(slip, "precision") else 2
		amount = flt(total_days * (basis / divisor), prec)

	# Rebuild attendance_deduction_details table
	if hasattr(slip, "set"):
		slip.set("attendance_deduction_details", [])
		for r in rows:
			slip.append("attendance_deduction_details", r)
	else:
		slip.attendance_deduction_details = list(rows)

	slip.attendance_deduction_days = flt(total_days)
	slip.attendance_deduction_amount = flt(amount)

	# Idempotently replace prior Attendance Deduction component row
	existing_deductions = [
		d
		for d in (getattr(slip, "deductions", None) or [])
		if (d.get("salary_component") if isinstance(d, dict) else getattr(d, "salary_component", None)) != "Attendance Deduction"
	]
	if hasattr(slip, "set"):
		slip.set("deductions", [])
		for d in existing_deductions:
			slip.append("deductions", d)
	else:
		slip.deductions = existing_deductions

	if amount > 0:
		slip.append(
			"deductions",
			{
				"salary_component": "Attendance Deduction",
				"amount": amount,
				"default_amount": amount,
				"do_not_include_in_total": 0,
			},
		)

	# Recompute Salary Slip totals using installed HRMS method
	if hasattr(slip, "set_net_pay"):
		slip.set_net_pay()
	if hasattr(slip, "compute_year_to_date"):
		slip.compute_year_to_date()
	if hasattr(slip, "compute_month_to_date"):
		slip.compute_month_to_date()
	if hasattr(slip, "compute_component_wise_year_to_date"):
		slip.compute_component_wise_year_to_date()


@frappe.whitelist(methods=["GET", "POST"])
def run_setup_check() -> dict[str, Any]:
	"""Verify Attendance Deduction configuration without mutating any records."""
	if frappe.session.user == "Guest":
		frappe.throw(_("Authentication required."), frappe.AuthenticationError)
	if "System Manager" not in frappe.get_roles() and "HR Manager" not in frappe.get_roles() and "Mobile Admin" not in frappe.get_roles():
		frappe.throw(_("HR / Admin permissions required."), frappe.PermissionError)

	checks: list[dict[str, Any]] = []

	if not is_hrms_installed():
		checks.append(
			{
				"category": "HRMS",
				"item": "hrms app",
				"status": "FAIL",
				"message_en": "HRMS app is not installed on this site.",
				"message_ar": "تطبيق HRMS غير مثبت على هذا الموقع.",
				"recommended": "Install hrms app",
			}
		)
		return {"ok": False, "checks": checks}

	# 1. Settings check
	if not frappe.db.exists("DocType", "Attendance Deduction Settings"):
		checks.append(
			{
				"category": "Settings",
				"item": "Attendance Deduction Settings",
				"status": "FAIL",
				"message_en": "Attendance Deduction Settings DocType missing. Run bench migrate.",
				"message_ar": "مستند إعدادات الخصومات غير موجود.",
				"recommended": "bench migrate",
			}
		)
	else:
		s = frappe.get_single("Attendance Deduction Settings")
		divisor_ok = cint(s.days_divisor) > 0
		statuses_ok = bool(s.get("apply_on_status") or [])
		checks.append(
			{
				"category": "Settings",
				"item": "Attendance Deduction Settings",
				"status": "OK" if (divisor_ok and statuses_ok) else "WARNING",
				"message_en": f"Basis: {s.deduction_basis}, Divisor: {s.days_divisor}, Statuses: {len(s.get('apply_on_status') or [])}",
				"message_ar": f"الأساس: {s.deduction_basis}، المقسوم: {s.days_divisor}",
				"recommended": "days_divisor=30, statuses=[Present, Work From Home, Half Day]",
			}
		)

	# 2. Salary Component & Company Account rows
	if not frappe.db.exists("Salary Component", "Attendance Deduction"):
		checks.append(
			{
				"category": "Salary Component",
				"item": "Attendance Deduction",
				"status": "FAIL",
				"message_en": "Salary Component 'Attendance Deduction' does not exist.",
				"message_ar": "مكون الراتب 'Attendance Deduction' غير موجود.",
				"recommended": "Run bench migrate to create component",
			}
		)
	else:
		companies = frappe.get_all("Company", pluck="name")
		sc = frappe.get_doc("Salary Component", "Attendance Deduction")
		acct_companies = {a.company for a in (sc.get("accounts") or []) if getattr(a, "account", None)}
		missing_cos = [c for c in companies if c not in acct_companies]
		checks.append(
			{
				"category": "Salary Component",
				"item": "Attendance Deduction Accounts",
				"status": "OK" if not missing_cos else "FAIL",
				"message_en": "All companies have an Account configured."
				if not missing_cos
				else f"Missing Salary Component Account for company: {', '.join(missing_cos)}",
				"message_ar": "الحساب المحاسبي مضبوط لجميع الشركات."
				if not missing_cos
				else f"ينقص ربط الحساب المحاسبي لمكون الخصم للشركات: {', '.join(missing_cos)}",
				"recommended": "Add Deduction Expense/Payable Account per Company",
			}
		)

	# 3. Shift Types with enable_deduction_rules = 1
	enabled_shifts = frappe.get_all(
		"Shift Type",
		filters={"enable_deduction_rules": 1},
		pluck="name",
	)
	if not enabled_shifts:
		checks.append(
			{
				"category": "Shift Type",
				"item": "Enabled Shifts",
				"status": "WARNING",
				"message_en": "No Shift Type currently has enable_deduction_rules enabled.",
				"message_ar": "لا توجد أي وردية مفعّل عليها قواعد الخصم حتى الآن.",
				"recommended": "Enable rules on target Shift Types",
			}
		)
	for st_name in enabled_shifts:
		st = frappe.get_doc("Shift Type", st_name)
		issues = []
		if flt(st.working_hours_threshold_for_half_day) != 0:
			issues.append("working_hours_threshold_for_half_day != 0 (should be 0)")
		if flt(st.working_hours_threshold_for_absent) != 0:
			issues.append("working_hours_threshold_for_absent != 0 (should be 0)")
		if (st.working_hours_calculation_based_on or "") != "First Check-in and Last Check-out":
			issues.append("working_hours_calculation_based_on should be 'First Check-in and Last Check-out'")
		if cint(st.enable_late_entry_marking) and cint(st.late_entry_grace_period) > 0:
			issues.append("late_entry_grace_period > 0 (recommended 0 so shift rule handles grace)")
		if not (st.get("deduction_rules") or []):
			issues.append("no deduction_rules rows")

		checks.append(
			{
				"category": "Shift Type",
				"item": st_name,
				"status": "OK" if not issues else "WARNING",
				"message_en": "Shift settings match recommendations." if not issues else "; ".join(issues),
				"message_ar": "إعدادات الوردية متوافقة." if not issues else "يوصى بمراجعة: " + " | ".join(issues),
				"recommended": "Thresholds = 0, First Check-in & Last Check-out, Grace = 0",
			}
		)

	overall_ok = not any(c["status"] == "FAIL" for c in checks)
	return {"ok": overall_ok, "checks": checks}
