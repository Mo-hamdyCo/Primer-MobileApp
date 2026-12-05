"""Idempotent Phase 2 v3 simplification migration patch."""

from __future__ import annotations

import frappe
from frappe.utils import cint, get_url

FEATURE_CHECKBOX_MAP = {
	"checkin": "feat_checkin",
	"attendance": "feat_attendance",
	"leave": "feat_leave",
	"holidays": "feat_holidays",
	"payslip": "feat_payslip",
	"approvals": "feat_approvals",
	"missions": "feat_missions",
	"mission_expenses": "feat_mission_expenses",
	"mission_manage": "feat_mission_manage",
}


def execute() -> None:
	"""Backfill new tabbed Settings, Profile checkboxes, Device employee links, and Mobile Log idempotently."""
	for dt in (
		"mobile_log",
		"mobile_settings_profile_rule",
		"mobile_settings_category",
		"mobile_profile_category",
		"mobile_profile_doc_config",
		"primers_mobile_settings",
		"mobile_access_profile",
		"mobile_device",
	):
		if frappe.db.exists("DocType", dt.replace("_", " ").title()) or True:
			try:
				frappe.reload_doc("primer_mobile_app", "doctype", dt)
			except Exception:
				pass

	_migrate_settings_defaults()
	_migrate_profiles_to_checkboxes()
	_migrate_categories_into_settings()
	_migrate_devices_employee()
	_migrate_logs_to_mobile_log()
	print("v1_2_simplify_v3: completed idempotently")


def _migrate_settings_defaults() -> None:
	if not frappe.db.exists("DocType", "Primers Mobile Settings"):
		return
	print("  v1_2 step1: Primers Mobile Settings defaults & URL")
	settings = frappe.get_single("Primers Mobile Settings")
	meta = frappe.get_meta("Primers Mobile Settings")
	changed = False

	defaults = {
		"session_policy": "Until revoked" if cint(settings.get("refresh_token_ttl_days")) == 0 else "Expire after N days",
		"device_limit_policy": "Revoke oldest",
		"login_rate_limit_per_minute": 20,
		"default_lock_timeout_min": 5,
		"max_lock_timeout_min": 30,
		"default_radius_m": 500,
		"max_accuracy_m": 50,
		"block_mock_default": 1,
		"min_interval_seconds": 60,
		"max_client_skew_seconds": 600,
		"push_enabled": 1,
		"push_concurrency": 10,
		"map_tile_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
		"map_attribution": "© OpenStreetMap contributors",
		"map_min_zoom": 3,
		"map_max_zoom": 19,
		"payslip_require_submitted": 1,
		"allow_leave_cancel_default": 1,
	}
	for field, val in defaults.items():
		if meta.has_field(field) and settings.get(field) in (None, ""):
			settings.set(field, val)
			changed = True

	try:
		base = get_url().rstrip("/")
		if meta.has_field("server_url_display") and not settings.get("server_url_display"):
			settings.set("server_url_display", base)
			changed = True
		if meta.has_field("deep_link_display") and not settings.get("deep_link_display"):
			settings.set("deep_link_display", f"primersmobile://connect?server={base}")
			changed = True
	except Exception:
		pass

	if changed:
		settings.flags.ignore_validate = True
		settings.save(ignore_permissions=True)


def _migrate_profiles_to_checkboxes() -> None:
	if not frappe.db.table_exists("Mobile Access Profile"):
		return
	print("  v1_2 step2: Mobile Access Profile checkboxes")
	meta = frappe.get_meta("Mobile Access Profile")
	profiles = frappe.get_all("Mobile Access Profile", pluck="name")
	for prof_name in profiles:
		doc = frappe.get_doc("Mobile Access Profile", prof_name)
		linked = {r.feature for r in (getattr(doc, "features", None) or []) if getattr(r, "feature", None)}
		changed = False
		for fkey, cbfield in FEATURE_CHECKBOX_MAP.items():
			if meta.has_field(cbfield) and fkey in linked and not cint(doc.get(cbfield)):
				doc.set(cbfield, 1)
				changed = True
		if changed:
			doc.flags.ignore_validate = True
			doc.save(ignore_permissions=True)


def _migrate_categories_into_settings() -> None:
	if not frappe.db.table_exists("Mobile Notification Category"):
		return
	meta = frappe.get_meta("Primers Mobile Settings")
	if not meta.has_field("categories"):
		return
	print("  v1_2 step3: Notification Categories into Settings table")
	settings = frappe.get_single("Primers Mobile Settings")
	existing_keys = {r.category_key for r in (getattr(settings, "categories", None) or [])}
	cats = frappe.get_all(
		"Mobile Notification Category",
		filters={"enabled": 1},
		fields=["category_key", "label_ar", "label_en", "mandatory", "default_enabled", "user_configurable", "importance", "action_set"],
	)
	added = False
	for c in cats:
		if c.category_key and c.category_key not in existing_keys:
			settings.append(
				"categories",
				{
					"category_key": c.category_key,
					"label_ar": c.label_ar or c.category_key,
					"label_en": c.label_en or c.category_key,
					"mandatory": cint(c.mandatory),
					"default_enabled": cint(c.default_enabled),
					"user_configurable": cint(c.user_configurable),
					"importance": c.importance or "default",
					"action_set": c.action_set or "none",
				},
			)
			existing_keys.add(c.category_key)
			added = True
	if added:
		settings.flags.ignore_validate = True
		settings.save(ignore_permissions=True)


def _migrate_devices_employee() -> None:
	if not frappe.db.table_exists("Mobile Device") or not frappe.get_meta("Mobile Device").has_field("employee"):
		return
	print("  v1_2 step4: Link Employee on Mobile Device")
	devices = frappe.get_all("Mobile Device", filters={"employee": ["in", ["", None]]}, fields=["name", "user"])
	for d in devices:
		emp = frappe.db.get_value("Employee", {"user_id": d.user, "status": "Active"}, "name")
		if emp:
			frappe.db.set_value("Mobile Device", d.name, "employee", emp, update_modified=False)


def _migrate_logs_to_mobile_log() -> None:
	if not frappe.db.table_exists("Mobile Log"):
		return
	print("  v1_2 step5: Backfill legacy Checkin Attempt / Push Log into Mobile Log")
	if frappe.db.table_exists("Mobile Checkin Attempt"):
		rows = frappe.get_all(
			"Mobile Checkin Attempt",
			fields=["user", "employee", "device", "result", "reason_code", "latitude", "longitude", "accuracy_meters", "matched_location", "distance_meters", "request_id", "idempotency_key"],
			limit_page_length=1000,
			order_by="creation desc",
		)
		for r in rows:
			req_id = r.request_id or f"chk:{r.user}:{r.latitude}:{r.longitude}"
			if frappe.db.exists("Mobile Log", {"log_type": "Check-in", "request_id": req_id}):
				continue
			frappe.get_doc(
				{
					"doctype": "Mobile Log",
					"log_type": "Check-in",
					"status": r.result or "ACCEPTED",
					"code": r.reason_code or r.result or "ACCEPTED",
					"user": r.user,
					"employee": r.employee,
					"device": r.device,
					"latitude": r.latitude,
					"longitude": r.longitude,
					"accuracy_meters": r.accuracy_meters,
					"matched_location": r.matched_location,
					"distance_meters": r.distance_meters,
					"request_id": req_id,
					"idempotency_key": r.idempotency_key,
				}
			).insert(ignore_permissions=True)

	if frappe.db.table_exists("Mobile Push Log"):
		prows = frappe.get_all(
			"Mobile Push Log",
			fields=["name", "user", "device", "category", "status", "error_code"],
			limit_page_length=1000,
			order_by="creation desc",
		)
		for p in prows:
			if frappe.db.exists("Mobile Log", {"log_type": "Push", "request_id": p.name}):
				continue
			mapped_status = "SUCCESS" if p.status == "SENT" else ("SKIPPED" if p.status == "SKIPPED" else "FAILED")
			frappe.get_doc(
				{
					"doctype": "Mobile Log",
					"log_type": "Push",
					"status": mapped_status,
					"code": p.error_code or mapped_status,
					"user": p.user,
					"device": p.device,
					"message": f"Push {p.category or ''}: {p.error_code or mapped_status}",
					"request_id": p.name,
				}
			).insert(ignore_permissions=True)
