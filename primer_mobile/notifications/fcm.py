"""FCM HTTP v1 sender — credentials never leave this module."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import frappe
import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

# FCM HTTP v1 endpoint template
_FCM_URL = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
# OAuth2 scope required for FCM HTTP v1
_FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
# Max FCM data value length (must be string)
_MAX_DATA_VALUE_LEN = 1024
# Cache Firebase OAuth2 bearer token for 50 minutes (tokens are valid for 60 minutes)
_OAUTH_TOKEN_TTL_SECONDS = 3000

_SESSION_LOCK = threading.Lock()
_HTTP_SESSION: requests.Session | None = None
_MEM_TOKEN_LOCK = threading.Lock()
_MEM_TOKEN: dict[str, tuple[str, float]] = {}


def _get_http_session() -> requests.Session:
	global _HTTP_SESSION
	if _HTTP_SESSION is None:
		with _SESSION_LOCK:
			if _HTTP_SESSION is None:
				session = requests.Session()
				adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
				session.mount("https://", adapter)
				_HTTP_SESSION = session
	return _HTTP_SESSION


class FCMError(Exception):
	"""Raised when FCM rejects the request in a non-retryable way."""

	def __init__(self, code: str, message: str, *, retryable: bool = False, retry_after_seconds: int | None = None):
		self.code = code
		self.retryable = retryable
		self.retry_after_seconds = retry_after_seconds
		super().__init__(message)


class InvalidTokenError(FCMError):
	"""FCM token is no longer valid — deactivate it."""

	def __init__(self):
		super().__init__("INVALID_REGISTRATION", "FCM token is no longer valid.", retryable=False)


def send_data_message(
	fcm_token: str,
	data: dict[str, str],
	*,
	high_priority: bool = False,
	collapse_key: str | None = None,
	ttl_seconds: int | None = None,
) -> str:
	"""Send a data-only FCM message. Returns the FCM message ID.

	All payload values must be strings. This function enforces that.
	Credentials are read server-side and never logged or returned.
	"""
	settings = frappe.get_cached_doc("Primers Mobile Settings")
	if not settings.firebase_project_id:
		raise FCMError("CONFIG_MISSING", "Firebase project ID is not configured.", retryable=False)

	project_id = settings.firebase_project_id.strip()
	url = _FCM_URL.format(project_id=project_id)

	# Sanitize: ensure all values are strings, truncate
	safe_data = {str(k): str(v)[:_MAX_DATA_VALUE_LEN] for k, v in (data or {}).items()}

	android_cfg: dict[str, Any] = {
		"priority": "high" if high_priority else "normal",
	}
	if collapse_key:
		android_cfg["collapse_key"] = str(collapse_key)[:64]
	if ttl_seconds and int(ttl_seconds) > 0:
		android_cfg["ttl"] = f"{int(ttl_seconds)}s"

	body = {
		"message": {
			"token": fcm_token,
			"data": safe_data,
			"android": android_cfg,
		}
	}

	transport_mode = (getattr(settings, "fcm_transport", None) or "DIRECT").upper()
	if transport_mode == "DIRECT":
		return _send_direct(url, body, settings, project_id)
	elif transport_mode == "RELAY":
		return _send_relay(url, body, settings)
	else:
		raise FCMError("CONFIG_MISSING", f"Unknown FCM transport: {transport_mode}", retryable=False)


def _get_oauth_token(settings, project_id: str) -> str:
	"""Return a cached Firebase OAuth2 access token (50-min TTL)."""
	cache_key = f"pm:fcm:oauth_token:{project_id}"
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

	sa_json_raw = settings.get_password("firebase_service_account")
	if not sa_json_raw:
		raise FCMError(
			"CONFIG_MISSING",
			"Firebase service account credentials are not configured.",
			retryable=False,
		)
	try:
		sa_info = json.loads(sa_json_raw)
	except (json.JSONDecodeError, TypeError):
		raise FCMError("CONFIG_INVALID", "Firebase service account JSON is malformed.", retryable=False)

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

	with _MEM_TOKEN_LOCK:
		_MEM_TOKEN[project_id] = (token, now_ts + _OAUTH_TOKEN_TTL_SECONDS)
	try:
		frappe.cache.set_value(cache_key, token, expires_in_sec=_OAUTH_TOKEN_TTL_SECONDS)
	except Exception:
		pass
	return token


def _send_direct(url: str, body: dict[str, Any], settings, project_id: str | None = None) -> str:
	"""Send via FCM HTTP v1 using pooled HTTPS keep-alive and cached OAuth2 tokens."""
	proj = project_id or (getattr(settings, "firebase_project_id", "") or "").strip()
	bearer = _get_oauth_token(settings, proj)

	session = _get_http_session()
	resp = session.post(
		url,
		json=body,
		headers={
			"Authorization": f"Bearer {bearer}",
			"Content-Type": "application/json; charset=UTF-8",
		},
		timeout=10,
	)
	if resp.status_code == 200:
		try:
			return resp.json().get("name", "")
		except Exception:
			return ""
	return _handle_requests_error(resp)


def _send_relay(url: str, body: dict[str, Any], settings) -> str:
	"""Relay transport — not yet fully implemented; stub for future use."""
	raise FCMError("RELAY_NOT_CONFIGURED", "FCM relay transport is not yet implemented.", retryable=False)


def _handle_requests_error(resp: requests.Response) -> str:
	"""Parse FCM HTTP error responses and raise the appropriate FCMError."""
	try:
		resp_body = resp.json()
	except Exception:
		resp_body = {}

	status_code = resp.status_code
	error_obj = resp_body.get("error", {}) if isinstance(resp_body, dict) else {}
	fcm_error_code = ""

	for detail in error_obj.get("details", []):
		if detail.get("@type") == "type.googleapis.com/google.firebase.fcm.v1.FcmError":
			fcm_error_code = detail.get("errorCode", "")
			break

	if fcm_error_code in ("UNREGISTERED", "INVALID_ARGUMENT") or status_code == 404:
		raise InvalidTokenError()

	if status_code in (429, 500, 503):
		retry_after = None
		raw_ra = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
		if raw_ra and str(raw_ra).isdigit():
			retry_after = int(raw_ra)
		raise FCMError(
			f"FCM_{status_code}",
			f"FCM transient error (HTTP {status_code})",
			retryable=True,
			retry_after_seconds=retry_after,
		)

	raise FCMError(
		fcm_error_code or f"FCM_HTTP_{status_code}",
		f"FCM rejected the request (HTTP {status_code}): {error_obj.get('message', '')}",
		retryable=False,
	)
