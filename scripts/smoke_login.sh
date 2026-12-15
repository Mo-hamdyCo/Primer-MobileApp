#!/usr/bin/env bash
# Auth smoke check: /api/method/login -> issue_session -> bootstrap
# Env vars:
#   PRIMERS_URL (required, e.g. https://primers.cloud)
#   PRIMERS_USER (required, e.g. hamdy@primer.com)
#   PRIMERS_PASS (required)
#   DEVICE_ID (optional, defaults to smoke-cli-device-1)
# Security: NEVER prints password, cookies, or tokens.

set -euo pipefail

: "${PRIMERS_URL:?Set PRIMERS_URL}"
: "${PRIMERS_USER:?Set PRIMERS_USER}"
: "${PRIMERS_PASS:?Set PRIMERS_PASS}"

python3 - <<'PY'
import hashlib
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

base_url = os.environ["PRIMERS_URL"].rstrip("/")
user = os.environ["PRIMERS_USER"]
pwd = os.environ["PRIMERS_PASS"]
device_id = os.environ.get("DEVICE_ID") or "smoke-cli-device-1"
dev_hash8 = hashlib.sha256(device_id.encode()).hexdigest()[:8]

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def call_json(step: str, method: str, path: str, body: dict | None = None, headers: dict | None = None):
    url = f"{base_url}{path}"
    data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
    req_headers = {"Accept": "application/json", "X-Device-Id": device_id}
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    status = 0
    raw = ""
    try:
        with opener.open(req, timeout=20) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        status = e.code
        raw = e.read().decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"[{step}] status=0 code=NETWORK_ERROR message={exc!s}")
        return status, {}

    try:
        parsed = json.loads(raw) if raw else {}
    except Exception:
        parsed = {"raw": raw[:200]}

    payload = parsed.get("message") if isinstance(parsed.get("message"), dict) else parsed
    code = payload.get("code") or ("OK" if 200 <= status < 300 else f"HTTP_{status}")
    msg = (
        payload.get("message_ar")
        or payload.get("message_en")
        or payload.get("message")
        or parsed.get("exc_type")
        or ("OK" if 200 <= status < 300 else "Request failed")
    )
    req_id = payload.get("request_id") or "-"
    if isinstance(msg, dict):
        msg = json.dumps({k: v for k, v in msg.items() if "token" not in str(k).lower()})
    print(f"[{step}] status={status} code={code} request_id={req_id} message={msg}")
    return status, payload


print(f"Smoke auth target={base_url} user={user} device_hash={dev_hash8}")

# Step 1: Frappe login
st1, _p1 = call_json(
    "1.login",
    "POST",
    "/api/method/login",
    {"usr": user, "pwd": pwd},
)
if st1 < 200 or st1 >= 300:
    sys.exit(1)

# Step 2: Mobile issue_session
st2, p2 = call_json(
    "2.issue_session",
    "POST",
    "/api/method/primer_mobile.api.v1.auth.issue_session",
    {
        "device_id": device_id,
        "device_name": "Smoke CLI",
        "platform": "android",
        "os_version": "14",
        "app_version_code": 9999,
    },
)
access_token = p2.get("access_token") if isinstance(p2, dict) else None
if st2 < 200 or st2 >= 300 or not access_token:
    sys.exit(1)

# Step 3: Bootstrap with Bearer token (do not print token)
st3, p3 = call_json(
    "3.bootstrap",
    "GET",
    "/api/method/primer_mobile.api.v1.app.bootstrap",
    headers={"Authorization": f"Bearer {access_token}"},
)
if st3 < 200 or st3 >= 300 or not isinstance(p3, dict) or not p3.get("access_granted"):
    sys.exit(1)

device_block = p3.get("device") or {}
print(
    f"[summary] access_granted={p3.get('access_granted')} profile={p3.get('profile')} "
    f"has_fcm_token={device_block.get('has_fcm_token')}"
)
PY
