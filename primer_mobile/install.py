"""Idempotent installation, seed, and custom field helpers for Primers Mobile."""

from __future__ import annotations

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

ROLE = "Mobile Admin"

CATEGORIES = [
	{
		"category_key": "approvals",
		"category_name": "Approvals",
		"label_en": "Approvals & Requests",
		"label_ar": "الموافقات والطلبات",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "approve_reject",
		"description": "الطلبات التي تنتظر موافقتك مثل الإجازات والمصاريف والورديات.",
	},
	{
		"category_key": "leave_status",
		"category_name": "Leave Status",
		"label_en": "Leave Status",
		"label_ar": "حالة طلبات الإجازة",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
		"description": "تحديثات الموافقة أو الرفض أو الإلغاء لطلبات إجازاتك.",
	},
	{
		"category_key": "payroll",
		"category_name": "Payroll",
		"label_en": "Payroll & Payslips",
		"label_ar": "الرواتب والمسيرات",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
		"description": "إشعارات عند صدور قسيمة الراتب الشهرية.",
	},
	{
		"category_key": "attendance_reminder",
		"category_name": "Attendance Reminder",
		"label_en": "Attendance Reminders",
		"label_ar": "تذكيرات الحضور والانصراف",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "none",
		"description": "تذكيرات مواعيد بداية ونهاية الوردية.",
	},
	{
		"category_key": "attendance_alert",
		"category_name": "Attendance Alert",
		"label_en": "Attendance Alerts",
		"label_ar": "تنبيهات الحضور",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
		"description": "تنبيهات التأخير أو السجلات الناقصة.",
	},
	{
		"category_key": "announcements",
		"category_name": "Announcements",
		"label_en": "Company Announcements",
		"label_ar": "تعميمات وإعلانات الشركة",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
		"description": "الإعلانات والتعميمات العامة من الإدارة.",
	},
	{
		"category_key": "system",
		"category_name": "System",
		"label_en": "System Notifications",
		"label_ar": "إشعارات النظام العامة",
		"enabled": 1,
		"mandatory": 1,
		"default_enabled": 1,
		"user_configurable": 0,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
		"description": "إشعارات النظام الإدارية الإلزامية.",
	},
	{
		"category_key": "security",
		"category_name": "Security",
		"label_en": "Security Alerts",
		"label_ar": "تنبيهات الأمان والجلسات",
		"enabled": 1,
		"mandatory": 1,
		"default_enabled": 1,
		"user_configurable": 0,
		"importance": "high",
		"bypass_quiet_hours": 1,
		"action_set": "none",
		"description": "تنبيهات فورية عند إنهاء الجلسة أو تسجيل الدخول من جهاز آخر.",
	},
	{
		"category_key": "config",
		"category_name": "Configuration",
		"label_en": "Configuration Updates",
		"label_ar": "تحديثات الإعدادات والتكوين",
		"enabled": 1,
		"mandatory": 1,
		"default_enabled": 1,
		"user_configurable": 0,
		"importance": "low",
		"bypass_quiet_hours": 1,
		"action_set": "none",
		"description": "إشعارات المزامنة الصامتة عند تعديل الإعدادات.",
	},
]

UNIFIED_FEATURES = [
	{
		"feature_key": "home",
		"feature_name": "Home",
		"label_en": "Home",
		"label_ar": "الرئيسية",
		"route_key": "home",
		"module_key": "common",
		"sort_order": 1,
		"release_state": "AVAILABLE",
		"icon": "home",
		"always_allowed": 1,
		"badge_source": "none",
	},
	{
		"feature_key": "checkin",
		"feature_name": "Check-in",
		"label_en": "Check-in",
		"label_ar": "تسجيل الحضور",
		"route_key": "hr_checkin",
		"module_key": "hr",
		"sort_order": 10,
		"release_state": "AVAILABLE",
		"icon": "checkin",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "attendance",
		"feature_name": "Attendance",
		"label_en": "Attendance",
		"label_ar": "سجل الحضور",
		"route_key": "hr_attendance",
		"module_key": "hr",
		"sort_order": 20,
		"release_state": "AVAILABLE",
		"icon": "calendar",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "leave",
		"feature_name": "Leave",
		"label_en": "Leave Applications",
		"label_ar": "طلبات الإجازة",
		"route_key": "hr_leave",
		"module_key": "hr",
		"sort_order": 30,
		"release_state": "AVAILABLE",
		"icon": "leave",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "holidays",
		"feature_name": "Holidays",
		"label_en": "Holidays",
		"label_ar": "العطلات الرسمية",
		"route_key": "hr_attendance",
		"module_key": "hr",
		"sort_order": 35,
		"release_state": "AVAILABLE",
		"icon": "calendar",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "payslip",
		"feature_name": "Payslip",
		"label_en": "Payslips",
		"label_ar": "قسائم الراتب",
		"route_key": "hr_payslips",
		"module_key": "hr",
		"sort_order": 40,
		"release_state": "AVAILABLE",
		"icon": "payslip",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "approvals",
		"feature_name": "Approvals",
		"label_en": "Approvals",
		"label_ar": "الموافقات والطلبات",
		"route_key": "approvals",
		"module_key": "hr",
		"sort_order": 50,
		"release_state": "AVAILABLE",
		"icon": "approvals",
		"always_allowed": 0,
		"badge_source": "pending_approvals_count",
	},
	{
		"feature_key": "notifications",
		"feature_name": "Notifications",
		"label_en": "Notifications",
		"label_ar": "صندوق الإشعارات",
		"route_key": "notifications",
		"module_key": "common",
		"sort_order": 60,
		"release_state": "AVAILABLE",
		"icon": "notifications",
		"always_allowed": 1,
		"badge_source": "unread_count",
	},
	{
		"feature_key": "expense_claims",
		"feature_name": "Expense Claims",
		"label_en": "Expense Claims",
		"label_ar": "مطالبات المصاريف",
		"route_key": "expense_claims",
		"module_key": "hr",
		"sort_order": 70,
		"release_state": "COMING_SOON",
		"icon": "expense",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "shift_requests",
		"feature_name": "Shift Requests",
		"label_en": "Shift Requests",
		"label_ar": "طلبات تغيير الورديات",
		"route_key": "shift_requests",
		"module_key": "hr",
		"sort_order": 80,
		"release_state": "COMING_SOON",
		"icon": "shift",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "attendance_requests",
		"feature_name": "Attendance Requests",
		"label_en": "Attendance Requests",
		"label_ar": "طلبات تصحيح الحضور",
		"route_key": "attendance_requests",
		"module_key": "hr",
		"sort_order": 90,
		"release_state": "COMING_SOON",
		"icon": "correction",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "accounts",
		"feature_name": "Accounts",
		"label_en": "Accounts & Finance",
		"label_ar": "الحسابات المالية",
		"route_key": "accounts_kpis",
		"module_key": "accounts",
		"sort_order": 100,
		"release_state": "COMING_SOON",
		"icon": "accounts",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "sales",
		"feature_name": "Sales",
		"label_en": "Sales",
		"label_ar": "المبيعات",
		"route_key": "sales_docs",
		"module_key": "sales",
		"sort_order": 110,
		"release_state": "COMING_SOON",
		"icon": "sales",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "purchase",
		"feature_name": "Purchase",
		"label_en": "Purchases",
		"label_ar": "المشتريات",
		"route_key": "purchase_docs",
		"module_key": "purchase",
		"sort_order": 120,
		"release_state": "COMING_SOON",
		"icon": "purchase",
		"always_allowed": 0,
		"badge_source": "none",
	},
	{
		"feature_key": "stock",
		"feature_name": "Stock",
		"label_en": "Inventory & Stock",
		"label_ar": "المخزون والمستودعات",
		"route_key": "stock_lookup",
		"module_key": "stock",
		"sort_order": 130,
		"release_state": "COMING_SOON",
		"icon": "stock",
		"always_allowed": 0,
		"badge_source": "none",
	},
]

APPROVAL_SOURCES = [
	{
		"doctype_target": "Leave Application",
		"enabled": 1,
		"release_state": "AVAILABLE",
		"label_en": "Leave Application",
		"label_ar": "طلب إجازة",
		"mode": "AUTO",
		"pending_status_field": "status",
		"pending_status_value": "Open",
		"approver_field": "leave_approver",
		"requires_comment_on_reject": 1,
		"allow_self_approval": 0,
	},
	{
		"doctype_target": "Expense Claim",
		"enabled": 1,
		"release_state": "COMING_SOON",
		"label_en": "Expense Claim",
		"label_ar": "مطالبة مصاريف",
		"mode": "AUTO",
		"pending_status_field": "approval_status",
		"pending_status_value": "Draft",
		"approver_field": "expense_approver",
		"requires_comment_on_reject": 1,
		"allow_self_approval": 0,
	},
	{
		"doctype_target": "Shift Request",
		"enabled": 1,
		"release_state": "COMING_SOON",
		"label_en": "Shift Request",
		"label_ar": "طلب وردية",
		"mode": "AUTO",
		"pending_status_field": "status",
		"pending_status_value": "Draft",
		"approver_field": "approver",
		"requires_comment_on_reject": 1,
		"allow_self_approval": 0,
	},
]


def after_install() -> None:
	bootstrap()
	create_default_configuration()
	setup_custom_fields()
	try:
		from primer_mobile.patches.v1_7_notifications_catalog import seed_notifications_catalog

		seed_notifications_catalog()
	except Exception:
		pass
	try:
		from primer_mobile.patches.v1_8_attendance_deductions import seed_attendance_deductions

		seed_attendance_deductions()
	except Exception:
		pass


def after_migrate() -> None:
	bootstrap()
	setup_custom_fields()
	try:
		from primer_mobile.patches.v1_6_sync_workspace_and_doctypes import sync_workspace_and_routes

		sync_workspace_and_routes()
	except Exception:
		pass
	try:
		from primer_mobile.patches.v1_7_notifications_catalog import seed_notifications_catalog

		seed_notifications_catalog()
	except Exception:
		pass
	try:
		from primer_mobile.patches.v1_8_attendance_deductions import seed_attendance_deductions

		seed_attendance_deductions()
	except Exception:
		pass


def bootstrap() -> None:
	"""Create app-owned roles, feature catalog, categories, and approval sources idempotently."""
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(ignore_permissions=True)

	if not frappe.db.exists("Singles", {"doctype": "Primers Mobile Settings", "field": "api_version"}):
		frappe.db.set_single_value("Primers Mobile Settings", "api_version", 1)
		frappe.db.set_single_value("Primers Mobile Settings", "config_version", 1)
		frappe.db.set_single_value("Primers Mobile Settings", "session_epoch", 1)

	for feat in UNIFIED_FEATURES:
		key = feat["feature_key"]
		if not frappe.db.exists("Mobile Feature", key):
			frappe.get_doc({"doctype": "Mobile Feature", "enabled": 1, **feat}).insert(ignore_permissions=True)
		else:
			updates = {}
			for field in ("label_en", "label_ar", "module_key", "route_key", "icon", "sort_order", "badge_source"):
				val = frappe.db.get_value("Mobile Feature", key, field)
				if val is None or val == "":
					updates[field] = feat[field]
			if updates:
				frappe.db.set_value("Mobile Feature", key, updates, update_modified=False)

	for cat in CATEGORIES:
		key = cat["category_key"]
		if not frappe.db.exists("Mobile Notification Category", key):
			frappe.get_doc({"doctype": "Mobile Notification Category", **cat}).insert(ignore_permissions=True)
		else:
			update_dict = {}
			for field in ("label_en", "label_ar", "importance", "bypass_quiet_hours", "action_set", "user_configurable"):
				val = frappe.db.get_value("Mobile Notification Category", key, field)
				if val is None or val == "":
					update_dict[field] = cat[field]
			if update_dict:
				frappe.db.set_value("Mobile Notification Category", key, update_dict, update_modified=False)

	for src in APPROVAL_SOURCES:
		dt = src["doctype_target"]
		if not frappe.db.exists("Mobile Approval Source", dt):
			frappe.get_doc({"doctype": "Mobile Approval Source", **src}).insert(ignore_permissions=True)


def create_default_configuration() -> dict:
	"""Idempotently seed catalog, categories, settings defaults, and 'All Employees' profile."""
	bootstrap()

	settings = frappe.get_single("Primers Mobile Settings")
	if not settings.enabled:
		settings.enabled = 1
	if not settings.session_epoch:
		settings.session_epoch = 1
	if not settings.access_token_ttl_minutes:
		settings.access_token_ttl_minutes = 60
	if settings.refresh_token_ttl_days is None:
		settings.refresh_token_ttl_days = 0
	if not settings.max_active_devices_per_user:
		settings.max_active_devices_per_user = 2
	if not settings.log_retention_days:
		settings.log_retention_days = 90
	settings.save(ignore_permissions=True)

	created_profile = False
	if not frappe.db.exists("Mobile Access Profile", "All Employees"):
		available_keys = frappe.get_all(
			"Mobile Feature",
			filters={"enabled": 1, "release_state": "AVAILABLE", "always_allowed": 0},
			pluck="feature_key",
		)
		doc = frappe.get_doc(
			{
				"doctype": "Mobile Access Profile",
				"profile_name": "All Employees",
				"enabled": 1,
				"priority": 100,
				"show_salary_amounts": 1,
				"allow_payslip_pdf": 1,
				"allow_leave_cancellation": 1,
				"allow_quiet_hours": 1,
				"app_lock_timeout_minutes": 0,
				"checkin_mode": "GEOFENCE",
				"require_selfie": 0,
				"require_reason": 0,
				"block_mock_location": 1,
				"max_gps_accuracy_meters": 50,
				"minimum_interval_minutes": 1,
				"allow_manual_log_type": 0,
				"assignments": [{"applies_to": "Everyone"}],
				"features": [{"feature": key} for key in available_keys],
			}
		)
		doc.insert(ignore_permissions=True)
		created_profile = True

	return {"seeded": True, "created_profile": created_profile}


def setup_custom_fields() -> None:
	"""Add custom fields on Employee Checkin and User idempotently."""
	custom_fields = {
		"Employee Checkin": [
			{
				"fieldname": "pm_mobile_device",
				"label": "Mobile Device",
				"fieldtype": "Link",
				"options": "Mobile Device",
				"insert_after": "device_id",
				"read_only": 1,
			},
			{
				"fieldname": "pm_accuracy_m",
				"label": "GPS Accuracy (Meters)",
				"fieldtype": "Float",
				"insert_after": "pm_mobile_device",
				"read_only": 1,
			},
			{
				"fieldname": "pm_client_time_utc",
				"label": "Client Capture Time (UTC)",
				"fieldtype": "Data",
				"insert_after": "pm_accuracy_m",
				"read_only": 1,
			},
			{
				"fieldname": "pm_reason",
				"label": "Check-in Reason",
				"fieldtype": "Small Text",
				"insert_after": "pm_client_time_utc",
			},
			{
				"fieldname": "pm_selfie_file",
				"label": "Selfie Photo",
				"fieldtype": "Attach",
				"insert_after": "pm_reason",
			},
			{
				"fieldname": "pm_source",
				"label": "Check-in Source",
				"fieldtype": "Select",
				"options": "Mobile\nBiometric\nManual\nMission\nImport\nOther",
				"default": "Mobile",
				"insert_after": "pm_selfie_file",
			},
			{
				"fieldname": "pm_is_mock_reported",
				"label": "Mock Location Reported",
				"fieldtype": "Check",
				"default": "0",
				"insert_after": "pm_source",
				"read_only": 1,
			},
			{
				"fieldname": "pm_mobile_location",
				"label": "Matched Mobile Location",
				"fieldtype": "Link",
				"options": "Mobile Location",
				"insert_after": "pm_is_mock_reported",
				"read_only": 1,
			},
			{
				"fieldname": "location_status",
				"label": "Location Status",
				"fieldtype": "Select",
				"options": "Inside Radius\nOutside Radius\nMission\nNo GPS",
				"insert_after": "pm_mobile_location",
				"read_only": 1,
			},
			{
				"fieldname": "pm_distance_m",
				"label": "Distance to Location (Meters)",
				"fieldtype": "Float",
				"insert_after": "location_status",
				"read_only": 1,
			},
			{
				"fieldname": "pm_geolocation",
				"label": "Check-in Geolocation",
				"fieldtype": "Geolocation",
				"insert_after": "pm_distance_m",
				"read_only": 1,
			},
			{
				"fieldname": "pm_maps_link",
				"label": "Google Maps Link",
				"fieldtype": "Data",
				"options": "URL",
				"insert_after": "pm_geolocation",
				"read_only": 1,
			},
			{
				"fieldname": "pm_mission",
				"label": "Mobile Mission",
				"fieldtype": "Link",
				"options": "Mobile Mission",
				"insert_after": "pm_maps_link",
				"read_only": 1,
			},
			{
				"fieldname": "late_minutes",
				"label": "Late Minutes",
				"fieldtype": "Int",
				"default": "0",
				"insert_after": "pm_mission",
				"read_only": 1,
			},
		],
		"User": [
			{
				"fieldname": "pm_mobile_access",
				"label": "Has Mobile Access",
				"fieldtype": "Check",
				"default": "0",
				"insert_after": "enabled",
				"description": "منح المستخدم حق الوصول إلى تطبيق الموبايل",
			}
		],
	}

	if "hrms" in (frappe.get_installed_apps() or []):
		custom_fields["Attendance"] = [
			{
				"fieldname": "pm_deduction_section",
				"label": "Attendance Deduction Facts",
				"fieldtype": "Section Break",
				"collapsible": 1,
				"insert_after": "early_exit",
			},
			{
				"fieldname": "late_minutes",
				"label": "Late Minutes",
				"fieldtype": "Int",
				"default": "0",
				"read_only": 1,
				"insert_after": "pm_deduction_section",
			},
			{
				"fieldname": "early_exit_minutes",
				"label": "Early Exit Minutes",
				"fieldtype": "Int",
				"default": "0",
				"read_only": 1,
				"insert_after": "late_minutes",
			},
			{
				"fieldname": "missing_punch",
				"label": "Missing Punch",
				"fieldtype": "Select",
				"options": "None\nMissing IN\nMissing OUT",
				"default": "None",
				"read_only": 1,
				"insert_after": "early_exit_minutes",
			},
			{
				"fieldname": "mission",
				"label": "Mobile Mission",
				"fieldtype": "Link",
				"options": "Mobile Mission",
				"read_only": 1,
				"insert_after": "missing_punch",
			},
		]
		custom_fields["Shift Type"] = [
			{
				"fieldname": "attendance_deduction_section",
				"label": "Attendance Deduction",
				"fieldtype": "Section Break",
				"collapsible": 1,
				"insert_after": "early_exit_grace_period",
			},
			{
				"fieldname": "enable_deduction_rules",
				"label": "Enable Deduction Rules",
				"fieldtype": "Check",
				"default": "0",
				"insert_after": "attendance_deduction_section",
			},
			{
				"fieldname": "reset_period",
				"label": "Reset Period",
				"fieldtype": "Select",
				"options": "Weekly\nHalf Month\nMonthly",
				"default": "Monthly",
				"depends_on": "eval:doc.enable_deduction_rules",
				"insert_after": "enable_deduction_rules",
			},
			{
				"fieldname": "deduction_rules",
				"label": "Deduction Rules",
				"fieldtype": "Table",
				"options": "Shift Deduction Rule",
				"depends_on": "eval:doc.enable_deduction_rules",
				"insert_after": "reset_period",
			},
		]
		custom_fields["Salary Slip"] = [
			{
				"fieldname": "attendance_deduction_section",
				"label": "Attendance Deductions",
				"fieldtype": "Section Break",
				"collapsible": 1,
				"insert_after": "deductions",
			},
			{
				"fieldname": "attendance_deduction_days",
				"label": "Attendance Deduction Days",
				"fieldtype": "Float",
				"default": "0",
				"read_only": 1,
				"insert_after": "attendance_deduction_section",
			},
			{
				"fieldname": "attendance_deduction_amount",
				"label": "Attendance Deduction Amount",
				"fieldtype": "Currency",
				"default": "0",
				"read_only": 1,
				"insert_after": "attendance_deduction_days",
			},
			{
				"fieldname": "attendance_deduction_details",
				"label": "Attendance Deduction Details",
				"fieldtype": "Table",
				"options": "Attendance Deduction Detail",
				"read_only": 1,
				"depends_on": "eval:(doc.attendance_deduction_details && doc.attendance_deduction_details.length > 0)",
				"insert_after": "attendance_deduction_amount",
			},
		]
	else:
		custom_fields.pop("Employee Checkin", None)

	create_custom_fields(custom_fields, update=True)
