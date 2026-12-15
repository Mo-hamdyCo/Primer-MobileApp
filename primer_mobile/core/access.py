"""Server-side entitlement, profile resolution, and full bootstrap builder.

Enforces:
- Least privilege access
- Deterministic profile assignment resolution from child table `assignments`
- Separation of feature availability from profile entitlement
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, get_system_timezone


MATCH_WEIGHT = {
	"Employee": 60,
	"User": 50,
	"Branch": 40,
	"Department": 30,
	"Company": 20,
	"Designation": 10,
	"Everyone": 0,
}


def get_employee(user: str) -> dict | None:
	"""Fetch the active Employee linked to this user, if any."""
	rows = frappe.get_all(
		"Employee",
		filters={"user_id": user, "status": "Active"},
		fields=[
			"name",
			"employee_name",
			"company",
			"branch",
			"department",
			"designation",
			"status",
			"image",
		],
		limit_page_length=1,
	)
	return rows[0] if rows else None


def resolve_profile(user: str) -> dict | None:
	"""Resolve the highest-priority matching Mobile Access Profile for this user."""
	if not frappe.db.get_value("User", user, "enabled"):
		return None

	employee = get_employee(user)
	profiles = frappe.get_all(
		"Mobile Access Profile",
		filters={"enabled": 1},
		fields=["name", "priority"],
		order_by="priority asc, name asc",
	)
	if not profiles:
		return None

	profile_priority = {p.name: cint(p.priority) for p in profiles}
	assignments = frappe.get_all(
		"Mobile Profile Assignment",
		filters={"parent": ["in", list(profile_priority.keys())], "parenttype": "Mobile Access Profile"},
		fields=["parent", "applies_to", "target", "idx"],
		order_by="idx asc",
	)

	candidates = []
	for row in assignments:
		if _matches_assignment(row, user, employee):
			weight = MATCH_WEIGHT.get(row.applies_to, -1)
			candidates.append((-weight, profile_priority.get(row.parent, 10), row.parent))

	# Also evaluate Settings Access Rules tab if no profile assignment matched (or with higher specificity)
	try:
		settings = frappe.get_cached_doc("Primers Mobile Settings")
		for rule in getattr(settings, "profile_rules", None) or []:
			if not cint(rule.get("enabled", 1)) or not rule.get("profile"):
				continue
			if rule.get("profile") not in profile_priority:
				continue
			pseudo_row = {"applies_to": rule.get("match_type"), "target": rule.get("match_value")}
			if _matches_assignment(pseudo_row, user, employee):
				weight = MATCH_WEIGHT.get(rule.get("match_type"), -1)
				candidates.append((-weight, cint(rule.get("priority", 10)), rule.get("profile")))
		if not candidates and getattr(settings, "default_profile", None):
			if settings.default_profile in profile_priority:
				candidates.append((0, 9999, settings.default_profile))
	except Exception:
		pass

	if not candidates:
		return None

	best_profile_name = sorted(candidates)[0][2]
	doc = frappe.get_cached_doc("Mobile Access Profile", best_profile_name)
	return doc.as_dict() if cint(doc.enabled) else None


def _matches_assignment(row: dict, user: str, employee: dict | None) -> bool:
	applies_to = row.get("applies_to")
	target = row.get("target")
	match applies_to:
		case "Everyone":
			return True
		case "User":
			return target == user
		case "Employee":
			return bool(employee and target == employee.get("name"))
		case "Company":
			return bool(employee and target == employee.get("company"))
		case "Branch":
			return bool(employee and target == employee.get("branch"))
		case "Department":
			return bool(employee and target == employee.get("department"))
		case "Designation":
			return bool(employee and target == employee.get("designation"))
	return False


_CHECKBOX_FEATURE_MAP = {
	"feat_checkin": "checkin",
	"feat_attendance": "attendance",
	"feat_leave": "leave",
	"feat_holidays": "holidays",
	"feat_payslip": "payslip",
	"feat_approvals": "approvals",
	"feat_missions": "missions",
	"feat_mission_expenses": "mission_expenses",
	"feat_mission_manage": "mission_manage",
}


def profile_features(profile: dict) -> list[dict]:
	"""Return the list of features enabled for this profile (including always_allowed core features)."""
	prof_name = profile.get("name")
	allowed_rows = profile.get("features")
	if allowed_rows is None and prof_name:
		allowed_keys = set(
			frappe.get_all(
				"Mobile Profile Feature",
				filters={"parent": prof_name, "parenttype": "Mobile Access Profile"},
				pluck="feature",
			)
		)
	else:
		allowed_keys = {
			row.get("feature") if isinstance(row, dict) else getattr(row, "feature", None)
			for row in (allowed_rows or [])
		}
		allowed_keys.discard(None)

	for cb_field, f_key in _CHECKBOX_FEATURE_MAP.items():
		if cint(profile.get(cb_field)):
			allowed_keys.add(f_key)

	features = frappe.get_all(
		"Mobile Feature",
		filters={"enabled": 1},
		fields=[
			"feature_key",
			"feature_name",
			"label_en",
			"label_ar",
			"module_key",
			"parent_feature",
			"sort_order",
			"icon",
			"route_key",
			"release_state",
			"always_allowed",
			"badge_source",
		],
		order_by="sort_order asc, feature_key asc",
	)
	return [
		f
		for f in features
		if cint(f.get("always_allowed")) or f.get("feature_key") in allowed_keys
	]


def normalize_checkin_mode(mode: str | None) -> str:
	"""Map legacy & Phase 2/5 mode names consistently while keeping canonical names."""
	raw = (mode or "GEOFENCE_STRICT").strip().upper()
	if raw in ("GEOFENCE", "GEOFENCE_STRICT"):
		return "GEOFENCE"
	if raw in ("FIELD", "ANYWHERE_WITH_GPS", "ANY_WITH_LOCATION"):
		return "ANYWHERE_WITH_GPS"
	if raw in ("ANYWHERE_WITH_REASON", "ANY_WITH_REASON"):
		return "ANYWHERE_WITH_REASON"
	return "GEOFENCE"


def get_checkin_policy(profile: dict | None) -> dict | None:
	"""Build the check-in policy dictionary from Mobile Access Profile's Attendance section."""
	if not profile:
		return None

	raw_mode = profile.get("checkin_mode") or "GEOFENCE_STRICT"
	mode = normalize_checkin_mode(raw_mode)
	req_reason = bool(cint(profile.get("require_reason")) or mode == "ANYWHERE_WITH_REASON")
	req_selfie = bool(cint(profile.get("require_selfie")))
	max_acc = cint(profile.get("max_gps_accuracy_meters") or 50)
	min_int = cint(profile.get("minimum_interval_minutes") or 1)

	prof_name = profile.get("name")
	loc_rows = profile.get("locations")
	if loc_rows is None and prof_name:
		locations = frappe.get_all(
			"Mobile Profile Location",
			filters={"parent": prof_name, "parenttype": "Mobile Access Profile"},
			pluck="location",
		)
	else:
		locations = [
			row.get("location") if isinstance(row, dict) else getattr(row, "location", None)
			for row in (loc_rows or [])
		]
		locations = [l for l in locations if l]

	return {
		"checkin_mode": mode,
		"locations": locations,
		"require_selfie": 1 if req_selfie else 0,
		"requires_selfie": req_selfie,
		"require_reason": 1 if req_reason else 0,
		"requires_reason": req_reason,
		"enforce_geofence": mode == "GEOFENCE",
		"block_mock_location": cint(profile.get("block_mock_location", 1)),
		"max_gps_accuracy_meters": max_acc,
		"min_gps_accuracy_meters": max_acc,
		"minimum_interval_minutes": min_int,
		"cooldown_minutes": min_int,
		"allow_manual_log_type": cint(profile.get("allow_manual_log_type", 0)),
	}


def resolve_checkin_policy(employee: dict | None, profile: dict | None) -> dict | None:
	"""Public wrapper kept for backwards compatibility; returns profile's Attendance policy."""
	return get_checkin_policy(profile)


def _check_hrms_checkin_controller() -> tuple[bool, str | None]:
	"""L6: check Employee Checkin controller safely so HRMS ImportError degrades gracefully."""
	cache_key = "pm:hrms_checkin_controller_ok"
	try:
		cached = frappe.cache.get_value(cache_key)
		if isinstance(cached, dict) and "ok" in cached:
			return bool(cached["ok"]), cached.get("error")
	except Exception:
		pass

	if "hrms" not in frappe.get_installed_apps() or not frappe.db.exists("DocType", "Employee Checkin"):
		return False, "HRMS / Employee Checkin not installed"

	ok = True
	err = None
	try:
		from frappe.model.document import get_controller

		get_controller("Employee Checkin")
	except ImportError as exc:
		ok = False
		err = str(exc)
	except Exception:
		# Other metadata lookups may fail outside site context; do not falsely disable check-in
		ok = True

	try:
		frappe.cache.set_value(cache_key, {"ok": ok, "error": err}, expires_in_sec=60)
	except Exception:
		pass
	return ok, err


def _user_can_access_view(cfg: dict, user: str, entitled_keys: set[str]) -> bool:
	"""Check whether user has permission to view a configured DocType or Report."""
	try:
		if cfg.get("required_feature") and cfg["required_feature"] not in entitled_keys:
			return False

		view_type = cfg.get("view_type") or "DocType"
		if view_type == "DocType":
			target_dt = cfg.get("target_doctype")
			return bool(target_dt and frappe.has_permission(target_dt, "read", user=user))

		if view_type == "Report":
			target_rep = cfg.get("target_report")
			if not target_rep or not frappe.db.exists("Report", target_rep):
				return False
			rep = frappe.get_doc("Report", target_rep)
			if cint(rep.disabled):
				return False
			if rep.ref_doctype and not frappe.has_permission(rep.ref_doctype, "read", user=user):
				return False
			rep_roles = {r.role for r in (rep.get("roles") or []) if r.role}
			if rep_roles:
				user_roles = set(frappe.get_roles(user))
				if "System Manager" not in user_roles and not (user_roles & rep_roles):
					return False
			return True
	except Exception:
		return False
	return False


def get_user_roles_flags(user: str) -> dict[str, bool]:
	"""Derive boolean role flags for the user."""
	roles = set(frappe.get_roles(user))
	return {
		"is_manager": bool({"Projects Manager", "Leave Approver", "Expense Approver"} & roles),
		"is_hr": bool({"HR Manager", "HR User"} & roles),
		"is_accounts": bool({"Accounts Manager", "Accounts User"} & roles),
		"is_sales": bool({"Sales Manager", "Sales User"} & roles),
		"is_purchase": bool({"Purchase Manager", "Purchase User"} & roles),
		"is_stock": bool({"Stock Manager", "Stock User"} & roles),
	}


def _with_fresh_badges(user: str, payload: dict) -> dict:
	"""Attach live unread count, device FCM status, and HRMS check-in health without altering cache."""
	unreads = 0
	try:
		from primer_mobile.notifications.service import unread_count

		unreads = cint(unread_count(user).get("count", 0))
	except Exception:
		unreads = 0

	out = dict(payload)
	out["unread_notifications"] = unreads
	out["badges"] = {"unread_count": unreads}

	# S2: let the phone know whether this Mobile Device has an active registered FCM token on server
	device_info = {"device_id": None, "has_fcm_token": False}
	try:
		session_meta = getattr(frappe.local, "mobile_session", None)
		dev_id = (session_meta.get("device_id") if isinstance(session_meta, dict) else None) or (
			frappe.get_request_header("X-Device-Id") if getattr(frappe, "request", None) else None
		)
		if dev_id and frappe.db.table_exists("Mobile Device"):
			row = frappe.db.get_value(
				"Mobile Device",
				{"user": user, "device_id": dev_id, "enabled": 1},
				["name", "fcm_token_hash"],
				as_dict=True,
			)
			device_info = {
				"device_id": dev_id,
				"has_fcm_token": bool(row and row.get("fcm_token_hash")),
			}
	except Exception:
		pass
	out["device"] = device_info

	# L6: degrade check-in feature cleanly if HRMS Employee Checkin controller raises ImportError
	if isinstance(out.get("feature_availability"), dict) and "checkin" in out["feature_availability"]:
		checkin_ok, checkin_err = _check_hrms_checkin_controller()
		if not checkin_ok:
			fa = dict(out["feature_availability"])
			fa["checkin"] = "UNAVAILABLE"
			out["feature_availability"] = fa
			out["checkin_unavailable_code"] = "HRMS_CHECKIN_IMPORT_ERROR"
			out["checkin_unavailable_reason"] = checkin_err or "Employee Checkin controller import failed"

	return out


def bootstrap(user: str) -> dict:
	"""Construct the complete, authoritative Bootstrap payload for the client."""
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	cfg_ver = cint(getattr(settings, "config_version", 0) or 0)
	cache_key = f"pm:bootstrap:{user}:v{cfg_ver}"
	try:
		cached = frappe.cache.get_value(cache_key)
		if isinstance(cached, dict) and "access_granted" in cached:
			return _with_fresh_badges(user, cached)
	except Exception:
		pass

	profile = resolve_profile(user)
	if not profile:
		return {"access_granted": False, "reason": "NO_PROFILE"}

	employee = get_employee(user)
	entitled_features = profile_features(profile)
	entitled_keys = {f.feature_key for f in entitled_features}

	all_features = frappe.get_all(
		"Mobile Feature",
		filters={"enabled": 1},
		fields=[
			"feature_key",
			"feature_name",
			"label_en",
			"label_ar",
			"module_key",
			"parent_feature",
			"sort_order",
			"icon",
			"route_key",
			"release_state",
			"always_allowed",
			"badge_source",
		],
		order_by="sort_order asc, feature_key asc",
	)

	feature_availability = {
		f.feature_key: f.release_state
		for f in all_features
		if f.feature_key in entitled_keys
	}

	menu = []
	for item in all_features:
		if item.release_state == "HIDDEN":
			continue
		is_visible = (
			cint(item.always_allowed)
			or item.release_state == "COMING_SOON"
			or item.feature_key in entitled_keys
		)
		if not is_visible:
			continue
		badge = item.badge_source if item.badge_source not in (None, "", "none") else None
		menu.append(
			{
				"key": item.feature_key,
				"parent_key": item.parent_feature,
				"module": item.module_key or "hr",
				"label_ar": item.label_ar or item.label_en or item.feature_name or item.feature_key,
				"label_en": item.label_en or item.feature_name or item.feature_key,
				"icon": item.icon or "circle",
				"route_key": item.route_key or item.feature_key,
				"availability": item.release_state,
				"sort_order": cint(item.sort_order),
				"badge_source": badge,
			}
		)

	modules = sorted(list({item["module"] for item in menu if item["module"] != "common"}))
	checkin_policy = get_checkin_policy(profile)

	from primer_mobile.notifications.service import get_notification_prefs

	prefs = get_notification_prefs(user)

	# Dynamic read-only DocType & Report views permitted for this user
	doc_configs = []
	try:
		if frappe.db.table_exists("Mobile Doc Config"):
			raw_doc_configs = frappe.get_all(
				"Mobile Doc Config",
				filters={"enabled": 1, "release_state": "AVAILABLE"},
				fields=[
					"config_key",
					"view_type",
					"module_key",
					"label_ar",
					"label_en",
					"icon",
					"target_doctype",
					"target_report",
					"required_feature",
					"sort_order",
					"title_field",
					"subtitle_field",
					"status_field",
					"amount_field",
				],
				order_by="sort_order asc, creation asc",
			)
			doc_configs = [
				{
					"config_key": cfg.config_key,
					"view_type": cfg.view_type or "DocType",
					"module_key": cfg.module_key or "other",
					"label_ar": cfg.label_ar or cfg.label_en or cfg.config_key,
					"label_en": cfg.label_en or cfg.config_key,
					"icon": cfg.icon or ("bar_chart" if cfg.view_type == "Report" else "description"),
					"target_doctype": cfg.target_doctype,
					"target_report": cfg.target_report,
					"sort_order": cint(cfg.sort_order or 10),
					"title_field": cfg.title_field or "name",
					"subtitle_field": cfg.subtitle_field,
					"status_field": cfg.status_field,
					"amount_field": cfg.amount_field,
				}
				for cfg in raw_doc_configs
				if _user_can_access_view(cfg, user, entitled_keys)
			]
	except Exception:
		frappe.log_error(title="primer_mobile bootstrap doc_configs", message=frappe.get_traceback())
		doc_configs = []

	kpis = frappe.get_all(
		"Mobile KPI",
		filters={"enabled": 1, "release_state": ["!=", "HIDDEN"]},
		fields=["kpi_key", "module_key", "label_ar", "label_en"],
	)

	approval_sources = frappe.get_all(
		"Mobile Approval Source",
		filters={"enabled": 1, "release_state": "AVAILABLE"},
		fields=["doctype_target", "label_ar", "label_en", "mode"],
	)
	formatted_approval_sources = [
		{
			"doctype": src.doctype_target,
			"label_ar": src.label_ar,
			"label_en": src.label_en,
			"mode": (src.mode or "auto").lower(),
		}
		for src in approval_sources
	]

	user_doc = frappe.get_doc("User", user)
	roles_flags = get_user_roles_flags(user)

	result = {
		"access_granted": True,
		"config_version": cfg_ver,
		"server_timezone": get_system_timezone(),
		"currency": frappe.db.get_default("currency") or "EGP",
		"week_start": cint(frappe.db.get_single_value("System Settings", "first_day_of_the_week") or 0),
		"user": {
			"id": user,
			"full_name": user_doc.full_name or user,
			"image": user_doc.user_image,
			"roles_flags": roles_flags,
		},
		"employee": (
			{
				"id": employee["name"],
				"name": employee.get("employee_name") or employee["name"],
				"department": employee.get("department"),
				"designation": employee.get("designation"),
				"branch": employee.get("branch"),
				"company": employee.get("company"),
				"status": employee.get("status"),
				"image": employee.get("image"),
			}
			if employee
			else None
		),
		"profile": profile.get("name"),
		"features": list(entitled_keys),
		"feature_availability": feature_availability,
		"modules": modules,
		"menu": menu,
		"checkin_policy": checkin_policy,
		"lock": {
			"required": cint(profile.get("app_lock_timeout_minutes") or 0) > 0,
			"timeout_min": cint(profile.get("app_lock_timeout_minutes") or 0),
			"max_timeout_min": 30,
		},
		"ui": {
			"show_salary_amounts": bool(cint(profile.get("show_salary_amounts", 0))),
			"allow_payslip_pdf": bool(cint(profile.get("allow_payslip_pdf", 0))),
			"allow_leave_cancel": bool(cint(profile.get("allow_leave_cancellation", 0))),
			"allow_quiet_hours": bool(cint(profile.get("allow_quiet_hours", 1))),
		},
		"maps": {
			"tile_url_template": getattr(settings, "map_tile_url", None) or "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
			"attribution": getattr(settings, "map_attribution", None) or "© OpenStreetMap contributors",
			"min_zoom": cint(getattr(settings, "map_min_zoom", 3) or 3),
			"max_zoom": cint(getattr(settings, "map_max_zoom", 19) or 19),
		},
		"branding": {
			"name": settings.app_display_name or "Primers Mobile",
			"logo_url": getattr(settings, "brand_logo", None) or getattr(settings, "company_logo", None) or None,
			"accent_color": settings.accent_color or "#00BFFF",
		},
		"firebase": {
			"project_id": getattr(settings, "firebase_project_id", None),
			"app_id": getattr(settings, "firebase_app_id", None),
			"api_key": getattr(settings, "firebase_api_key", None),
			"sender_id": getattr(settings, "firebase_sender_id", None),
		},
		"support": {
			"email": settings.support_email,
			"phone": settings.support_phone,
		},
		"notification_categories": prefs["categories_detail"],
		"notification_prefs": prefs,
		"doc_configs": doc_configs,
		"kpis": kpis,
		"approval_sources": formatted_approval_sources,
	}
	try:
		frappe.cache.set_value(cache_key, result, expires_in_sec=300)
	except Exception:
		pass
	return _with_fresh_badges(user, result)
