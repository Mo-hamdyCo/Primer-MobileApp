"""Idempotent Phase 4 migration patch: consolidate 19 -> 13 DocTypes + 4 child tables."""

from __future__ import annotations

import json
import frappe
from frappe.utils import cint, now_datetime


OBSOLETE_DOCTYPES = [
	"Mobile Profile Rule",
	"Mobile Checkin Policy",
	"Mobile App Menu Item",
	"Mobile Session",
	"Mobile Notification Preference",
]


def _safe_sql(query: str, values: tuple | dict | None = None) -> list[dict]:
	return frappe.db.sql(query, values or (), as_dict=True)


def _legacy_single_value(doctype: str, field: str) -> str | None:
	"""Read a Single-DocType field directly from tabSingles (bypasses ORM meta check)."""
	rows = _safe_sql(
		"SELECT `value` FROM `tabSingles` WHERE `doctype`=%s AND `field`=%s",
		(doctype, field),
	)
	return rows[0]["value"] if rows else None


def _safe_set_single(doctype: str, field: str, value) -> None:
	"""set_single_value only when the field exists in current DocType meta."""
	if frappe.get_meta(doctype).has_field(field):
		frappe.db.set_single_value(doctype, field, value)


def execute() -> None:
	"""Migrate legacy DocTypes cleanly into consolidated Phase 4 schema."""
	# Ensure new DocTypes are synced in DB
	for dt in (
		"mobile_profile_assignment",
		"mobile_profile_feature",
		"mobile_profile_location",
		"mobile_user_category_pref",
		"mobile_user_settings",
		"primers_mobile_settings",
		"mobile_access_profile",
		"mobile_feature",
		"mobile_device",
		"mobile_location",
	):
		frappe.reload_doc("primer_mobile_app", "doctype", dt)

	_step1_settings()
	counts_ok = True
	counts_ok &= _step2_features_from_menu()
	counts_ok &= _step3_profiles_and_policies()
	counts_ok &= _step4_user_settings()
	counts_ok &= _step5_sessions_into_devices()

	# Seed defaults if no profile exists after migration
	if not frappe.db.count("Mobile Access Profile"):
		from primer_mobile.install import create_default_configuration

		create_default_configuration()

	# Log obsolete DocTypes that can be manually cleaned up — do NOT DROP tables
	if counts_ok:
		remaining = [dt for dt in OBSOLETE_DOCTYPES if frappe.db.exists("DocType", dt)]
		if remaining:
			frappe.logger("primer_mobile").info(
				"v1_1 migration: obsolete DocTypes still present (safe to remove manually): %s",
				remaining,
			)
	else:
		frappe.log_error(
			title="primer_mobile v1_1 migration warning",
			message="Count verification mismatch; obsolete DocTypes were retained.",
		)

	frappe.db.commit()


def _step1_settings() -> None:
	print("  v1_1 step1: migrate Primers Mobile Settings")
	# Read REMOVED legacy fields from tabSingles directly (not via ORM meta)
	ret_sessions = _legacy_single_value("Primers Mobile Settings", "retention_days_sessions")
	ret_attempts = _legacy_single_value("Primers Mobile Settings", "retention_days_checkin_attempts")
	# Read current fields normally via ORM (they still exist in schema)
	current_ret = frappe.db.get_single_value("Primers Mobile Settings", "log_retention_days")

	if not cint(current_ret):
		val = cint(ret_sessions) or cint(ret_attempts) or 90
		_safe_set_single("Primers Mobile Settings", "log_retention_days", val)

	_safe_set_single("Primers Mobile Settings", "refresh_token_ttl_days", 0)
	if not cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch")):
		_safe_set_single("Primers Mobile Settings", "session_epoch", 1)


def _step2_features_from_menu() -> bool:
	print("  v1_1 step2: migrate Mobile App Menu Item → Mobile Feature")
	if not frappe.db.table_exists("Mobile App Menu Item"):
		return True

	items = _safe_sql("SELECT * FROM `tabMobile App Menu Item`")
	if not items:
		return True

	for item in items:
		target_key = item.get("required_feature") or item.get("menu_key")
		if not target_key:
			continue

		if frappe.db.exists("Mobile Feature", target_key):
			updates = {}
			for src_col, dst_col in (
				("label_en", "label_en"),
				("label_ar", "label_ar"),
				("module_key", "module_key"),
				("parent_menu_item", "parent_feature"),
				("sort_order", "sort_order"),
				("icon", "icon"),
				("route_key", "route_key"),
				("badge_source", "badge_source"),
			):
				if item.get(src_col) not in (None, ""):
					updates[dst_col] = item[src_col]
			if not item.get("required_feature"):
				updates["always_allowed"] = 1
			if updates:
				frappe.db.set_value("Mobile Feature", target_key, updates, update_modified=False)
		else:
			frappe.get_doc(
				{
					"doctype": "Mobile Feature",
					"feature_key": target_key,
					"feature_name": item.get("label_en") or target_key,
					"label_en": item.get("label_en") or target_key,
					"label_ar": item.get("label_ar") or item.get("label_en") or target_key,
					"module_key": item.get("module_key") or "common",
					"parent_feature": item.get("parent_menu_item"),
					"sort_order": cint(item.get("sort_order") or 50),
					"icon": item.get("icon") or "circle",
					"route_key": item.get("route_key") or target_key,
					"release_state": item.get("release_state") or "AVAILABLE",
					"always_allowed": 0 if item.get("required_feature") else 1,
					"badge_source": item.get("badge_source") or "none",
					"enabled": cint(item.get("enabled", 1)),
				}
			).insert(ignore_permissions=True)

	# Verify all non-hidden menu items map to a Mobile Feature
	for item in items:
		key = item.get("required_feature") or item.get("menu_key")
		if key and not frappe.db.exists("Mobile Feature", key):
			return False
	return True


def _map_checkin_mode(validation_mode: str | None, checkin_scope: str | None) -> str:
	if validation_mode == "ANY_WITH_REASON":
		return "ANYWHERE_WITH_REASON"
	if validation_mode in ("ANY_WITH_LOCATION", "FIELD") or checkin_scope == "ANYWHERE":
		return "ANYWHERE_WITH_GPS"
	return "GEOFENCE"


def _step3_profiles_and_policies() -> bool:
	print("  v1_1 step3: migrate Mobile Access Profile / Policy")
	has_allowed_text = frappe.db.has_column("Mobile Access Profile", "allowed_features")
	has_is_default = frappe.db.has_column("Mobile Access Profile", "is_default")
	has_default_pol = frappe.db.has_column("Mobile Access Profile", "default_checkin_policy")

	extra_cols = ["name"]
	if has_allowed_text:
		extra_cols.append("allowed_features")
	if has_is_default:
		extra_cols.append("is_default")
	if has_default_pol:
		extra_cols.append("default_checkin_policy")

	profiles = _safe_sql(f"SELECT {', '.join(extra_cols)} FROM `tabMobile Access Profile`")

	rules_by_profile: dict[str, list[dict]] = {}
	if frappe.db.table_exists("Mobile Profile Rule"):
		for rule in _safe_sql("SELECT * FROM `tabMobile Profile Rule` ORDER BY priority ASC, creation ASC"):
			if rule.get("profile"):
				rules_by_profile.setdefault(rule["profile"], []).append(rule)

	policies_by_name: dict[str, dict] = {}
	policies_by_profile: dict[str, dict] = {}
	if frappe.db.table_exists("Mobile Checkin Policy"):
		for pol in _safe_sql("SELECT * FROM `tabMobile Checkin Policy` ORDER BY priority ASC, creation ASC"):
			policies_by_name[pol["name"]] = pol
			if pol.get("profile") and pol["profile"] not in policies_by_profile:
				policies_by_profile[pol["profile"]] = pol

	for p in profiles:
		doc = frappe.get_doc("Mobile Access Profile", p["name"])

		# Migrate allowed_features text -> features child table
		if has_allowed_text and not doc.get("features") and p.get("allowed_features"):
			for line in str(p["allowed_features"]).splitlines():
				key = line.strip()
				if key and frappe.db.exists("Mobile Feature", key):
					doc.append("features", {"feature": key})

		# Migrate Profile Rules & is_default -> assignments child table
		if not doc.get("assignments"):
			for rule in rules_by_profile.get(p["name"], []):
				mt = rule.get("match_type") or "Everyone"
				if mt.upper() == "EVERYONE":
					mt = "Everyone"
				target = None
				if mt != "Everyone":
					target = rule.get(mt.lower())
				if mt == "Everyone" or target:
					doc.append("assignments", {"applies_to": mt, "target": target})
			if has_is_default and cint(p.get("is_default")) and not doc.get("assignments"):
				doc.append("assignments", {"applies_to": "Everyone"})

		# Migrate linked Checkin Policy -> Attendance section
		pol = None
		if has_default_pol and p.get("default_checkin_policy"):
			pol = policies_by_name.get(p["default_checkin_policy"])
		if not pol:
			pol = policies_by_profile.get(p["name"])
		if pol:
			doc.checkin_mode = _map_checkin_mode(pol.get("validation_mode"), pol.get("checkin_scope"))
			doc.require_selfie = cint(pol.get("require_selfie"))
			doc.require_reason = cint(pol.get("require_reason"))
			doc.block_mock_location = cint(pol.get("block_mock_location", 1))
			doc.max_gps_accuracy_meters = cint(pol.get("max_gps_accuracy_meters") or 50)
			doc.minimum_interval_minutes = cint(pol.get("minimum_interval_minutes") or 1)
			doc.allow_manual_log_type = cint(pol.get("allow_manual_log_type", 0))

		doc.save(ignore_permissions=True)

	return True


def _step4_user_settings() -> bool:
	print("  v1_1 step4: migrate Mobile Notification Preference → Mobile User Settings")
	if not frappe.db.table_exists("Mobile Notification Preference"):
		return True

	rows = _safe_sql("SELECT * FROM `tabMobile Notification Preference`")
	if not rows:
		return True

	cat_defaults = {
		c["name"]: (cint(c["default_enabled"]), cint(c["mandatory"]))
		for c in _safe_sql("SELECT name, default_enabled, mandatory FROM `tabMobile Notification Category`")
	}

	by_user: dict[str, list[dict]] = {}
	for r in rows:
		if r.get("user"):
			by_user.setdefault(r["user"], []).append(r)

	for user, user_rows in by_user.items():
		if frappe.db.exists("Mobile User Settings", user):
			doc = frappe.get_doc("Mobile User Settings", user)
		else:
			doc = frappe.get_doc({"doctype": "Mobile User Settings", "user": user, "pref_version": 1})

		qh_row = next((r for r in user_rows if cint(r.get("quiet_hours_enabled"))), None)
		if qh_row:
			doc.quiet_hours_enabled = 1
			doc.quiet_hours_start = qh_row.get("quiet_hours_start") or "22:00:00"
			doc.quiet_hours_end = qh_row.get("quiet_hours_end") or "07:00:00"
			doc.timezone = qh_row.get("timezone") or ""

		max_ver = max((cint(r.get("pref_version")) for r in user_rows), default=1)
		doc.pref_version = max(cint(doc.pref_version), max_ver, 1)

		existing_cats = {c.category for c in (doc.get("categories") or [])}
		for r in user_rows:
			cat = r.get("category")
			if not cat or cat not in cat_defaults or cat in existing_cats:
				continue
			default_val, is_mandatory = cat_defaults[cat]
			if is_mandatory:
				continue
			if cint(r.get("enabled")) != default_val:
				doc.append("categories", {"category": cat, "enabled": cint(r.get("enabled"))})

		doc.save(ignore_permissions=True)

	return len(by_user) == frappe.db.count("Mobile User Settings", {"user": ["in", list(by_user.keys())]})


def _step5_sessions_into_devices() -> bool:
	print("  v1_1 step5: migrate Mobile Session → Mobile Device")
	if not frappe.db.table_exists("Mobile Session"):
		return True

	sessions = _safe_sql("SELECT * FROM `tabMobile Session` WHERE enabled = 1 ORDER BY modified DESC")
	migrated_devices = set()
	for s in sessions:
		dev_name = s.get("device")
		if not dev_name or dev_name in migrated_devices or not frappe.db.exists("Mobile Device", dev_name):
			continue
		# Only copy if Mobile Device doesn't already have an active access_token_hash
		if not frappe.db.get_value("Mobile Device", dev_name, "access_token_hash"):
			frappe.db.set_value(
				"Mobile Device",
				dev_name,
				{
					"status": "ACTIVE",
					"access_token_hash": s.get("access_token_hash") or "",
					"refresh_token_hash": s.get("refresh_token_hash") or "",
					"access_expires_at": s.get("access_expires_at"),
					"refresh_expires_at": s.get("refresh_expires_at"),
					"last_seen_at": s.get("last_used_at") or now_datetime(),
					"session_epoch": cint(frappe.db.get_single_value("Primers Mobile Settings", "session_epoch") or 1),
					"session_started_at": s.get("creation") or now_datetime(),
				},
				update_modified=False,
			)
		migrated_devices.add(dev_name)

	return True
