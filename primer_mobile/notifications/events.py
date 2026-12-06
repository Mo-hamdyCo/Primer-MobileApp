"""Single source of truth for notification categories, event catalog, and safe Jinja rendering."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any

import frappe

try:
	from jinja2 import ChainableUndefined
	from jinja2.sandbox import SandboxedEnvironment

	_JINJA_ENV = SandboxedEnvironment(undefined=ChainableUndefined, autoescape=False)
except ImportError:  # pragma: no cover - offline host without jinja2
	_JINJA_ENV = None

CATEGORIES_CATALOG: list[dict[str, Any]] = [
	{
		"category_key": "approvals",
		"category_name": "Approvals",
		"label_en": "Approvals",
		"label_ar": "الموافقات",
		"description_en": "Requests waiting for your approval or action.",
		"description_ar": "الطلبات التي تنتظر موافقتك أو إجراءك.",
		"enabled": 1,
		"mandatory": 1,
		"default_enabled": 1,
		"user_configurable": 0,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "approve_reject",
	},
	{
		"category_key": "requests",
		"category_name": "My Requests",
		"label_en": "My Requests",
		"label_ar": "طلباتي",
		"description_en": "Decisions and status updates on your own requests.",
		"description_ar": "قرارات الموافقة والرفض وتحديثات طلباتك.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
	{
		"category_key": "payroll",
		"category_name": "Payroll",
		"label_en": "Payroll & Payslips",
		"label_ar": "الرواتب والمسيرات",
		"description_en": "Alerts when a new payslip is published.",
		"description_ar": "تنبيهات عند صدور قسيمة الراتب الشهرية.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
	{
		"category_key": "attendance",
		"category_name": "Attendance",
		"label_en": "Attendance & Shifts",
		"label_ar": "الحضور والورديات",
		"description_en": "Check-in reminders, shift assignments, and upcoming holidays.",
		"description_ar": "تذكيرات الحضور والانصراف، الورديات، والإجازات الرسمية.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
	{
		"category_key": "announcements",
		"category_name": "Announcements",
		"label_en": "Announcements",
		"label_ar": "التعميمات والإعلانات",
		"description_en": "Company announcements, birthdays, and team news.",
		"description_ar": "التعميمات الإدارية والمناسبات الخاصة بالموظفين.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
	{
		"category_key": "tasks",
		"category_name": "Tasks & Mentions",
		"label_en": "Tasks & Mentions",
		"label_ar": "المهام والإشارات",
		"description_en": "Assignments, mentions, and shared documents.",
		"description_ar": "المستندات المسندة إليك والإشارات والمشاركات.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
	{
		"category_key": "hr_alerts",
		"category_name": "HR Alerts",
		"label_en": "HR Alerts",
		"label_ar": "تنبيهات الموارد البشرية",
		"description_en": "Contract/probation notices and check-in security alerts for HR.",
		"description_ar": "تنبيهات انتهاء العقود والتجربة ومحاولات البصمة المشبوهة.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "default",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
	{
		"category_key": "system",
		"category_name": "System & Security",
		"label_en": "System & Security",
		"label_ar": "النظام والأمان",
		"description_en": "Mandatory session, security, and diagnostic notifications.",
		"description_ar": "تنبيهات الأمان والجلسات وإشعارات النظام الإلزامية.",
		"enabled": 1,
		"mandatory": 1,
		"default_enabled": 1,
		"user_configurable": 0,
		"importance": "high",
		"bypass_quiet_hours": 1,
		"action_set": "none",
	},
	{
		"category_key": "missions",
		"category_name": "Missions",
		"label_en": "Field Missions",
		"label_ar": "المأموريات",
		"description_en": "Assigned missions, mission approvals, and mission expenses.",
		"description_ar": "المأموريات المسندة وحالة اعتماد الطلبات والمصاريف.",
		"enabled": 1,
		"mandatory": 0,
		"default_enabled": 1,
		"user_configurable": 1,
		"importance": "high",
		"bypass_quiet_hours": 0,
		"action_set": "none",
	},
]

_DOCTYPE_LABELS_AR: dict[str, str] = {
	"Leave Application": "طلب إجازة",
	"Salary Slip": "قسيمة راتب",
	"Attendance Request": "طلب تعديل حضور",
	"Expense Claim": "مطالبة مصروفات",
	"Shift Assignment": "تعيين وردية",
	"Leave Allocation": "تخصيص رصيد إجازة",
	"Mobile Mission": "مأمورية",
	"Mobile Announcement": "تعميم",
	"Sales Order": "أمر بيع",
	"Purchase Order": "أمر شراء",
	"Payment Entry": "سند دفع",
	"Material Request": "طلب مواد",
}

_LEAVE_STATUS_AR: dict[str, str] = {
	"Approved": "تم اعتماد إجازتك",
	"Rejected": "تم رفض إجازتك",
	"Cancelled": "تم إلغاء إجازتك",
}

_LEAVE_STATUS_EN: dict[str, str] = {
	"Approved": "Your leave was approved",
	"Rejected": "Your leave was rejected",
	"Cancelled": "Your leave was cancelled",
}


def fmt_date(value: Any) -> str:
	"""Format date/datetime/string safely as YYYY-MM-DD without raising."""
	if value is None or value == "":
		return ""
	try:
		if isinstance(value, datetime):
			return value.strftime("%Y-%m-%d")
		if isinstance(value, date):
			return value.strftime("%Y-%m-%d")
		s = str(value).strip()
		if len(s) >= 10 and s[4:5] == "-" and s[7:8] == "-":
			return s[:10]
		return s
	except Exception:
		return ""


def doctype_label(dt: Any, lang: str = "en") -> str:
	"""Human-friendly DocType label without raising."""
	if not dt:
		return ""
	name = str(dt).strip()
	if (lang or "en").lower().startswith("ar"):
		if name in _DOCTYPE_LABELS_AR:
			return _DOCTYPE_LABELS_AR[name]
		try:
			return frappe._(name)
		except Exception:
			return name
	return name


# TTL constants (seconds) per Section 3.4 F4
_TTL_APPROVAL = 86400  # 24h
_TTL_REMINDER = 5400  # 1.5h
_TTL_ANNOUNCEMENT = 604800  # 7d
_TTL_TEST = 60  # 60s
_TTL_DEFAULT = 86400  # 24h


EVENTS: dict[str, dict[str, Any]] = {
	"leave.requested": {
		"key": "leave.requested",
		"category": "approvals",
		"notification_type": "approval_requested",
		"default_audience": "leave_approver",
		"title_ar": "طلب إجازة بانتظار موافقتك",
		"body_ar": "{{ doc.employee_name or doc.employee or 'موظف' }} · {{ doc.leave_type or 'إجازة' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% if doc.to_date %} ← {{ fmt_date(doc.to_date) }}{% endif %}{% endif %}",
		"title_en": "Leave request awaiting your approval",
		"body_en": "{{ doc.employee_name or doc.employee or 'Employee' }} · {{ doc.leave_type or 'Leave' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% if doc.to_date %} -> {{ fmt_date(doc.to_date) }}{% endif %}{% endif %}",
		"fallback_title_ar": "طلب إجازة بانتظار موافقتك",
		"fallback_body_ar": "يوجد طلب إجازة جديد بانتظار المراجعة.",
		"fallback_title_en": "Leave request awaiting your approval",
		"fallback_body_en": "A leave request is waiting for your review.",
		"route_template": "/approvals",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": False,
	},
	"leave.decided": {
		"key": "leave.decided",
		"category": "requests",
		"notification_type": "leave_status_changed",
		"default_audience": "employee",
		"title_ar": "{{ status_title_ar or 'تم تحديث طلب إجازتك' }}",
		"body_ar": "{{ doc.leave_type or 'إجازة' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% if doc.to_date %} ← {{ fmt_date(doc.to_date) }}{% endif %}{% endif %}",
		"title_en": "{{ status_title_en or 'Leave request updated' }}",
		"body_en": "{{ doc.leave_type or 'Leave' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% if doc.to_date %} -> {{ fmt_date(doc.to_date) }}{% endif %}{% endif %}",
		"fallback_title_ar": "تم تحديث حالة طلب الإجازة",
		"fallback_body_ar": "راجع تفاصيل طلب إجازتك في التطبيق.",
		"fallback_title_en": "Your leave request was updated",
		"fallback_body_en": "Open the app to view your leave application details.",
		"route_template": "{% if doc.name %}/leave/{{ doc.name }}{% else %}/leave{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": False,
	},
	"payslip.ready": {
		"key": "payslip.ready",
		"category": "payroll",
		"notification_type": "salary_slip_submitted",
		"default_audience": "employee",
		"title_ar": "قسيمة الراتب جاهزة",
		"body_ar": "قسيمة {{ period or fmt_date(doc.start_date) or 'هذا الشهر' }} متاحة الآن",
		"title_en": "Your payslip is ready",
		"body_en": "{{ period or fmt_date(doc.start_date) or 'Latest' }} payslip is available",
		"fallback_title_ar": "قسيمة الراتب جاهزة",
		"fallback_body_ar": "تم إصدار قسيمة الراتب الخاصة بك.",
		"fallback_title_en": "Your payslip is ready",
		"fallback_body_en": "Your new payslip is now available.",
		"route_template": "{% if doc.name %}/payslips/{{ doc.name }}{% else %}/payslips{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": False,
	},
	"workflow.action_required": {
		"key": "workflow.action_required",
		"category": "approvals",
		"notification_type": "approval_requested",
		"default_audience": "workflow_user",
		"title_ar": "طلب بانتظار إجراءك",
		"body_ar": "{{ doctype_label(ref_doctype or doc.reference_doctype or doc.doctype, 'ar') }} {{ doc_name or doc.reference_name or doc.name or '' }}",
		"title_en": "Request awaiting your action",
		"body_en": "{{ doctype_label(ref_doctype or doc.reference_doctype or doc.doctype, 'en') }} {{ doc_name or doc.reference_name or doc.name or '' }}",
		"fallback_title_ar": "طلب بانتظار إجراءك",
		"fallback_body_ar": "يوجد طلب جديد يتطلب إجراءك.",
		"fallback_title_en": "Request awaiting your action",
		"fallback_body_en": "A request requires your action.",
		"route_template": "/approvals",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": False,
	},
	"workflow.decided": {
		"key": "workflow.decided",
		"category": "requests",
		"notification_type": "system",
		"default_audience": "requester",
		"title_ar": "تم تحديث حالة طلبك",
		"body_ar": "{{ doctype_label(doc.doctype, 'ar') }} {{ doc_name or doc.name or '' }}{% if state %} ← {{ state }}{% endif %}",
		"title_en": "Your request was updated",
		"body_en": "{{ doctype_label(doc.doctype, 'en') }} {{ doc_name or doc.name or '' }}{% if state %} -> {{ state }}{% endif %}",
		"fallback_title_ar": "تم تحديث حالة طلبك",
		"fallback_body_ar": "تغيرت حالة أحد طلباتك.",
		"fallback_title_en": "Your request was updated",
		"fallback_body_en": "One of your requests has been updated.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": False,
	},
	"announcement.broadcast": {
		"key": "announcement.broadcast",
		"category": "announcements",
		"notification_type": "announcement",
		"default_audience": "audience",
		"title_ar": "{{ title_ar or doc.title_ar or 'تعميم إداري' }}",
		"body_ar": "{{ body_ar or doc.body_ar or '' }}",
		"title_en": "{{ title_en or doc.title_en or 'Announcement' }}",
		"body_en": "{{ body_en or doc.body_en or '' }}",
		"fallback_title_ar": "تعميم إداري",
		"fallback_body_ar": "اضغط لقراءة التعميم.",
		"fallback_title_en": "Company Announcement",
		"fallback_body_en": "Tap to read the announcement.",
		"route_template": "{{ route or ('/notification/' ~ (nid or '')) }}",
		"importance": "default",
		"ttl_seconds": _TTL_ANNOUNCEMENT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": True,
	},
	"test.push": {
		"key": "test.push",
		"category": "system",
		"notification_type": "test",
		"default_audience": "device",
		"title_ar": "إشعار تجريبي",
		"body_ar": "وصل الإشعار بنجاح{% if timestamp %} ({{ timestamp }}){% endif %}",
		"title_en": "Test notification",
		"body_en": "Push notification delivered successfully{% if timestamp %} ({{ timestamp }}){% endif %}",
		"fallback_title_ar": "إشعار تجريبي",
		"fallback_body_ar": "وصل الإشعار بنجاح",
		"fallback_title_en": "Test notification",
		"fallback_body_en": "Push notification delivered successfully",
		"route_template": "/notifications",
		"importance": "high",
		"ttl_seconds": _TTL_TEST,
		"send_push": True,
		"in_app_only": False,
		"tier": "P0",
		"default_enabled": True,
		"allow_actor": True,
	},
	"attendance_request.requested": {
		"key": "attendance_request.requested",
		"category": "approvals",
		"notification_type": "approval_requested",
		"default_audience": "approver",
		"title_ar": "طلب تعديل حضور بانتظارك",
		"body_ar": "{{ doc.employee_name or doc.employee or 'موظف' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% endif %}",
		"title_en": "Attendance request awaiting approval",
		"body_en": "{{ doc.employee_name or doc.employee or 'Employee' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% endif %}",
		"fallback_title_ar": "طلب تعديل حضور بانتظارك",
		"fallback_body_ar": "يوجد طلب تعديل حضور بانتظار المراجعة.",
		"fallback_title_en": "Attendance request awaiting approval",
		"fallback_body_en": "An attendance request is waiting for your approval.",
		"route_template": "/approvals",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"attendance_request.decided": {
		"key": "attendance_request.decided",
		"category": "requests",
		"notification_type": "system",
		"default_audience": "employee",
		"title_ar": "تم تحديث طلب الحضور",
		"body_ar": "{% if state %}الحالة: {{ state }}{% else %}تمت مراجعة طلب تعديل الحضور{% endif %}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% endif %}",
		"title_en": "Attendance request updated",
		"body_en": "{% if state %}Status: {{ state }}{% else %}Your attendance request was updated{% endif %}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% endif %}",
		"fallback_title_ar": "تم تحديث طلب الحضور",
		"fallback_body_ar": "تغيرت حالة طلب تعديل الحضور الخاص بك.",
		"fallback_title_en": "Attendance request updated",
		"fallback_body_en": "Your attendance request status changed.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"expense_claim.requested": {
		"key": "expense_claim.requested",
		"category": "approvals",
		"notification_type": "approval_requested",
		"default_audience": "expense_approver",
		"title_ar": "مطالبة مصروفات بانتظارك",
		"body_ar": "{{ doc.employee_name or doc.employee or 'موظف' }} · {{ doc.name or '' }}",
		"title_en": "Expense claim awaiting your approval",
		"body_en": "{{ doc.employee_name or doc.employee or 'Employee' }} · {{ doc.name or '' }}",
		"fallback_title_ar": "مطالبة مصروفات بانتظارك",
		"fallback_body_ar": "توجد مطالبة مصروفات جديدة بانتظار الموافقة.",
		"fallback_title_en": "Expense claim awaiting approval",
		"fallback_body_en": "An expense claim requires your approval.",
		"route_template": "/approvals",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"expense_claim.decided": {
		"key": "expense_claim.decided",
		"category": "requests",
		"notification_type": "system",
		"default_audience": "employee",
		"title_ar": "تم تحديث مطالبة المصروفات",
		"body_ar": "{{ doc.name or '' }}{% if state %} · {{ state }}{% endif %}",
		"title_en": "Expense claim updated",
		"body_en": "{{ doc.name or '' }}{% if state %} · {{ state }}{% endif %}",
		"fallback_title_ar": "تم تحديث مطالبة المصروفات",
		"fallback_body_ar": "تم تحديث حالة مطالبة المصروفات الخاصة بك.",
		"fallback_title_en": "Expense claim updated",
		"fallback_body_en": "Your expense claim status was updated.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"shift.assigned": {
		"key": "shift.assigned",
		"category": "attendance",
		"notification_type": "attendance_alert",
		"default_audience": "employee",
		"title_ar": "تم تعيين وردية جديدة",
		"body_ar": "{{ doc.shift_type or shift_type or 'الوردية' }}{% if doc.start_date %} من {{ fmt_date(doc.start_date) }}{% endif %}",
		"title_en": "New shift assigned",
		"body_en": "{{ doc.shift_type or shift_type or 'Shift' }}{% if doc.start_date %} from {{ fmt_date(doc.start_date) }}{% endif %}",
		"fallback_title_ar": "تم تعيين وردية جديدة",
		"fallback_body_ar": "تم تحديث جدول ورديتك.",
		"fallback_title_en": "New shift assigned",
		"fallback_body_en": "A new shift has been assigned to you.",
		"route_template": "/checkin",
		"importance": "high",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"checkin.reminder_start": {
		"key": "checkin.reminder_start",
		"category": "attendance",
		"notification_type": "attendance_reminder",
		"default_audience": "employee",
		"title_ar": "لا تنسَ تسجيل الحضور",
		"body_ar": "ورديتك تبدأ {{ start_time or '' }}",
		"title_en": "Don't forget to check in",
		"body_en": "Your shift starts at {{ start_time or '' }}",
		"fallback_title_ar": "لا تنسَ تسجيل الحضور",
		"fallback_body_ar": "حان وقت تسجيل الحضور للوردية.",
		"fallback_title_en": "Don't forget to check in",
		"fallback_body_en": "Your shift is starting soon.",
		"route_template": "/checkin",
		"importance": "high",
		"ttl_seconds": _TTL_REMINDER,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": True,
	},
	"checkin.missed_out": {
		"key": "checkin.missed_out",
		"category": "attendance",
		"notification_type": "attendance_reminder",
		"default_audience": "employee",
		"title_ar": "لم تسجّل الانصراف",
		"body_ar": "ورديتك انتهت {{ end_time or '' }}",
		"title_en": "You haven't checked out",
		"body_en": "Your shift ended at {{ end_time or '' }}",
		"fallback_title_ar": "لم تسجّل الانصراف",
		"fallback_body_ar": "انتهت ورديتك ولم يتم تسجيل الانصراف بعد.",
		"fallback_title_en": "You haven't checked out",
		"fallback_body_en": "Your shift has ended and no check-out was recorded.",
		"route_template": "/checkin",
		"importance": "high",
		"ttl_seconds": _TTL_REMINDER,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": True,
	},
	"frappe.assignment": {
		"key": "frappe.assignment",
		"category": "tasks",
		"notification_type": "system",
		"default_audience": "for_user",
		"title_ar": "إسناد مهمة جديدة",
		"body_ar": "{{ subject or 'تم إسناد مستند جديد إليك' }}",
		"title_en": "New assignment",
		"body_en": "{{ subject or 'A document was assigned to you' }}",
		"fallback_title_ar": "إسناد مهمة جديدة",
		"fallback_body_ar": "تم إسناد عنصر جديد إليك.",
		"fallback_title_en": "New assignment",
		"fallback_body_en": "You have a new assignment.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"frappe.mention": {
		"key": "frappe.mention",
		"category": "tasks",
		"notification_type": "system",
		"default_audience": "for_user",
		"title_ar": "تمت الإشارة إليك",
		"body_ar": "{{ subject or 'تم ذكرك في مستند' }}",
		"title_en": "You were mentioned",
		"body_en": "{{ subject or 'You were mentioned on a document' }}",
		"fallback_title_ar": "تمت الإشارة إليك",
		"fallback_body_ar": "تم ذكرك في النظام.",
		"fallback_title_en": "You were mentioned",
		"fallback_body_en": "Someone mentioned you.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"frappe.share": {
		"key": "frappe.share",
		"category": "tasks",
		"notification_type": "system",
		"default_audience": "for_user",
		"title_ar": "مشاركة مستند معك",
		"body_ar": "{{ subject or 'تمت مشاركة مستند معك' }}",
		"title_en": "Document shared with you",
		"body_en": "{{ subject or 'A document was shared with you' }}",
		"fallback_title_ar": "مشاركة مستند معك",
		"fallback_body_ar": "تمت مشاركة مستند معك.",
		"fallback_title_en": "Document shared with you",
		"fallback_body_en": "A document was shared with you.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"frappe.alert": {
		"key": "frappe.alert",
		"category": "system",
		"notification_type": "system",
		"default_audience": "for_user",
		"title_ar": "تنبيه من النظام",
		"body_ar": "{{ subject or 'لديك تنبيه جديد' }}",
		"title_en": "System alert",
		"body_en": "{{ subject or 'You have a new system alert' }}",
		"fallback_title_ar": "تنبيه من النظام",
		"fallback_body_ar": "لديك تنبيه جديد.",
		"fallback_title_en": "System alert",
		"fallback_body_en": "You have a new system alert.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": False,
	},
	"session.revoked_elsewhere": {
		"key": "session.revoked_elsewhere",
		"category": "system",
		"notification_type": "session_revoked",
		"default_audience": "device",
		"title_ar": "تم تسجيل الدخول من جهاز آخر",
		"body_ar": "سجّل الدخول من جديد للمتابعة",
		"title_en": "Signed in on another device",
		"body_en": "Sign in again to continue",
		"fallback_title_ar": "انتهت الجلسة",
		"fallback_body_ar": "يرجى تسجيل الدخول من جديد للمتابعة.",
		"fallback_title_en": "Session ended",
		"fallback_body_en": "Please sign in again to continue.",
		"route_template": "/notifications",
		"importance": "high",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P1",
		"default_enabled": True,
		"allow_actor": True,
	},
	"approvals.digest": {
		"key": "approvals.digest",
		"category": "approvals",
		"notification_type": "approval_requested",
		"default_audience": "approver",
		"title_ar": "ملخص الموافقات المعلقة",
		"body_ar": "لديك {{ count or 1 }} طلبات بانتظار موافقتك",
		"title_en": "Pending approvals digest",
		"body_en": "You have {{ count or 1 }} requests pending",
		"fallback_title_ar": "ملخص الموافقات المعلقة",
		"fallback_body_ar": "لديك طلبات بانتظار موافقتك.",
		"fallback_title_en": "Pending approvals digest",
		"fallback_body_en": "You have requests pending your approval.",
		"route_template": "/approvals",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"holiday.upcoming": {
		"key": "holiday.upcoming",
		"category": "attendance",
		"notification_type": "attendance_alert",
		"default_audience": "employees",
		"title_ar": "إجازة رسمية غدًا",
		"body_ar": "{{ description or 'عطلة رسمية غدًا' }}",
		"title_en": "Holiday tomorrow",
		"body_en": "{{ description or 'Upcoming public holiday tomorrow' }}",
		"fallback_title_ar": "إجازة رسمية غدًا",
		"fallback_body_ar": "غدًا يوم عطلة رسمية.",
		"fallback_title_en": "Holiday tomorrow",
		"fallback_body_en": "Tomorrow is a scheduled holiday.",
		"route_template": "/home",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"employee.birthday": {
		"key": "employee.birthday",
		"category": "announcements",
		"notification_type": "announcement",
		"default_audience": "employee",
		"title_ar": "كل عام وأنت بخير",
		"body_ar": "عيد ميلاد سعيد {{ doc.employee_name or employee_name or '' }}! نتمنى لك عامًا سعيدًا.",
		"title_en": "Happy Birthday!",
		"body_en": "Wishing you a wonderful birthday{% if doc.employee_name or employee_name %}, {{ doc.employee_name or employee_name }}{% endif %}!",
		"fallback_title_ar": "كل عام وأنت بخير",
		"fallback_body_ar": "نتمنى لك عيد ميلاد سعيد.",
		"fallback_title_en": "Happy Birthday!",
		"fallback_body_en": "Wishing you a very happy birthday!",
		"route_template": "/notifications",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"employee.anniversary": {
		"key": "employee.anniversary",
		"category": "announcements",
		"notification_type": "announcement",
		"default_audience": "employee",
		"title_ar": "سنة جديدة معنا",
		"body_ar": "نحتفل اليوم بإتمامك {{ years or '' }} عامًا من العطاء معنا.",
		"title_en": "Work anniversary",
		"body_en": "Happy {{ years or '' }} year work anniversary with the team!",
		"fallback_title_ar": "سنة جديدة معنا",
		"fallback_body_ar": "كل عام وأنت جزء من نجاحنا.",
		"fallback_title_en": "Work anniversary",
		"fallback_body_en": "Thank you for another great year with us!",
		"route_template": "/notifications",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"employee.contract_ending": {
		"key": "employee.contract_ending",
		"category": "hr_alerts",
		"notification_type": "attendance_alert",
		"default_audience": "hr_roles",
		"title_ar": "عقد موظف ينتهي قريبًا",
		"body_ar": "{{ doc.employee_name or employee_name or 'موظف' }}{% if end_date %} · {{ fmt_date(end_date) }}{% endif %}",
		"title_en": "Employee contract ending soon",
		"body_en": "{{ doc.employee_name or employee_name or 'Employee' }}{% if end_date %} · {{ fmt_date(end_date) }}{% endif %}",
		"fallback_title_ar": "عقد موظف ينتهي قريبًا",
		"fallback_body_ar": "يرجى مراجعة عقود الموظفين القريبة من الانتهاء.",
		"fallback_title_en": "Employee contract ending soon",
		"fallback_body_en": "An employee contract is approaching its end date.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"employee.probation_ending": {
		"key": "employee.probation_ending",
		"category": "hr_alerts",
		"notification_type": "attendance_alert",
		"default_audience": "hr_roles",
		"title_ar": "فترة تجربة موظف تنتهي قريبًا",
		"body_ar": "{{ doc.employee_name or employee_name or 'موظف' }}{% if end_date %} · {{ fmt_date(end_date) }}{% endif %}",
		"title_en": "Employee probation ending soon",
		"body_en": "{{ doc.employee_name or employee_name or 'Employee' }}{% if end_date %} · {{ fmt_date(end_date) }}{% endif %}",
		"fallback_title_ar": "فترة تجربة موظف تنتهي قريبًا",
		"fallback_body_ar": "يرجى مراجعة تقييم فترة التجربة للموظف.",
		"fallback_title_en": "Employee probation ending soon",
		"fallback_body_en": "An employee probation period is ending soon.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"checkin.security_alert": {
		"key": "checkin.security_alert",
		"category": "hr_alerts",
		"notification_type": "attendance_alert",
		"default_audience": "hr_roles",
		"title_ar": "محاولات حضور مشبوهة",
		"body_ar": "{{ employee_name or doc.employee_name or 'موظف' }}{% if count %} ({{ count }} محاولات اليوم){% endif %}",
		"title_en": "Suspicious check-in attempts",
		"body_en": "{{ employee_name or doc.employee_name or 'Employee' }}{% if count %} ({{ count }} attempts today){% endif %}",
		"fallback_title_ar": "محاولات حضور مشبوهة",
		"fallback_body_ar": "تم رصد عدة محاولات حضور مرفوضة اليوم.",
		"fallback_title_en": "Suspicious check-in attempts",
		"fallback_body_en": "Multiple rejected check-in attempts detected today.",
		"route_template": "/notification/{{ nid or '' }}",
		"importance": "high",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"leave.balance_allocated": {
		"key": "leave.balance_allocated",
		"category": "requests",
		"notification_type": "system",
		"default_audience": "employee",
		"title_ar": "تمت إضافة رصيد إجازات",
		"body_ar": "{{ doc.leave_type or 'رصيد إجازات' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% endif %}",
		"title_en": "Leave balance allocated",
		"body_en": "{{ doc.leave_type or 'Leave balance' }}{% if doc.from_date %} · {{ fmt_date(doc.from_date) }}{% endif %}",
		"fallback_title_ar": "تمت إضافة رصيد إجازات",
		"fallback_body_ar": "تم تحديث رصيد إجازاتك.",
		"fallback_title_en": "Leave balance allocated",
		"fallback_body_en": "Your leave balance has been updated.",
		"route_template": "/leave",
		"importance": "default",
		"ttl_seconds": _TTL_DEFAULT,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": False,
	},
	"mission.assigned": {
		"key": "mission.assigned",
		"category": "missions",
		"notification_type": "system",
		"default_audience": "employee",
		"title_ar": "تم تعيين مأمورية جديدة",
		"body_ar": "{{ doc.title or doc.name or 'مأمورية' }}{% if doc.mission_date %} · {{ fmt_date(doc.mission_date) }}{% endif %}",
		"title_en": "New mission assigned",
		"body_en": "{{ doc.title or doc.name or 'Mission' }}{% if doc.mission_date %} · {{ fmt_date(doc.mission_date) }}{% endif %}",
		"fallback_title_ar": "تم تعيين مأمورية جديدة",
		"fallback_body_ar": "تم إسناد مأمورية عمل جديدة إليك.",
		"fallback_title_en": "New mission assigned",
		"fallback_body_en": "A new mission was assigned to you.",
		"route_template": "{% if doc.name %}/missions/{{ doc.name }}{% else %}/missions{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": False,
	},
	"mission.approved": {
		"key": "mission.approved",
		"category": "missions",
		"notification_type": "approval_requested",
		"default_audience": "employee",
		"title_ar": "تم اعتماد المأمورية",
		"body_ar": "{{ doc.title or doc.name or 'مأمورية' }}{% if doc.mission_date %} · {{ fmt_date(doc.mission_date) }}{% endif %}",
		"title_en": "Mission approved",
		"body_en": "{{ doc.title or doc.name or 'Mission' }}{% if doc.mission_date %} · {{ fmt_date(doc.mission_date) }}{% endif %}",
		"fallback_title_ar": "تم اعتماد المأمورية",
		"fallback_body_ar": "تمت الموافقة على طلب المأمورية الخاص بك.",
		"fallback_title_en": "Mission approved",
		"fallback_body_en": "Your mission request was approved.",
		"route_template": "{% if doc.name %}/missions/{{ doc.name }}{% else %}/missions{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": False,
	},
	"mission.rejected": {
		"key": "mission.rejected",
		"category": "missions",
		"notification_type": "system",
		"default_audience": "employee",
		"title_ar": "تم رفض المأمورية",
		"body_ar": "{{ doc.title or doc.name or 'مأمورية' }}{% if doc.rejection_reason %} · {{ doc.rejection_reason }}{% endif %}",
		"title_en": "Mission rejected",
		"body_en": "{{ doc.title or doc.name or 'Mission' }}{% if doc.rejection_reason %} · {{ doc.rejection_reason }}{% endif %}",
		"fallback_title_ar": "تم رفض المأمورية",
		"fallback_body_ar": "لم يتم اعتماد طلب المأمورية.",
		"fallback_title_en": "Mission rejected",
		"fallback_body_en": "Your mission request was rejected.",
		"route_template": "{% if doc.name %}/missions/{{ doc.name }}{% else %}/missions{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": False,
	},
	"mission.starts_soon": {
		"key": "mission.starts_soon",
		"category": "missions",
		"notification_type": "attendance_reminder",
		"default_audience": "employee",
		"title_ar": "موعد المأمورية اقترب",
		"body_ar": "{{ doc.title or doc.name or 'مأمورية' }}{% if doc.from_time %} · {{ doc.from_time }}{% endif %}",
		"title_en": "Mission starting soon",
		"body_en": "{{ doc.title or doc.name or 'Mission' }}{% if doc.from_time %} · {{ doc.from_time }}{% endif %}",
		"fallback_title_ar": "موعد المأمورية اقترب",
		"fallback_body_ar": "تبدأ مأموريتك قريبًا.",
		"fallback_title_en": "Mission starting soon",
		"fallback_body_en": "Your scheduled mission is starting soon.",
		"route_template": "{% if doc.name %}/missions/{{ doc.name }}{% else %}/missions{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_REMINDER,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": True,
	},
	"mission.expense_decided": {
		"key": "mission.expense_decided",
		"category": "missions",
		"notification_type": "system",
		"default_audience": "employee",
		"title_ar": "تم تحديث مصروفات المأمورية",
		"body_ar": "{{ doc.title or doc.name or 'مأمورية' }}{% if state %} · {{ state }}{% endif %}",
		"title_en": "Mission expense updated",
		"body_en": "{{ doc.title or doc.name or 'Mission' }}{% if state %} · {{ state }}{% endif %}",
		"fallback_title_ar": "تم تحديث مصروفات المأمورية",
		"fallback_body_ar": "تغيرت حالة مصروفات المأمورية.",
		"fallback_title_en": "Mission expense updated",
		"fallback_body_en": "Your mission expense status was updated.",
		"route_template": "{% if doc.name %}/missions/{{ doc.name }}{% else %}/missions{% endif %}",
		"importance": "high",
		"ttl_seconds": _TTL_APPROVAL,
		"send_push": True,
		"in_app_only": False,
		"tier": "P2",
		"default_enabled": False,
		"allow_actor": False,
	},
}

def _doc_to_dict(doc: Any) -> dict[str, Any]:
	if doc is None:
		return {}
	if isinstance(doc, dict):
		return dict(doc)
	if hasattr(doc, "as_dict"):
		try:
			return doc.as_dict()
		except Exception:
			pass
	data = {}
	for attr in (
		"name",
		"doctype",
		"employee",
		"employee_name",
		"status",
		"leave_type",
		"from_date",
		"to_date",
		"start_date",
		"shift_type",
		"title",
		"mission_date",
		"from_time",
		"rejection_reason",
		"reference_doctype",
		"reference_name",
	):
		if hasattr(doc, attr):
			data[attr] = getattr(doc, attr)
	return data


def _build_render_ctx(doc: Any = None, context: dict[str, Any] | None = None, *, nid: str | None = None) -> dict[str, Any]:
	doc_dict = _doc_to_dict(doc)
	ctx: dict[str, Any] = {
		"doc": doc_dict,
		"fmt_date": fmt_date,
		"doctype_label": doctype_label,
		"nid": nid or "",
		"doc_name": doc_dict.get("name", ""),
	}
	status = str(doc_dict.get("status") or "")
	if status:
		ctx.setdefault("status_title_ar", _LEAVE_STATUS_AR.get(status, ""))
		ctx.setdefault("status_title_en", _LEAVE_STATUS_EN.get(status, ""))
	if context:
		ctx.update(context)
	return ctx


def _eval_expr_offline(expr: str, ctx: dict[str, Any]) -> Any:
	"""Evaluate safe fallback expressions (`or`, literals, attr/key lookups, fmt_date/doctype_label) without jinja2."""
	for alt in expr.split(" or "):
		part = alt.strip()
		if not part:
			continue
		if (part.startswith("'") and part.endswith("'")) or (part.startswith('"') and part.endswith('"')):
			return part[1:-1]
		if part.startswith("fmt_date(") and part.endswith(")"):
			val = _eval_expr_offline(part[9:-1], ctx)
			res = fmt_date(val)
			if res:
				return res
			continue
		if part.startswith("doctype_label(") and part.endswith(")"):
			inner = [p.strip() for p in part[14:-1].split(",")]
			dt_val = _eval_expr_offline(inner[0], ctx)
			lang_val = _eval_expr_offline(inner[1], ctx) if len(inner) > 1 else "en"
			res = doctype_label(dt_val, str(lang_val or "en"))
			if res:
				return res
			continue
		cur: Any = ctx
		ok = True
		for seg in part.split("."):
			if isinstance(cur, dict) and seg in cur:
				cur = cur[seg]
			elif hasattr(cur, seg):
				cur = getattr(cur, seg)
			else:
				ok = False
				break
		if ok and cur not in (None, ""):
			return cur
	return ""


def _render_offline(template_str: str, ctx: dict[str, Any]) -> str:
	# Strip {% ... %} blocks gently (keep body when simple if-blocks match, else drop tags cleanly)
	cleaned = re.sub(r"\{%\s*if\s+([^%]+?)\s*%\}(.*?)(?:\{%\s*else\s*%\}(.*?))?\{%\s*endif\s*%\}",
		lambda m: m.group(2) if _eval_expr_offline(m.group(1), ctx) else (m.group(3) or ""),
		template_str,
		flags=re.DOTALL,
	)
	cleaned = re.sub(r"\{%.*?%\}", "", cleaned, flags=re.DOTALL)
	return re.sub(r"\{\{\s*(.*?)\s*\}\}", lambda m: str(_eval_expr_offline(m.group(1), ctx) or ""), cleaned)


def _safe_render(template_str: str, ctx: dict[str, Any], fallback: str) -> str:
	if not template_str:
		return fallback
	try:
		if _JINJA_ENV is not None:
			rendered = _JINJA_ENV.from_string(template_str).render(**ctx)
		else:
			rendered = _render_offline(template_str, ctx)
		rendered = " ".join(str(rendered).split()).strip()
		return rendered or fallback
	except Exception:
		return fallback


def render_event_text(
	event_key: str,
	doc: Any = None,
	context: dict[str, Any] | None = None,
	override: dict[str, Any] | None = None,
	*,
	nid: str | None = None,
) -> dict[str, str]:
	"""Render AR and EN title & body safely; missing variables never raise."""
	spec = EVENTS.get(event_key)
	if not spec:
		return {
			"title_ar": "إشعار جديد",
			"body_ar": "لديك إشعار جديد.",
			"title_en": "Notification",
			"body_en": "You have a new notification.",
		}

	ctx = _build_render_ctx(doc, context, nid=nid)
	ov = override or {}

	t_ar = (ov.get("title_ar") or "").strip() or spec["title_ar"]
	b_ar = (ov.get("body_ar") or "").strip() or spec["body_ar"]
	t_en = (ov.get("title_en") or "").strip() or spec["title_en"]
	b_en = (ov.get("body_en") or "").strip() or spec["body_en"]

	return {
		"title_ar": _safe_render(t_ar, ctx, spec["fallback_title_ar"])[:255],
		"body_ar": _safe_render(b_ar, ctx, spec["fallback_body_ar"])[:1000],
		"title_en": _safe_render(t_en, ctx, spec["fallback_title_en"])[:255],
		"body_en": _safe_render(b_en, ctx, spec["fallback_body_en"])[:1000],
	}


def resolve_event_route(
	event_key: str,
	doc: Any = None,
	context: dict[str, Any] | None = None,
	*,
	notification_id: str | None = None,
) -> str:
	"""Render route template aligned with Flutter NotificationRouter allowlist."""
	spec = EVENTS.get(event_key)
	if not spec:
		return f"/notification/{notification_id}" if notification_id else "/notifications"

	ctx = _build_render_ctx(doc, context, nid=notification_id)
	raw_route = _safe_render(spec.get("route_template", "/notifications"), ctx, "/notifications")
	if not raw_route:
		return f"/notification/{notification_id}" if notification_id else "/notifications"
	if not raw_route.startswith("/"):
		raw_route = "/" + raw_route
	if raw_route.endswith("/") and len(raw_route) > 1:
		raw_route = raw_route.rstrip("/")
	if raw_route == "/notification":
		return f"/notification/{notification_id}" if notification_id else "/notifications"
	return raw_route[:500]
