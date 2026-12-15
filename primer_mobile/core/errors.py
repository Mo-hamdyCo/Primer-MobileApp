"""Stable, safe errors used by the mobile RPC API."""

from __future__ import annotations

import frappe
from frappe import _

DOMAIN_MESSAGES = {
	# Auth & Session Catalog (3.2)
	"SERVICE_DISABLED": {
		"en": "Mobile access is currently disabled. Contact your administrator.",
		"ar": "تطبيق الجوال غير مفعّل حالياً. تواصل مع الإدارة.",
	},
	"MAINTENANCE": {
		"en": "The system is under maintenance. Please try again later.",
		"ar": "النظام قيد الصيانة حالياً. يرجى المحاولة لاحقاً.",
	},
	"UPDATE_REQUIRED": {
		"en": "A newer version of the app is required. Please update to continue.",
		"ar": "يلزم تحديث التطبيق إلى أحدث إصدار للمتابعة.",
	},
	"INVALID_CREDENTIALS": {
		"en": "Invalid username or password. Please try again.",
		"ar": "اسم المستخدم أو كلمة المرور غير صحيحة. يرجى المحاولة مرة أخرى.",
	},
	"TWO_FACTOR_REQUIRED": {
		"en": "Two-factor authentication is required to complete sign-in.",
		"ar": "يلزم إدخال رمز التحقق الثنائي لإتمام تسجيل الدخول.",
	},
	"USER_DISABLED": {
		"en": "Your user account is disabled. Contact HR or your administrator.",
		"ar": "حسابك معطّل. تواصل مع الموارد البشرية أو الإدارة.",
	},
	"NO_EMPLOYEE": {
		"en": "Your account is not linked to an active Employee. Contact HR.",
		"ar": "حسابك غير مربوط بموظف. تواصل مع الموارد البشرية.",
	},
	"NO_PROFILE": {
		"en": "Mobile access is not enabled for your account yet. Contact your administrator.",
		"ar": "لم يتم تفعيل التطبيق لحسابك بعد. تواصل مع الإدارة.",
	},
	"DEVICE_BLOCKED": {
		"en": "This device has been blocked by your administrator. Contact support.",
		"ar": "تم حظر هذا الجهاز من قِبل الإدارة. تواصل مع الدعم.",
	},
	"DEVICE_LIMIT_REACHED": {
		"en": "Maximum active devices reached ({active_devices}). Sign out from another device or contact your administrator.",
		"ar": "تم بلوغ الحد الأقصى للأجهزة النشطة ({active_devices}). سجّل الخروج من جهاز آخر أو تواصل مع الإدارة.",
	},
	"LOGIN_RATE_LIMITED": {
		"en": "Too many failed login attempts. Wait {retry_after_seconds} seconds and try again.",
		"ar": "عدد محاولات الدخول الخاطئة تجاوز الحد المسموح. انتظر {retry_after_seconds} ثانية ثم أعد المحاولة.",
	},
	"SESSION_REVOKED": {
		"en": "Your session has ended. Please sign in again.",
		"ar": "انتهت جلستك أو تم إيقافها. يرجى تسجيل الدخول من جديد.",
	},
	"REFRESH_INVALID": {
		"en": "Your session could not be renewed. Please sign in again.",
		"ar": "تعذّر تجديد الجلسة. يرجى تسجيل الدخول من جديد.",
	},
	"ACCESS_TOKEN_EXPIRED": {
		"en": "Access token has expired.",
		"ar": "انتهت صلاحية رمز الدخول المؤقت.",
	},
	# Check-in & General Catalog
	"OUTSIDE_GEOFENCE": {
		"en": "You are outside the allowed location ({distance_m}m away, allowed: {radius_m}m at {location_name}).",
		"ar": "أنت خارج النطاق الجغرافي المسموح (المسافة {distance_m}م، المسموح: {radius_m}م في {location_name}).",
	},
	"NO_VALID_LOCATION": {
		"en": "No valid location with coordinates is configured.",
		"ar": "لا توجد مواقع ذات إحداثيات صالحة ومحددة.",
	},
	"GPS_ACCURACY_TOO_LOW": {
		"en": "GPS accuracy is too low ({accuracy_m}m, max allowed: {max_accuracy_m}m).",
		"ar": "دقة الـ GPS ضعيفة ({accuracy_m}م، الحد الأقصى: {max_accuracy_m}م).",
	},
	"MOCK_LOCATION_REPORTED": {
		"en": "Mock location (fake GPS) is not allowed.",
		"ar": "استخدام موقع وهمي (Fake GPS) غير مسموح به.",
	},
	"CLOCK_SKEW_EXCEEDED": {
		"en": "Device clock differs from server time.",
		"ar": "توقيت الجهاز غير متطابق مع توقيت السيرفر.",
	},
	"REASON_REQUIRED": {
		"en": "A reason is required to check in.",
		"ar": "يلزم إدخال سبب تسجيل الحضور.",
	},
	"SELFIE_REQUIRED": {
		"en": "A selfie photo is required to check in.",
		"ar": "يلزم التقاط صورة شخصية (سيلفي) لتسجيل الحضور.",
	},
	"NO_CHECKIN_POLICY": {
		"en": "No check-in policy applies to this employee.",
		"ar": "لا توجد سياسة حضور مطبقة على هذا الموظف.",
	},
	"NO_ACTIVE_EMPLOYEE": {
		"en": "No active employee record linked to your user.",
		"ar": "حسابك غير مربوط بموظف. تواصل مع الموارد البشرية.",
	},
	"FEATURE_DISABLED": {
		"en": "This feature is not enabled for your access profile.",
		"ar": "هذه الميزة غير مفعلة لملفك الشخصي.",
	},
	"HRMS_CHECKIN_REJECTED": {
		"en": "HRMS rejected the check-in record.",
		"ar": "تم رفض تسجيل الحضور من نظام الموارد البشرية.",
	},
	"INVALID_COORDINATES": {
		"en": "Invalid coordinates or GPS accuracy received.",
		"ar": "إحداثيات جغرافية غير صالحة.",
	},
	"INVALID_DEVICE_ID": {
		"en": "A valid device identifier is required.",
		"ar": "معرّف الجهاز غير صالح.",
	},
	"INVALID_PLATFORM": {
		"en": "Unsupported mobile platform.",
		"ar": "نظام تشغيل الهاتف غير مدعوم.",
	},
	"INTERNAL_ERROR": {
		"en": "An internal server error occurred. Retry or share request ID with support.",
		"ar": "حدث خطأ داخلي في الخادم. أعد المحاولة أو أرسل رقم الطلب للدعم.",
	},
}


class StructuredMobileError(frappe.ValidationError):
	"""Domain exception carrying structured HTTP/JSON payload for API boundary."""

	def __init__(
		self,
		code: str,
		*,
		http_status_code: int = 400,
		details: dict | None = None,
		retry_after_seconds: int | None = None,
		message_override_ar: str | None = None,
		message_override_en: str | None = None,
	) -> None:
		self.code = code
		self.http_status_code = http_status_code
		self.details = details or {}
		self.retry_after_seconds = retry_after_seconds
		self.payload = make_error_response(
			code,
			details=self.details,
			http_status_code=http_status_code,
			retry_after_seconds=retry_after_seconds,
			message_override_ar=message_override_ar,
			message_override_en=message_override_en,
		)
		super().__init__(self.payload.get("message") or code)


def get_localized_message(code: str, details: dict | None = None, lang: str = "ar") -> str:
	entry = DOMAIN_MESSAGES.get(code, {})
	template = entry.get(lang) or entry.get("en") or code
	if details:
		try:
			safe_details = dict(details)
			if isinstance(safe_details.get("active_devices"), list):
				safe_details["active_devices"] = ", ".join(str(x) for x in safe_details["active_devices"])
			return template.format(**safe_details)
		except Exception:
			return template
	return template


def make_error_response(
	code: str,
	details: dict | None = None,
	http_status_code: int = 400,
	*,
	retry_after_seconds: int | None = None,
	message_override_ar: str | None = None,
	message_override_en: str | None = None,
) -> dict:
	header_lang = (frappe.get_request_header("Accept-Language") or "ar").split(",")[0].split("-")[0].lower()
	lang = header_lang if header_lang in {"ar", "en"} else "ar"
	msg_en = message_override_en or get_localized_message(code, details, "en")
	msg_ar = message_override_ar or get_localized_message(code, details, "ar")
	msg = msg_ar if lang == "ar" else msg_en
	request_id = frappe.generate_hash(length=12)
	frappe.local.response.http_status_code = http_status_code
	out: dict = {
		"ok": False,
		"code": code,
		"message": msg,
		"message_ar": msg_ar,
		"message_en": msg_en,
		"details": details or {},
		"request_id": request_id,
	}
	if retry_after_seconds is not None:
		out["retry_after_seconds"] = int(retry_after_seconds)
	return out


def raise_domain_error(
	code: str,
	*,
	http_status_code: int = 400,
	exc_cls: type[Exception] | None = None,
	details: dict | None = None,
	retry_after_seconds: int | None = None,
	message_override_ar: str | None = None,
	message_override_en: str | None = None,
) -> None:
	"""Throw appropriate Frappe exception while attaching structured error payload."""
	payload = make_error_response(
		code,
		details=details,
		http_status_code=http_status_code,
		retry_after_seconds=retry_after_seconds,
		message_override_ar=message_override_ar,
		message_override_en=message_override_en,
	)
	base_cls = exc_cls or frappe.ValidationError
	if base_cls is StructuredMobileError or (isinstance(base_cls, type) and issubclass(base_cls, StructuredMobileError)):
		bases: tuple[type[Exception], ...] = (base_cls,)
	elif base_cls is Exception:
		bases = (StructuredMobileError,)
	else:
		bases = (base_cls, StructuredMobileError)

	class _CodedError(*bases):  # type: ignore[valid-type, misc]
		pass

	err = _CodedError(payload["message"])
	err.code = code  # type: ignore[attr-defined]
	err.http_status_code = http_status_code  # type: ignore[attr-defined]
	err.details = details or {}  # type: ignore[attr-defined]
	err.retry_after_seconds = retry_after_seconds  # type: ignore[attr-defined]
	err.payload = payload  # type: ignore[attr-defined]
	raise err


def abort(code: str, message: str, *, http_status_code: int = 400, details: dict | None = None) -> None:
	frappe.local.response.http_status_code = http_status_code
	frappe.throw(_(message), exc=frappe.ValidationError, title=code)
