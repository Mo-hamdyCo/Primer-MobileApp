"""FCM HTTP v1 sender — hardened hybrid payloads, OAuth2 caching, and error classification."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from typing import Any

import frappe
from frappe import _
import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

_FCM_URL = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
_FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_MAX_DATA_VALUE_LEN = 1000
_MAX_MESSAGE_BYTES = 4096
# Tokens are valid 60 min; cache for 50 min (10 min buffer, >= 5 min before expiry).
_OAUTH_TOKEN_TTL_SECONDS = 3000

_SESSION_LOCK = threading.Lock()
_HTTP_SESSION: requests.Session | None = None
_MEM_TOKEN_LOCK = threading.Lock()
_MEM_TOKEN: dict[str, tuple[str, float]] = {}

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

_HUMAN_ERROR_MESSAGES: dict[str, str] = {
	"CONFIG_MISSING": "Firebase Project ID or Service Account JSON is not configured in Primers Mobile Settings.",
	"CONFIG_INVALID": "Firebase Service Account JSON is invalid or malformed.",
	"UNREGISTERED": "The device push token expired or was uninstalled (UNREGISTERED).",
	"INVALID_ARGUMENT_TOKEN": "The device FCM token format is invalid for this Firebase project.",
	"INVALID_ARGUMENT": "FCM rejected the notification payload format.",
	"SENDER_ID_MISMATCH": "Firebase project does not match the service account or app registration (SENDER_ID_MISMATCH).",
	"PERMISSION_DENIED": "Firebase Cloud Messaging API (V1) is disabled or the service account lacks permissions (PERMISSION_DENIED).",
	"UNAUTHENTICATED": "Firebase OAuth2 authentication failed (UNAUTHENTICATED). Check service account key and server clock.",
	"QUOTA_EXCEEDED": "FCM messaging quota exceeded temporarily (QUOTA_EXCEEDED).",
	"UNAVAILABLE": "FCM service is temporarily unavailable (503).",
	"INTERNAL": "FCM encountered a transient internal error (500).",
}


def readable_fcm_error(code: str | None, fallback_detail: str = "") -> str:
	if not code:
		return fallback_detail or ""
	base = _HUMAN_ERROR_MESSAGES.get(code)
	if base:
		return base
	return fallback_detail or code


def _get_http_session() -> requests.Session:
	global _HTTP_SESSION
	if _HTTP_SESSION is None:
		with _SESSION_LOCK:
			if _HTTP_SESSION is None:
				session = requests.Session()
				adapter = HTTPAdapter(pool_connections=20, pool_maxsize=32)
				session.mount("https://", adapter)
				_HTTP_SESSION = session
	return _HTTP_SESSION


class FCMError(Exception):
	"""Raised when FCM rejects or fails to deliver a request."""

	def __init__(
		self,
		code: str,
		message: str,
		*,
		retryable: bool = False,
		retry_after_seconds: int | None = None,
	):
		self.code = code
		self.retryable = retryable
		self.retry_after_seconds = retry_after_seconds
		super().__init__(message)


class InvalidTokenError(FCMError):
	"""FCM token is no longer valid — deactivate/delete it from the device."""

	def __init__(self, code: str = "UNREGISTERED", message: str = "FCM token is no longer valid."):
		super().__init__(code, message, retryable=False)


class ConfigFCMError(FCMError):
	"""Configuration/permission mismatch (SENDER_ID_MISMATCH / PERMISSION_DENIED)."""

	def __init__(self, code: str, message: str):
		super().__init__(code, message, retryable=False)


def _normalize_color(color: str | None) -> str:
	if color and _HEX_COLOR_RE.match(color.strip()):
		return color.strip().upper()
	return "#00BFFF"


def _clamp_ttl(ttl_seconds: int | None) -> int:
	ttl = int(ttl_seconds or 86400)
	return max(60, min(ttl, 2419200))


def build_data_payload(
	*,
	nid: str = "",
	event: str = "",
	cat: str = "",
	route: str = "",
	ref_dt: str = "",
	ref_dn: str = "",
	ts: str = "",
	extra: dict[str, Any] | None = None,
) -> dict[str, str]:
	"""Build sanitized string-only FCM data payload (< 4096 bytes)."""
	payload: dict[str, str] = {
		"v": "1",
		"nid": str(nid or "")[:120],
		"event": str(event or "")[:120],
		"cat": str(cat or "")[:80],
		"route": str(route or "/notifications")[:500],
		"ref_dt": str(ref_dt or "")[:140],
		"ref_dn": str(ref_dn or "")[:140],
		"ts": str(ts or "")[:64],
	}
	if extra:
		for k, v in extra.items():
			if k in payload or v is None:
				continue
			payload[str(k)[:64]] = str(v)[:_MAX_DATA_VALUE_LEN]
	return payload


def build_android_block(
	*,
	category_key: str = "default",
	ref_doctype: str | None = None,
	ref_name: str | None = None,
	tag: str | None = None,
	high_priority: bool = True,
	ttl_seconds: int | None = 86400,
	accent_color: str | None = None,
	silent: bool = False,
) -> dict[str, Any]:
	"""Single builder for FCM AndroidConfig (no per-doc collapse_key, no android_v2)."""
	android: dict[str, Any] = {
		"priority": "HIGH" if (high_priority and not silent) else "NORMAL",
		"ttl": f"{_clamp_ttl(ttl_seconds)}s",
	}
	if not silent:
		notif_block: dict[str, Any] = {
			"channel_id": f"primers_{category_key or 'default'}",
			"icon": "ic_notification",
			"color": _normalize_color(accent_color),
			"sound": "default",
		}
		resolved_tag = tag
		if not resolved_tag and ref_doctype and ref_name:
			resolved_tag = hashlib.sha1(f"{ref_doctype}:{ref_name}".encode()).hexdigest()[:16]
		if resolved_tag:
			notif_block["tag"] = str(resolved_tag)[:64]
		android["notification"] = notif_block
	return android


def build_fcm_message(
	fcm_token: str,
	*,
	title: str = "",
	body: str = "",
	data: dict[str, Any] | None = None,
	category_key: str = "default",
	ref_doctype: str | None = None,
	ref_name: str | None = None,
	tag: str | None = None,
	high_priority: bool = True,
	ttl_seconds: int | None = 86400,
	accent_color: str | None = None,
	silent: bool = False,
	validate_only: bool = False,
) -> dict[str, Any]:
	"""Assemble FCM HTTP v1 message body and enforce total payload < 4096 bytes."""
	safe_data = {str(k): str(v)[:_MAX_DATA_VALUE_LEN] for k, v in (data or {}).items() if v is not None}
	android_cfg = build_android_block(
		category_key=category_key,
		ref_doctype=ref_doctype,
		ref_name=ref_name,
		tag=tag,
		high_priority=high_priority,
		ttl_seconds=ttl_seconds,
		accent_color=accent_color,
		silent=silent,
	)

	message: dict[str, Any] = {
		"token": fcm_token,
		"data": safe_data,
		"android": android_cfg,
	}
	if not silent:
		message["notification"] = {
			"title": str(title or "Primers Mobile")[:200],
			"body": str(body or "")[:600],
		}

	envelope: dict[str, Any] = {"message": message}
	if validate_only:
		envelope["validate_only"] = True

	_enforce_payload_budget(envelope)
	return envelope


def _enforce_payload_budget(envelope: dict[str, Any]) -> None:
	"""Ensure serialized FCM message stays strictly below 4096 bytes."""
	msg = envelope.get("message", {})
	encoded_len = lambda: len(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
	if encoded_len() < _MAX_MESSAGE_BYTES:
		return

	# First trim visible notification body cleanly
	notif = msg.get("notification")
	if isinstance(notif, dict) and notif.get("body"):
		while encoded_len() >= _MAX_MESSAGE_BYTES and len(notif["body"]) > 40:
			notif["body"] = notif["body"][: len(notif["body"]) // 2] + "…"

	# Next trim optional large data fields while keeping core keys intact
	data = msg.get("data")
	if isinstance(data, dict) and encoded_len() >= _MAX_MESSAGE_BYTES:
		core = {"v", "nid", "event", "cat", "route", "ref_dt", "ref_dn", "ts"}
		for k in list(data.keys()):
			if k not in core:
				data.pop(k, None)
				if encoded_len() < _MAX_MESSAGE_BYTES:
					return
		if len(data.get("route", "")) > 120:
			data["route"] = "/notifications"
		if isinstance(notif, dict) and len(notif.get("body", "")) > 0 and encoded_len() >= _MAX_MESSAGE_BYTES:
			notif["body"] = notif["body"][:80]


def send_hybrid_message(
	fcm_token: str,
	*,
	title: str,
	body: str,
	data: dict[str, Any],
	category_key: str = "default",
	ref_doctype: str | None = None,
	ref_name: str | None = None,
	tag: str | None = None,
	high_priority: bool = True,
	ttl_seconds: int | None = 86400,
	accent_color: str | None = None,
	silent: bool = False,
	validate_only: bool = False,
	timeout: int = 10,
) -> str:
	"""Send a hybrid (notification + data) or silent FCM HTTP v1 message."""
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	if not getattr(settings, "firebase_project_id", None):
		raise FCMError("CONFIG_MISSING", _HUMAN_ERROR_MESSAGES["CONFIG_MISSING"], retryable=False)

	project_id = settings.firebase_project_id.strip()
	url = _FCM_URL.format(project_id=project_id)
	resolved_color = accent_color or getattr(settings, "accent_color", None) or "#00BFFF"

	envelope = build_fcm_message(
		fcm_token,
		title=title,
		body=body,
		data=data,
		category_key=category_key,
		ref_doctype=ref_doctype,
		ref_name=ref_name,
		tag=tag,
		high_priority=high_priority,
		ttl_seconds=ttl_seconds,
		accent_color=resolved_color,
		silent=silent,
		validate_only=validate_only,
	)

	transport_mode = (getattr(settings, "fcm_transport", None) or "DIRECT").upper()
	if transport_mode == "DIRECT":
		return _send_direct(url, envelope, settings, project_id, timeout=timeout)
	if transport_mode == "RELAY":
		return _send_relay(url, envelope, settings)
	raise FCMError("CONFIG_MISSING", f"Unknown FCM transport: {transport_mode}", retryable=False)


def send_data_message(
	fcm_token: str,
	data: dict[str, str],
	*,
	high_priority: bool = False,
	collapse_key: str | None = None,
	ttl_seconds: int | None = None,
	timeout: int = 10,
) -> str:
	"""Backwards-compatible helper for silent data-only messages."""
	return send_hybrid_message(
		fcm_token,
		title="",
		body="",
		data=data,
		category_key="default",
		high_priority=high_priority,
		ttl_seconds=ttl_seconds,
		silent=True,
		timeout=timeout,
	)


def _oauth_cache_key(project_id: str) -> str:
	return f"pm:fcm:oauth_token:{project_id}"


def invalidate_oauth_token(project_id: str) -> None:
	with _MEM_TOKEN_LOCK:
		_MEM_TOKEN.pop(project_id, None)
	try:
		frappe.cache.delete_value(_oauth_cache_key(project_id))
	except Exception:
		pass


def _get_oauth_token(settings, project_id: str, *, force_refresh: bool = False) -> str:
	"""Return a cached Firebase OAuth2 access token (~50-min TTL)."""
	cache_key = _oauth_cache_key(project_id)
	if not force_refresh:
		try:
			cached = frappe.cache.get_value(cache_key)
			if isinstance(cached, str) and cached:
				return cached
		except Exception:
			pass

		now_ts = time.time()
		with _MEM_TOKEN_LOCK:
			mem_entry = _MEM_TOKEN.get(project_id)
			if mem_entry and mem_entry[1] > now_ts:
				return mem_entry[0]

	import google.auth.transport.requests
	import google.oauth2.service_account

	sa_json_raw = settings.get_password("firebase_service_account", raise_exception=False)
	if not sa_json_raw:
		raise FCMError("CONFIG_MISSING", _HUMAN_ERROR_MESSAGES["CONFIG_MISSING"], retryable=False)
	try:
		sa_info = json.loads(sa_json_raw)
	except (json.JSONDecodeError, TypeError):
		raise FCMError("CONFIG_INVALID", _HUMAN_ERROR_MESSAGES["CONFIG_INVALID"], retryable=False)

	try:
		credentials = google.oauth2.service_account.Credentials.from_service_account_info(
			sa_info, scopes=[_FCM_SCOPE]
		)
	except Exception:
		raise FCMError("CONFIG_INVALID", "Failed to load Firebase service account.", retryable=False)

	auth_req = google.auth.transport.requests.Request()
	credentials.refresh(auth_req)
	token = credentials.token or ""
	if not token:
		raise FCMError("CONFIG_INVALID", "Failed to acquire Firebase OAuth2 token.", retryable=True)

	ttl_sec = _OAUTH_TOKEN_TTL_SECONDS
	if getattr(credentials, "expiry", None):
		try:
			remaining = credentials.expiry.timestamp() - time.time() - 300
			if remaining > 60:
				ttl_sec = int(remaining)
		except Exception:
			pass

	with _MEM_TOKEN_LOCK:
		_MEM_TOKEN[project_id] = (token, time.time() + ttl_sec)
	try:
		frappe.cache.set_value(cache_key, token, expires_in_sec=ttl_sec)
	except Exception:
		pass
	return token


def _send_direct(url: str, body: dict[str, Any], settings, project_id: str | None = None, *, timeout: int = 10) -> str:
	"""Send via FCM HTTP v1 using pooled HTTPS keep-alive and cached OAuth2 tokens."""
	proj = project_id or (getattr(settings, "firebase_project_id", "") or "").strip()
	session = _get_http_session()

	for attempt in (1, 2):
		bearer = _get_oauth_token(settings, proj, force_refresh=(attempt == 2))
		resp = session.post(
			url,
			json=body,
			headers={
				"Authorization": f"Bearer {bearer}",
				"Content-Type": "application/json; charset=UTF-8",
			},
			timeout=timeout,
		)
		if resp.status_code == 200:
			try:
				return resp.json().get("name", "")
			except Exception:
				return ""
		if resp.status_code == 401 and attempt == 1:
			# F6: UNAUTHENTICATED (401) -> refresh OAuth token once and retry once
			invalidate_oauth_token(proj)
			continue
		return _handle_requests_error(resp)

	raise FCMError("UNAUTHENTICATED", _HUMAN_ERROR_MESSAGES["UNAUTHENTICATED"], retryable=False)


def _send_relay(url: str, body: dict[str, Any], settings) -> str:
	raise FCMError("RELAY_NOT_CONFIGURED", "FCM relay transport is not yet implemented.", retryable=False)


def _extract_fcm_error_info(resp: requests.Response) -> tuple[int, str, str, dict[str, Any]]:
	try:
		resp_body = resp.json()
	except Exception:
		resp_body = {}
	status_code = int(getattr(resp, "status_code", 500) or 500)
	error_obj = resp_body.get("error", {}) if isinstance(resp_body, dict) else {}
	err_msg = str(error_obj.get("message") or "")
	err_status = str(error_obj.get("status") or "")
	fcm_code = ""
	for detail in error_obj.get("details") or []:
		if isinstance(detail, dict) and detail.get("@type") == "type.googleapis.com/google.firebase.fcm.v1.FcmError":
			fcm_code = str(detail.get("errorCode") or "")
			break
	if not fcm_code and err_status in {
		"UNREGISTERED",
		"INVALID_ARGUMENT",
		"SENDER_ID_MISMATCH",
		"PERMISSION_DENIED",
		"UNAUTHENTICATED",
		"QUOTA_EXCEEDED",
		"UNAVAILABLE",
		"INTERNAL",
	}:
		fcm_code = err_status
	return status_code, fcm_code, err_msg, error_obj


def _is_token_invalid_argument(err_msg: str, error_obj: dict[str, Any]) -> bool:
	msg_l = err_msg.lower()
	if "registration token" in msg_l or "not a valid fcm" in msg_l or "message.token" in msg_l:
		return True
	for detail in error_obj.get("details") or []:
		if not isinstance(detail, dict):
			continue
		for fv in detail.get("fieldViolations") or []:
			if isinstance(fv, dict) and "token" in str(fv.get("field", "")).lower():
				return True
	return False


def _handle_requests_error(resp: requests.Response) -> str:
	"""Parse FCM HTTP v1 errors cleanly per F6 error table."""
	status_code, fcm_code, err_msg, error_obj = _extract_fcm_error_info(resp)

	if fcm_code == "UNREGISTERED" or status_code == 404:
		raise InvalidTokenError("UNREGISTERED", _HUMAN_ERROR_MESSAGES["UNREGISTERED"])

	if fcm_code == "INVALID_ARGUMENT" or status_code == 400:
		if _is_token_invalid_argument(err_msg, error_obj):
			raise InvalidTokenError("INVALID_ARGUMENT_TOKEN", _HUMAN_ERROR_MESSAGES["INVALID_ARGUMENT_TOKEN"])
		raise FCMError("INVALID_ARGUMENT", f"FCM payload rejected: {err_msg}", retryable=False)

	if fcm_code in ("SENDER_ID_MISMATCH", "PERMISSION_DENIED") or status_code == 403:
		code = fcm_code or "PERMISSION_DENIED"
		raise ConfigFCMError(code, readable_fcm_error(code, err_msg))

	if fcm_code == "UNAUTHENTICATED" or status_code == 401:
		raise FCMError("UNAUTHENTICATED", _HUMAN_ERROR_MESSAGES["UNAUTHENTICATED"], retryable=False)

	if fcm_code == "QUOTA_EXCEEDED" or status_code == 429:
		retry_after = 60
		raw_ra = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
		if raw_ra and str(raw_ra).strip().isdigit():
			retry_after = max(1, int(str(raw_ra).strip()))
		raise FCMError(
			"QUOTA_EXCEEDED",
			_HUMAN_ERROR_MESSAGES["QUOTA_EXCEEDED"],
			retryable=True,
			retry_after_seconds=retry_after,
		)

	if fcm_code in ("UNAVAILABLE", "INTERNAL") or status_code in (500, 503):
		code = fcm_code or ("UNAVAILABLE" if status_code == 503 else "INTERNAL")
		raise FCMError(code, readable_fcm_error(code, err_msg), retryable=True)

	raise FCMError(
		fcm_code or f"FCM_HTTP_{status_code}",
		f"FCM error (HTTP {status_code}): {err_msg}",
		retryable=False,
	)


def validate_fcm_credentials() -> dict[str, Any]:
	"""Validate service account parsing, project alignment, and OAuth2 token acquisition."""
	settings = frappe.get_single("Primers Mobile Settings")
	proj = (getattr(settings, "firebase_project_id", None) or "").strip()
	if not proj:
		return {"ok": False, "code": "CONFIG_MISSING", "message": _HUMAN_ERROR_MESSAGES["CONFIG_MISSING"]}

	sa_raw = settings.get_password("firebase_service_account", raise_exception=False)
	if not sa_raw:
		return {"ok": False, "code": "CONFIG_MISSING", "message": _HUMAN_ERROR_MESSAGES["CONFIG_MISSING"]}

	try:
		sa_info = json.loads(sa_raw)
	except (json.JSONDecodeError, TypeError):
		return {"ok": False, "code": "CONFIG_INVALID", "message": _HUMAN_ERROR_MESSAGES["CONFIG_INVALID"]}

	required = {"type", "project_id", "private_key", "client_email"}
	missing = required - set(sa_info.keys())
	if missing:
		return {
			"ok": False,
			"code": "CONFIG_INVALID",
			"message": f"Service Account JSON is missing fields: {', '.join(sorted(missing))}",
		}

	sa_proj = (sa_info.get("project_id") or "").strip()
	if sa_proj and sa_proj != proj:
		return {
			"ok": False,
			"code": "SENDER_ID_MISMATCH",
			"message": f"Firebase Project ID ({proj}) does not match Service Account project_id ({sa_proj}).",
		}

	try:
		invalidate_oauth_token(proj)
		token = _get_oauth_token(settings, proj, force_refresh=True)
		return {
			"ok": bool(token),
			"code": "OK",
			"project_id": proj,
			"client_email": sa_info.get("client_email"),
			"message": f"Firebase OAuth2 verified for project {proj} ({sa_info.get('client_email')}).",
		}
	except FCMError as exc:
		return {"ok": False, "code": exc.code, "message": str(exc)}
	except Exception as exc:
		return {"ok": False, "code": "CONFIG_INVALID", "message": f"Firebase validation failed: {exc}"}


_MAX_GOOGLE_SERVICES_BYTES = 512 * 1024  # 512 KB


def parse_google_services_json(
	raw: str | bytes | dict[str, Any],
	*,
	preferred_package: str = "com.primers.hr",
) -> dict[str, Any]:
	"""Extract client Firebase options from a Firebase google-services.json payload."""
	if isinstance(raw, dict):
		data = raw
	else:
		if isinstance(raw, bytes):
			try:
				text = raw.decode("utf-8-sig")
			except UnicodeDecodeError as exc:
				raise ValueError("Invalid google-services.json: file is not valid UTF-8 text.") from exc
		elif isinstance(raw, str):
			text = raw.lstrip("\ufeff")
		else:
			raise ValueError("Invalid google-services.json: unsupported content type.")
		try:
			data = json.loads(text)
		except (json.JSONDecodeError, TypeError) as exc:
			raise ValueError(f"Invalid google-services.json: malformed JSON ({exc}).") from exc

	if not isinstance(data, dict):
		raise ValueError("Invalid google-services.json: root JSON value must be an object.")

	if data.get("type") == "service_account" or ("private_key" in data and "client_email" in data):
		raise ValueError(
			"This file is a Firebase Service Account JSON, not google-services.json. "
			"Attach google-services.json here, and import the Service Account JSON into Firebase Service Account JSON."
		)

	project_info = data.get("project_info")
	if not isinstance(project_info, dict):
		raise ValueError("Invalid google-services.json: missing 'project_info' object.")

	project_id = str(project_info.get("project_id") or "").strip()
	sender_id = str(project_info.get("project_number") or "").strip()
	storage_bucket = str(project_info.get("storage_bucket") or "").strip()

	clients_raw = data.get("client")
	if not isinstance(clients_raw, list) or not clients_raw:
		raise ValueError("Invalid google-services.json: missing 'client' array.")

	candidates: list[dict[str, str]] = []
	for entry in clients_raw:
		if not isinstance(entry, dict):
			continue
		client_info = entry.get("client_info")
		client_info = client_info if isinstance(client_info, dict) else {}
		android_info = client_info.get("android_client_info")
		android_info = android_info if isinstance(android_info, dict) else {}

		app_id = str(client_info.get("mobilesdk_app_id") or "").strip()
		package_name = str(android_info.get("package_name") or "").strip()

		api_key = ""
		api_keys = entry.get("api_key")
		if isinstance(api_keys, list):
			for key_item in api_keys:
				if isinstance(key_item, dict):
					val = str(key_item.get("current_key") or "").strip()
					if val:
						api_key = val
						break

		candidates.append(
			{
				"package_name": package_name,
				"app_id": app_id,
				"api_key": api_key,
			}
		)

	if not candidates:
		raise ValueError("Invalid google-services.json: no valid client entries found.")

	preferred = (preferred_package or "").strip()
	selected = None
	if preferred:
		selected = next((c for c in candidates if c["package_name"] == preferred), None)
	if selected is None:
		selected = next((c for c in candidates if c["package_name"].startswith("com.primers.")), None)
	if selected is None:
		selected = next((c for c in candidates if c["app_id"] and c["api_key"]), None)
	if selected is None:
		selected = candidates[0]

	missing: list[str] = []
	if not project_id:
		missing.append("project_info.project_id")
	if not sender_id:
		missing.append("project_info.project_number")
	if not selected["app_id"]:
		missing.append("client[].client_info.mobilesdk_app_id")
	if not selected["api_key"]:
		missing.append("client[].api_key[].current_key")

	if missing:
		raise ValueError(f"google-services.json is missing required field(s): {', '.join(missing)}.")

	available_packages = [c["package_name"] for c in candidates if c["package_name"]]
	return {
		"firebase_project_id": project_id,
		"firebase_app_id": selected["app_id"],
		"firebase_sender_id": sender_id,
		"firebase_api_key": selected["api_key"],
		"package_name": selected["package_name"],
		"storage_bucket": storage_bucket,
		"available_packages": available_packages,
	}


def load_google_services_from_file_url(
	file_url: str,
	*,
	preferred_package: str = "com.primers.hr",
) -> dict[str, Any]:
	"""Safely load and parse a Frappe-attached google-services.json File record."""
	clean_url = (file_url or "").strip()
	if not clean_url:
		frappe.throw(_("Please attach a google-services.json file first."), frappe.ValidationError)

	if not (clean_url.startswith("/files/") or clean_url.startswith("/private/files/")) or ".." in clean_url:
		frappe.throw(
			_("Invalid google-services.json attachment URL. Please upload the JSON file directly."),
			frappe.ValidationError,
		)

	file_rows = frappe.get_all(
		"File",
		filters={"file_url": clean_url},
		fields=["name", "file_size", "attached_to_doctype"],
		order_by="creation desc",
		limit_page_length=5,
	)
	if not file_rows:
		frappe.throw(_("Attached google-services.json file was not found."), frappe.ValidationError)

	chosen = next(
		(r for r in file_rows if r.get("attached_to_doctype") == "Primers Mobile Settings"),
		file_rows[0],
	)
	if int(chosen.get("file_size") or 0) > _MAX_GOOGLE_SERVICES_BYTES:
		frappe.throw(_("Attached google-services.json file exceeds 512 KB limit."), frappe.ValidationError)

	file_doc = frappe.get_doc("File", chosen["name"])
	try:
		raw = file_doc.get_content()
	except Exception as exc:
		frappe.throw(
			_("Could not read attached google-services.json file: {0}").format(exc),
			frappe.ValidationError,
		)

	if isinstance(raw, bytes) and len(raw) > _MAX_GOOGLE_SERVICES_BYTES:
		frappe.throw(_("Attached google-services.json file exceeds 512 KB limit."), frappe.ValidationError)
	if isinstance(raw, str) and len(raw.encode("utf-8")) > _MAX_GOOGLE_SERVICES_BYTES:
		frappe.throw(_("Attached google-services.json file exceeds 512 KB limit."), frappe.ValidationError)

	try:
		return parse_google_services_json(raw, preferred_package=preferred_package)
	except ValueError as exc:
		frappe.throw(_(str(exc)), frappe.ValidationError)
