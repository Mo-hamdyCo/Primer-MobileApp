"""Mobile Field Missions API endpoints."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, nowdate

from primer_mobile.core.access import get_employee
from primer_mobile.core.mobile_api import require_mobile_session


def _require_missions_enabled() -> object:
	require_mobile_session()
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	if not cint(getattr(settings, "missions_enabled", 1)):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("Missions feature is disabled."), frappe.PermissionError, title="FEATURE_DISABLED")
	return settings


def _require_employee() -> dict:
	emp = get_employee(frappe.session.user)
	if not emp:
		frappe.local.response.http_status_code = 403
		frappe.throw(_("No active Employee linked to your account."), frappe.PermissionError, title="NO_ACTIVE_EMPLOYEE")
	return emp


def _load_owned_mission(name: str, employee_name: str):
	if not name or not frappe.db.exists("Mobile Mission", name):
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Mission not found."), frappe.DoesNotExistError, title="NOT_FOUND")
	doc = frappe.get_doc("Mobile Mission", name)
	roles = set(frappe.get_roles())
	if doc.employee != employee_name and not (roles & {"Administrator", "System Manager", "HR Manager", "Mobile Admin"}):
		frappe.local.response.http_status_code = 403
		frappe.throw(_("You do not have access to this mission."), frappe.PermissionError, title="PERMISSION_DENIED")
	return doc


def _serialize_mission(doc) -> dict:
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
		"employee": doc.employee,
		"employee_name": getattr(doc, "employee_name", None),
		"mission_date": str(doc.mission_date),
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
def list_missions(status: str | None = None, page: int = 1, page_size: int = 20) -> dict:
	"""List missions assigned to the authenticated employee."""
	_require_missions_enabled()
	emp = _require_employee()

	page = max(cint(page), 1)
	page_size = min(max(cint(page_size or 20), 1), 50)
	filters: dict = {"employee": emp["name"]}
	if status:
		filters["status"] = status

	rows = frappe.get_list(
		"Mobile Mission",
		filters=filters,
		fields=[
			"name",
			"title",
			"mission_type",
			"mission_date",
			"status",
			"allow_outdoor_checkin",
			"total_expenses",
		],
		order_by="mission_date desc, modified desc",
		start=(page - 1) * page_size,
		page_length=page_size + 1,
	)
	return {
		"missions": [
			{
				"name": r.name,
				"title": r.title,
				"mission_type": r.mission_type,
				"mission_date": str(r.mission_date),
				"status": r.status,
				"allow_outdoor_checkin": bool(cint(r.get("allow_outdoor_checkin", 1))),
				"total_expenses": flt(r.get("total_expenses", 0)),
			}
			for r in rows[:page_size]
		],
		"page": page,
		"page_size": page_size,
		"has_more": len(rows) > page_size,
	}


@frappe.whitelist(methods=["GET", "POST"])
def get_mission(name: str) -> dict:
	"""Fetch full Mobile Mission details including stops and expenses."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_owned_mission(name, emp["name"])
	return {"mission": _serialize_mission(doc)}


@frappe.whitelist(methods=["POST"])
def start_mission(name: str, latitude: float | None = None, longitude: float | None = None) -> dict:
	"""Start a Planned mission."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_owned_mission(name, emp["name"])
	if doc.status not in ("Planned", "In Progress"):
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Only Planned missions can be started."), frappe.ValidationError, title="INVALID_STATE")
	if doc.status == "Planned":
		doc.status = "In Progress"
		doc.started_at = now_datetime()
		doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc)}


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
	doc = _load_owned_mission(mission, emp["name"])
	if doc.status == "Planned":
		doc.status = "In Progress"
		doc.started_at = doc.started_at or now_datetime()

	target_stop = next((s for s in (doc.stops or []) if s.name == stop_name or s.stop_title == stop_name), None)
	if not target_stop:
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Stop not found."), frappe.DoesNotExistError, title="NOT_FOUND")

	target_stop.status = "Arrived"
	target_stop.arrived_at = now_datetime()
	if latitude is not None and longitude is not None and not target_stop.latitude:
		target_stop.latitude = flt(latitude)
		target_stop.longitude = flt(longitude)
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc)}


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
	doc = _load_owned_mission(mission, emp["name"])

	target_stop = next((s for s in (doc.stops or []) if s.name == stop_name or s.stop_title == stop_name), None)
	if not target_stop:
		frappe.local.response.http_status_code = 404
		frappe.throw(_("Stop not found."), frappe.DoesNotExistError, title="NOT_FOUND")

	if cint(getattr(settings, "mission_require_photo_on_stop", 0)) and not (photo_file or target_stop.photo_file):
		frappe.local.response.http_status_code = 400
		frappe.throw(_("A photo is required to complete this stop."), frappe.ValidationError, title="PHOTO_REQUIRED")

	target_stop.status = "Completed"
	target_stop.arrived_at = target_stop.arrived_at or now_datetime()
	target_stop.completed_at = now_datetime()
	if notes is not None:
		target_stop.notes = notes
	if photo_file:
		target_stop.photo_file = photo_file
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc)}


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
	doc = _load_owned_mission(mission, emp["name"])

	amt = flt(amount)
	if amt <= 0:
		frappe.local.response.http_status_code = 400
		frappe.throw(_("Expense amount must be greater than zero."), frappe.ValidationError, title="INVALID_AMOUNT")

	claim_name = None
	if cint(getattr(settings, "mission_auto_create_expense_claim", 1)) and frappe.db.exists("DocType", "Expense Claim"):
		try:
			if frappe.db.exists("Expense Claim Type", expense_type):
				claim_doc = frappe.get_doc(
					{
						"doctype": "Expense Claim",
						"employee": emp["name"],
						"posting_date": nowdate(),
						"expenses": [
							{
								"expense_date": nowdate(),
								"expense_type": expense_type,
								"amount": amt,
								"description": description or f"Mission {doc.name}",
							}
						],
					}
				)
				claim_doc.insert(ignore_permissions=True)
				claim_name = claim_doc.name
		except Exception:
			frappe.log_error(title="primer_mobile mission expense claim", message=frappe.get_traceback())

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
	doc.save(ignore_permissions=True)
	return {"ok": True, "expense_claim": claim_name, "mission": _serialize_mission(doc)}


@frappe.whitelist(methods=["POST"])
def complete_mission(name: str, notes: str | None = None) -> dict:
	"""Mark a mission as Completed."""
	_require_missions_enabled()
	emp = _require_employee()
	doc = _load_owned_mission(name, emp["name"])
	doc.status = "Completed"
	doc.completed_at = now_datetime()
	if notes is not None:
		doc.notes = notes
	doc.save(ignore_permissions=True)
	return {"ok": True, "mission": _serialize_mission(doc)}
