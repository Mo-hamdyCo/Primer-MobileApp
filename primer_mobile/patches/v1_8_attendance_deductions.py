"""Idempotent patch: Attendance Deduction Custom Fields, Settings, Salary Component, and Doc Configs."""

from __future__ import annotations

import frappe


def _ensure_salary_component() -> None:
	if "hrms" not in (frappe.get_installed_apps() or []):
		return
	if not frappe.db.exists("DocType", "Salary Component"):
		return
	if not frappe.db.exists("Salary Component", "Attendance Deduction"):
		frappe.get_doc(
			{
				"doctype": "Salary Component",
				"salary_component": "Attendance Deduction",
				"salary_component_abbr": "ATTD",
				"type": "Deduction",
				"do_not_include_in_total": 0,
				"description": "Automatic attendance deduction computed from Shift Type rules on Salary Slip validate.",
			}
		).insert(ignore_permissions=True)


def _ensure_settings_defaults() -> None:
	if not frappe.db.table_exists("Attendance Deduction Settings"):
		return
	doc = frappe.get_single("Attendance Deduction Settings")
	changed = False
	if not doc.deduction_basis:
		doc.deduction_basis = "Base"
		changed = True
	if not doc.days_divisor:
		doc.days_divisor = 30
		changed = True
	if not doc.max_deduction_per_day:
		doc.max_deduction_per_day = 100
		changed = True
	if not (doc.get("apply_on_status") or []):
		for st in ("Present", "Work From Home", "Half Day"):
			doc.append("apply_on_status", {"status": st})
		changed = True
	if changed:
		doc.save(ignore_permissions=True)


def _ensure_doc_configs() -> None:
	if not frappe.db.table_exists("Mobile Doc Config"):
		return
	configs = [
		{
			"config_key": "hr_attendance_list",
			"view_type": "DocType",
			"target_doctype": "Attendance",
			"module_key": "hr",
			"label_ar": "سجلات الحضور والانصراف",
			"label_en": "Attendance Records",
			"icon": "people",
			"sort_order": 15,
			"required_feature": "attendance",
			"title_field": "employee_name",
			"subtitle_field": "attendance_date",
			"status_field": "status",
			"allowed_sort_field": "attendance_date",
			"enabled": 1,
			"release_state": "AVAILABLE",
			"read_only": 1,
		},
		{
			"config_key": "hr_checkin_logs",
			"view_type": "DocType",
			"target_doctype": "Employee Checkin",
			"module_key": "hr",
			"label_ar": "بصمات الحضور",
			"label_en": "Employee Check-ins",
			"icon": "people",
			"sort_order": 16,
			"required_feature": "checkin",
			"title_field": "employee_name",
			"subtitle_field": "time",
			"status_field": "log_type",
			"allowed_sort_field": "time",
			"enabled": 1,
			"release_state": "AVAILABLE",
			"read_only": 1,
		},
		{
			"config_key": "hr_missions_view",
			"view_type": "DocType",
			"target_doctype": "Mobile Mission",
			"module_key": "hr",
			"label_ar": "عرض المأموريات",
			"label_en": "Mobile Missions",
			"icon": "folder",
			"sort_order": 17,
			"required_feature": "missions",
			"title_field": "title",
			"subtitle_field": "employee_name",
			"status_field": "status",
			"allowed_sort_field": "mission_date",
			"enabled": 1,
			"release_state": "AVAILABLE",
			"read_only": 1,
		},
	]
	for cfg in configs:
		key = cfg["config_key"]
		if not frappe.db.exists("Mobile Doc Config", key):
			if cfg["target_doctype"] in ("Attendance", "Employee Checkin") and "hrms" not in (frappe.get_installed_apps() or []):
				continue
			frappe.get_doc({"doctype": "Mobile Doc Config", **cfg}).insert(ignore_permissions=True)


def seed_attendance_deductions() -> None:
	from primer_mobile.install import setup_custom_fields

	setup_custom_fields()
	_ensure_salary_component()
	_ensure_settings_defaults()
	_ensure_doc_configs()


def execute() -> None:
	seed_attendance_deductions()
