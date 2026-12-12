"""Mobile Field Missions API endpoints (Admin-assigned + Employee requests + Approvals)."""

from __future__ import annotations

import json
import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, nowdate

from primer_mobile.core.access import get_employee
from primer_mobile.core.mobile_api import require_mobile_session

_PRIVILEGED_ROLES = {"Administrator", "System Manager", "HR Manager", "Mobile Admin"}


def _require_missions_enabled() -> object:
	require_mobile_session()
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	raw = getattr(settings, "missions_enabled", None)
	if raw is not None and not cint(raw):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("خدمة المأموريات غير مفعّلة حالياً من الإعدادات."), frappe.PermissionError, title="FEATURE_DISABLED")
	return settings


def _require_employee() -> dict:
	emp = get_employee(frappe.session.user)
	if not emp:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("حسابك غير مرتبط بسجل موظف فعّال."), frappe.PermissionError, title="NO_ACTIVE_EMPLOYEE")
	return emp


def _is_privileged(user: str | None = None) -> bool:
	u = user or frappe.session.user
	return u == "Administrator" or bool(set(frappe.get_roles(u)) & _PRIVILEGED_ROLES)


def _resolve_approver(emp: dict) -> str | None:
	row = (
		frappe.db.get_value("Employee", emp["name"], ["leave_approver", "reports_to"], as_dict=True)
		or {}
	)
	approver = row.get("leave_approver")
	if not approver and row.get("reports_to"):
		approver = frappe.db.get_value("Employee", row.get("reports_to"), "user_id")
	if not approver and frappe.db.exists("User", "Administrator"):
		approver = None
	return approver


def _load_accessible_mission(name: str, employee_name: str | None):
	if not name or not frappe.db.exists("Mobile Mission", name):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("المأمورية غير موجودة."), frappe.DoesNotExistError, title="NOT_FOUND")
	doc = frappe.get_doc("Mobile Mission", name)
	user = frappe.session.user
	if (
		doc.employee != employee_name
		and getattr(doc, "approver", None) != user
		and not _is_privileged(user)
	):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("ليس لديك صلاحية الوصول إلى هذه المأمورية."), frappe.PermissionError, title="PERMISSION_DENIED")
	return doc


def _format_time(val) -> str | None:
	if val in (None, ""):
		return None
	s = str(val).strip()
	# Normalize "09:30:00" -> "09:30"
	parts = s.split(":")
	if len(parts) >= 2:
		return f"{parts[0].zfill(2)}:{parts[1].zfill(2)}"
	return s


def _serialize_mission(doc, employee_name: str | None = None) -> dict:
	user = frappe.session.user
	approval_status = getattr(doc, "approval_status", None) or "Approved"
	request_source = getattr(doc, "request_source", None) or "Admin Assigned"
	is_locked = bool(cint(getattr(doc, "is_locked_for_employee", 0)) or approval_status == "Approved")
	is_owner = bool(employee_name and doc.employee == employee_name)
	privileged = _is_privileged(user)
	can_edit = bool(
		(is_owner and request_source == "Employee Request" and approval_status == "Pending Approval" and not is_locked)
		or privileged
	)
	can_approve = bool(
		approval_status == "Pending Approval"
		and (getattr(doc, "approver", None) == user or privileged)
		and not is_owner
	)

	stops = []
	for s in getattr(doc, "stops", None) or []:
		stops.append(
			{
				"name": getattr(s, "name", None),
				"stop_title": getattr(s, "stop_title", None),
				"customer_or_party": getattr(s, "customer_or_party", None),
				"address": getattr(s, "address", None),
				"latitude": flt(getattr(s, "latitude", 0)) if getattr(s, "latitude", None) is not None else None,
				"longitude": flt(getattr(s, "longitude", 0)) if getattr(s, "longitude", None) is not None else None,
				"radius_meters": cint(getattr(s, "radius_meters", 300) or 300),
				"status": getattr(s, "status", "Pending"),
				"arrived_at": str(getattr(s, "arrived_at", "") or "") or None,
				"completed_at": str(getattr(s, "completed_at", "") or "") or None,
				"notes": getattr(s, "notes", None),
				"photo_file": getattr(s, "photo_file", None),
			}
		)
	expenses = []
	for e in getattr(doc, "expenses", None) or []:
		expenses.append(
			{
				"name": getattr(e, "name", None),
				"expense_type": getattr(e, "expense_type", None),
				"amount": flt(getattr(e, "amount", 0)),
				"description": getattr(e, "description", None),
				"receipt_file": getattr(e, "receipt_file", None),
				"expense_claim": getattr(e, "expense_claim", None),
			}
		)
	return {
		"name": doc.name,
		"title": doc.title,
		"mission_type": doc.mission_type,
		"request_source": request_source,
		"approval_status": approval_status,
		"approver": getattr(doc, "approver", None),
		"approved_by": getattr(doc, "approved_by", None),
		"approved_at": str(getattr(doc, "approved_at", "") or "") or None,
		"rejection_reason": getattr(doc, "rejection_reason", None),
		"is_locked_for_employee": is_locked,
		"can_edit": can_edit,
		"can_approve": can_approve,
		"can_toggle_outdoor_checkin": privileged,
		"employee": doc.employee,
		"employee_name": getattr(doc, "employee_name", None),
		"mission_date": str(doc.mission_date),
		"from_time": _format_time(getattr(doc, "from_time", None)),
		"to_time": _format_time(getattr(doc, "to_time", None)),
		"status": doc.status,
		"allow_outdoor_checkin": bool(cint(getattr(doc, "allow_outdoor_checkin", 1))),
		"started_at": str(getattr(doc, "started_at", "") or "") or None,
		"completed_at": str(getattr(doc, "completed_at", "") or "") or None,
		"total_expenses": flt(getattr(doc, "total_expenses", 0)),
		"notes": getattr(doc, "notes", None),
		"stops": stops,
		"expenses": expenses,
	}


@frappe.whitelist(methods=["GET", "POST"])
def list_missions(
	status: str | None = None,
	approval_status: str | None = None,
	scope: str = "mine",
	page: int = 1,
	page_size: int = 20,
) -> dict:
	"""List missions assigned to the employee, requested by them, or awaiting their approval."""
	_require_missions_enabled()
	user = frappe.session.user
	emp = get_employee(user)
	privileged = _is_privileged(user)

	page = max(cint(page), 1)
	page_size = min(max(cint(page_size or 20), 1), 50)

	filters: dict = {}
	if scope == "pending_approval":
		filters["approval_status"] = "Pending Approval"
		if not privileged:
			filters["approver"] = user
	else:
		if not emp and not privileged:
			frappe.local.response.http_status_code = 403
			frappe.throw(_("حسابك غير مرتبط بسجل موظف فعّال."), frappe.PermissionError, title="NO_ACTIVE_EMPLOYEE")
		if emp:
			filters["employee"] = emp["name"]
		if status:
			filters["status"] = status
		if approval_status:
			filters["approval_status"] = approval_status

	rows = frappe.get_all(
		"Mobile Mission",
		filters=filters,
		fields=[
			"name",
			"title",
			"mission_type",
			"request_source",
			"approval_status",
			"approver",
			"is_locked_for_employee",
			"employee",
			"employee_name",
			"mission_date",
			"from_time",
			"to_time",
			"status",
			"allow_outdoor_checkin",
			"total_expenses",
		],
		order_by="mission_date desc, modified desc",
		start=(page - 1) * page_size,
		page_length=page_size + 1,
	)

	pending_filters: dict = {"approval_status": "Pending Approval"}
	if not privileged:
		pending_filters["approver"] = user
	pending_approval_count = cint(frappe.db.count("Mobile Mission", filters=pending_filters))

	missions_out = []
	for r in rows[:page_size]:
		r_app = r.get("approval_status") or "Approved"
		r_src = r.get("request_source") or "Admin Assigned"
		r_locked = bool(cint(r.get("is_locked_for_employee")) or r_app == "Approved")
		is_owner = bool(emp and r.get("employee") == emp["name"])
		missions_out.append(
			{
				"name": r.name,
				"title": r.title,
				"mission_type": r.mission_type,
				"request_source": r_src,
				"approval_status": r_app,
				"approver": r.get("approver"),
				"is_locked_for_employee": r_locked,
				"can_edit": bool(
					(is_owner and r_src == "Employee Request" and r_app == "Pending Approval" and not r_locked)
					or privileged
				),
				"can_approve": bool(
					r_app == "Pending Approval"
					and (r.get("approver") == user or privileged)
					and not (is_owner and not privileged)
				),
				"employee": r.get("employee"),
				"employee_name": r.get("employee_name"),
				"mission_date": str(r.mission_date),
				"from_time": _format_time(r.get("from_time")),
				"to_time": _format_time(r.get("to_time")),
				"status": r.status,
				"allow_outdoor_checkin": bool(cint(r.get("allow_outdoor_checkin", 1))),
				"total_expenses": flt(r.get("total_expenses", 0)),
			}
		)

	return {
		"missions": missions_out,
		"page": page,
		"page_size": page_size,
		"has_more": len(rows) > page_size,
		"pending_approval_count": pending_approval_count,
	}


@frappe.whitelist(methods=["GET", "POST"])
def get_mission(name: str) -> dict:
	"""Fetch full Mobile Mission details including stops, expenses, and approval flags."""
	_require_missions_enabled()
	emp = get_employee(frappe.session.user)
	emp_name = emp["name"] if emp else None
	doc = _load_accessible_mission(name, emp_name)
	return {"mission": _serialize_mission(doc, emp_name)}


def _parse_expenses_arg(expenses) -> list[dict]:
	if not expenses:
		return []
	if isinstance(expenses, str):
		try:
			parsed = json.loads(expenses)
			return [e for e in parsed if isinstance(e, dict)] if isinstance(parsed, list) else []
		except Exception:
			return []
	if isinstance(expenses, list):
		return [e for e in expenses if isinstance(e, dict)]
	return []


@frappe.whitelist(methods=["POST"])
def create_mission_request(
	title: str,
	mission_date: str | None = None,
	from_time: str | None = None,
	to_time: str | None = None,
	notes: str | None = None,
	mission_type: str | None = None,
	destination: str | None = None,
	expenses: list | str | None = None,
	allow_outdoor_checkin: int | bool | None = None,
) -> dict:
	"""Allow employee to submit a mission request with time window, description, and optional expenses."""
	_require_missions_enabled()
	emp = _require_employee()

	clean_title = (title or "").strip()
	if not clean_title:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("يرجى إدخال عنوان المأمورية."), frappe.ValidationError, title="TITLE_REQUIRED")

	if not (from_time and str(from_time).strip()) or not (to_time and str(to_time).strip()):
		frappe.local.response.http_status_code = 400
		frappe.throw(
			_("يرجى تحديد وقت بداية ونهاية المأمورية (from_time و to_time)."),
			frappe.ValidationError,
			title="TIMES_REQUIRED",
		)

	privileged = _is_privileged(frappe.session.user)
	outdoor_flag = (
		cint(allow_outdoor_checkin)
		if (privileged and allow_outdoor_checkin is not None)
		else 1
	)

	approver = _resolve_approver(emp)
	payload: dict = {
		"doctype": "Mobile Mission",
		"naming_series": "MM-.YYYY.-.#####",
		"title": clean_title,
		"mission_type": mission_type or None,
		"request_source": "Employee Request",
		"approval_status": "Pending Approval",
		"approver": approver,
		"is_locked_for_employee": 0,
		"employee": emp["name"],
		"mission_date": mission_date or nowdate(),
		"from_time": str(from_time).strip(),
		"to_time": str(to_time).strip(),
		"status": "Planned",
		"allow_outdoor_checkin": outdoor_flag,
		"notes": (notes or "").strip() or None,
		"stops": [],
		"expenses": [],
	}

	if destination and str(destination).strip():
		payload["stops"].append(
			{
				"stop_title": str(destination).strip(),
				"customer_or_party": str(destination).strip(),
				"status": "Pending",
			}
		)

	for exp in _parse_expenses_arg(expenses):
		amt = flt(exp.get("amount"))
		exp_type = (exp.get("expense_type") or "").strip()
		if amt > 0 and exp_type:
			payload["expenses"].append(
				{
					"expense_type": exp_type,
					"amount": amt,
					"description": (exp.get("description") or "").strip() or None,
				}
			)

	doc = frappe.get_doc(payload)
	doc.insert(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp["name"])}


@frappe.whitelist(methods=["POST"])
def update_mission_request(
	name: str,
	title: str | None = None,
	mission_date: str | None = None,
	from_time: str | None = None,
	to_time: str | None = None,
	notes: str | None = None,
	destination: str | None = None,
	expenses: list | str | None = None,
	allow_outdoor_checkin: int | bool | None = None,
) -> dict:
	"""Update a Pending Approval employee mission request. Blocked once approved."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_accessible_mission(name, emp["name"])
	privileged = _is_privileged(frappe.session.user)

	if not privileged and (
		getattr(doc, "approval_status", "Approved") == "Approved"
		or cint(getattr(doc, "is_locked_for_employee", 0))
	):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("لا يمكن تعديل المأمورية بعد اعتمادها."), frappe.PermissionError, title="MISSION_LOCKED")

	if title is not None and title.strip():
		doc.title = title.strip()
	if mission_date is not None:
		doc.mission_date = mission_date
	if from_time is not None:
		doc.from_time = from_time or None
	if to_time is not None:
		doc.to_time = to_time or None
	if notes is not None:
		doc.notes = notes.strip() or None
	if privileged and allow_outdoor_checkin is not None:
		doc.allow_outdoor_checkin = cint(allow_outdoor_checkin)

	if destination is not None and str(destination).strip():
		if getattr(doc, "stops", None):
			doc.stops[0].stop_title = str(destination).strip()
		else:
			doc.append("stops", {"stop_title": str(destination).strip(), "status": "Pending"})

	if expenses is not None:
		parsed_exps = _parse_expenses_arg(expenses)
		doc.expenses = []
		for exp in parsed_exps:
			amt = flt(exp.get("amount"))
			exp_type = (exp.get("expense_type") or "").strip()
			if amt > 0 and exp_type:
				doc.append(
					"expenses",
					{
						"expense_type": exp_type,
						"amount": amt,
						"description": (exp.get("description") or "").strip() or None,
					},
				)

	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp["name"])}


@frappe.whitelist(methods=["POST"])
def approve_mission(name: str, comment: str | None = None) -> dict:
	"""Approve a Pending Approval mission and lock it for employee editing."""
	settings = _require_missions_enabled()
	emp = get_employee(frappe.session.user)
	emp_name = emp["name"] if emp else None
	doc = _load_accessible_mission(name, emp_name)
	user = frappe.session.user
	privileged = _is_privileged(user)

	if getattr(doc, "approver", None) != user and not privileged:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("أنت غير مخوّل لاعتماد هذه المأمورية."), frappe.PermissionError, title="PERMISSION_DENIED")

	if emp_name and doc.employee == emp_name:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("لا يمكن اعتماد طلب مأمورية خاص بك."), frappe.PermissionError, title="SELF_APPROVAL_DENIED")

	doc.approval_status = "Approved"
	doc.is_locked_for_employee = 1
	doc.approved_by = user
	doc.approved_at = now_datetime()
	doc.rejection_reason = None
	if doc.status == "Cancelled":
		doc.status = "Planned"

	# Auto-create Expense Claims on approval if configured and mission had requested expenses
	if cint(getattr(settings, "mission_auto_create_expense_claim", 1)) and frappe.db.exists("DocType", "Expense Claim"):
		for exp_row in getattr(doc, "expenses", None) or []:
			if not getattr(exp_row, "expense_claim", None) and flt(exp_row.amount) > 0:
				exp_row.expense_claim = _maybe_create_expense_claim(
					doc.employee,
					doc.name,
					exp_row.expense_type,
					flt(exp_row.amount),
					exp_row.description,
				)

	doc.flags.mission_execution_update = True
	doc.save(ignore_permissions=True)
	if comment and hasattr(doc, "add_comment"):
		try:
			doc.add_comment("Comment", text=f"Approved via mobile: {comment}")
		except Exception:
			pass
	return {"ok": True, "mission": _serialize_mission(doc, emp_name)}


@frappe.whitelist(methods=["POST"])
def reject_mission(name: str, reason: str | None = None) -> dict:
	"""Reject a Pending Approval mission with a required reason."""
	_require_missions_enabled()
	emp = get_employee(frappe.session.user)
	emp_name = emp["name"] if emp else None
	doc = _load_accessible_mission(name, emp_name)
	user = frappe.session.user
	privileged = _is_privileged(user)

	if getattr(doc, "approver", None) != user and not privileged:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("أنت غير مخوّل لرفض هذه المأمورية."), frappe.PermissionError, title="PERMISSION_DENIED")

	clean_reason = (reason or "").strip()
	if not clean_reason:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("يرجى كتابة سبب الرفض."), frappe.ValidationError, title="REASON_REQUIRED")

	doc.approval_status = "Rejected"
	doc.status = "Cancelled"
	doc.rejection_reason = clean_reason
	doc.is_locked_for_employee = 0
	doc.flags.mission_execution_update = True
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp_name)}


def _require_approved_for_execution(doc) -> None:
	app_status = getattr(doc, "approval_status", "Approved") or "Approved"
	if app_status == "Pending Approval":
		frappe.local.response.http_status_code = 400
		frappe.throw(_("المأمورية في انتظار اعتماد المدير أولاً."), frappe.ValidationError, title="PENDING_APPROVAL")
	if app_status == "Rejected":
		frappe.local.response.http_status_code = 400
		frappe.throw(_("تم رفض طلب المأمورية ولا يمكن تنفيذها."), frappe.ValidationError, title="MISSION_REJECTED")


@frappe.whitelist(methods=["POST"])
def start_mission(name: str, latitude: float | None = None, longitude: float | None = None) -> dict:
	"""Start an Approved Planned mission."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_accessible_mission(name, emp["name"])
	_require_approved_for_execution(doc)
	if doc.status not in ("Planned", "In Progress"):
		frappe.local.response.http_status_code = 400
		frappe.throw(_("يمكن بدء المأموريات المخططة فقط."), frappe.ValidationError, title="INVALID_STATE")
	if doc.status == "Planned":
		doc.status = "In Progress"
		doc.started_at = now_datetime()
		doc.flags.mission_execution_update = True
		doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp["name"])}


@frappe.whitelist(methods=["POST"])
def arrive_stop(
	mission: str,
	stop_name: str,
	latitude: float | None = None,
	longitude: float | None = None,
) -> dict:
	"""Mark arrival at a mission stop."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_accessible_mission(mission, emp["name"])
	_require_approved_for_execution(doc)
	if doc.status == "Planned":
		doc.status = "In Progress"
		doc.started_at = doc.started_at or now_datetime()

	target_stop = next((s for s in (doc.stops or []) if s.name == stop_name or s.stop_title == stop_name), None)
	if not target_stop:
		frappe.local.response.http_status_code = 404
		frappe.throw(_("نقطة الزيارة غير موجودة."), frappe.DoesNotExistError, title="NOT_FOUND")

	target_stop.status = "Arrived"
	target_stop.arrived_at = now_datetime()
	if latitude is not None and longitude is not None and not target_stop.latitude:
		target_stop.latitude = flt(latitude)
		target_stop.longitude = flt(longitude)
	doc.flags.mission_execution_update = True
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp["name"])}


@frappe.whitelist(methods=["POST"])
def complete_stop(
	mission: str,
	stop_name: str,
	notes: str | None = None,
	photo_file: str | None = None,
) -> dict:
	"""Complete a mission stop, optionally saving photo and notes."""
	settings = _require_missions_enabled()
	emp = _require_employee()
	doc = _load_accessible_mission(mission, emp["name"])
	_require_approved_for_execution(doc)

	target_stop = next((s for s in (doc.stops or []) if s.name == stop_name or s.stop_title == stop_name), None)
	if not target_stop:
		frappe.local.response.http_status_code = 404
		frappe.throw(_("نقطة الزيارة غير موجودة."), frappe.DoesNotExistError, title="NOT_FOUND")

	if cint(getattr(settings, "mission_require_photo_on_stop", 0)) and not (photo_file or target_stop.photo_file):
		frappe.local.response.http_status_code = 400
		frappe.throw(_("مطلوب إرفاق صورة لإتمام هذه النقطة."), frappe.ValidationError, title="PHOTO_REQUIRED")

	target_stop.status = "Completed"
	target_stop.arrived_at = target_stop.arrived_at or now_datetime()
	target_stop.completed_at = now_datetime()
	if notes is not None:
		target_stop.notes = notes
	if photo_file:
		target_stop.photo_file = photo_file
	doc.flags.mission_execution_update = True
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp["name"])}


def _maybe_create_expense_claim(
	employee_name: str,
	mission_name: str,
	expense_type: str,
	amount: float,
	description: str | None,
) -> str | None:
	try:
		if frappe.db.exists("Expense Claim Type", expense_type):
			claim_doc = frappe.get_doc(
				{
					"doctype": "Expense Claim",
					"employee": employee_name,
					"posting_date": nowdate(),
					"expenses": [
						{
							"expense_date": nowdate(),
							"expense_type": expense_type,
							"amount": amount,
							"description": description or f"Mission {mission_name}",
						}
					],
				}
			)
			claim_doc.insert(ignore_permissions=True)
			return claim_doc.name
	except Exception:
		frappe.log_error(title="primer_mobile mission expense claim", message=frappe.get_traceback())
	return None


@frappe.whitelist(methods=["POST"])
def add_expense(
	mission: str,
	expense_type: str,
	amount: float,
	description: str | None = None,
	receipt_file: str | None = None,
) -> dict:
	"""Log a mission expense and optionally create a draft HRMS Expense Claim."""
	settings = _require_missions_enabled()
	emp = _require_employee()
	doc = _load_accessible_mission(mission, emp["name"])
	_require_approved_for_execution(doc)

	amt = flt(amount)
	if amt <= 0:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("قيمة المصروف يجب أن تكون أكبر من صفر."), frappe.ValidationError, title="INVALID_AMOUNT")

	claim_name = None
	if cint(getattr(settings, "mission_auto_create_expense_claim", 1)) and frappe.db.exists("DocType", "Expense Claim"):
		claim_name = _maybe_create_expense_claim(emp["name"], doc.name, expense_type, amt, description)

	doc.append(
		"expenses",
		{
			"expense_type": expense_type,
			"amount": amt,
			"description": description,
			"receipt_file": receipt_file,
			"expense_claim": claim_name,
		},
	)
	doc.flags.mission_execution_update = True
	doc.save(ignore_permissions=True)
	return {"ok": True, "expense_claim": claim_name, "mission": _serialize_mission(doc, emp["name"])}


@frappe.whitelist(methods=["POST"])
def complete_mission(name: str, notes: str | None = None) -> dict:
	"""Mark an approved mission as Completed."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_accessible_mission(name, emp["name"])
	_require_approved_for_execution(doc)
	doc.status = "Completed"
	doc.completed_at = now_datetime()
	if notes is not None:
		doc.notes = notes
	doc.flags.mission_execution_update = True
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc, emp["name"])}
