"""Server-authoritative mobile Employee Checkin creation."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from math import asin, cos, radians, sin, sqrt

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime, nowdate

from primer_mobile.core.access import get_checkin_policy, get_employee, normalize_checkin_mode, profile_features, resolve_profile
from primer_mobile.hr.checkin_hooks import find_covering_effective_mission
from primer_mobile.hr.deductions import get_employee_active_shift

ALLOWED_CLOCK_SKEW_MINUTES = 10


def _resolve_device_doc_name(user: str, device: str | None) -> str | None:
	if not device:
		return None
	if frappe.db.exists("Mobile Device", device):
		return device
	return frappe.db.get_value("Mobile Device", {"user": user, "device_id": device}, "name")


def checkin(
	user: str,
	device: str,
	latitude: float,
	longitude: float,
	accuracy_meters: float = 10.0,
	captured_at_utc: str | None = None,
	log_type: str | None = None,
	reason: str | None = None,
	mock_location: bool = False,
	photo_file_id: str | None = None,
	idempotency_key: str | None = None,
	mission: str | None = None,
) -> dict:
	device_doc_name = _resolve_device_doc_name(user, device)

	# Fast idempotency short-circuit (Redis -> indexed Mobile Log)
	if idempotency_key:
		idem_cache_key = f"pm:idem:{user}:{idempotency_key}"
		try:
			cached_idem = frappe.cache.get_value(idem_cache_key)
			if isinstance(cached_idem, dict) and cached_idem.get("accepted"):
				return cached_idem
		except Exception:
			pass
		try:
			if frappe.db.table_exists("Mobile Log"):
				prev_log = frappe.db.get_value(
					"Mobile Log",
					{
						"log_type": "Check-in",
						"user": user,
						"idempotency_key": idempotency_key,
						"status": "ACCEPTED",
					},
					["meta_json", "matched_location", "distance_meters", "creation"],
					as_dict=True,
				)
				if prev_log and prev_log.get("meta_json"):
					parsed = json.loads(prev_log["meta_json"])
					if isinstance(parsed, dict) and parsed.get("accepted"):
						return parsed
		except Exception:
			pass

	employee = get_employee(user)
	if not employee:
		return _reject(user, None, device_doc_name, "NO_ACTIVE_EMPLOYEE")

	emp_name = employee.get("name") if isinstance(employee, dict) else employee.name

	profile = resolve_profile(user)
	if not profile:
		return _reject(user, emp_name, device_doc_name, "NO_PROFILE")
	if not _feature_available(profile, "checkin"):
		return _reject(user, emp_name, device_doc_name, "FEATURE_DISABLED")

	policy = get_checkin_policy(profile)
	if not policy:
		return _reject(user, emp_name, device_doc_name, "NO_CHECKIN_POLICY")

	pol_dict = policy if isinstance(policy, dict) else policy.as_dict()
	loc_details = None

	try:
		lat, lon, accuracy = flt(latitude), flt(longitude), flt(accuracy_meters)
		if not -90 <= lat <= 90 or not -180 <= lon <= 180 or accuracy <= 0:
			raise ValueError("INVALID_COORDINATES")

		# Timezone-safe clock skew comparison (fixed 10-minute server tolerance)
		captured = get_datetime(captured_at_utc) if captured_at_utc else now_datetime()
		if getattr(captured, "tzinfo", None) is not None:
			skew_seconds = abs((datetime.now(timezone.utc) - captured).total_seconds())
		else:
			skew_seconds = abs((now_datetime() - captured).total_seconds())

		if skew_seconds > ALLOWED_CLOCK_SKEW_MINUTES * 60:
			raise ValueError("CLOCK_SKEW_EXCEEDED")

		if cint(pol_dict.get("block_mock_location", 1)) and cint(mock_location):
			raise ValueError("MOCK_LOCATION_REPORTED")

		max_accuracy = flt(pol_dict.get("max_gps_accuracy_meters") or 50)
		if max_accuracy > 0 and accuracy > max_accuracy:
			return _reject(
				user,
				emp_name,
				device_doc_name,
				"GPS_ACCURACY_TOO_LOW",
				lat,
				lon,
				accuracy,
				log_type=log_type,
				is_mock=cint(mock_location),
				photo_file=photo_file_id,
				idempotency_key=idempotency_key,
				details={"accuracy_m": round(accuracy, 1), "max_accuracy_m": round(max_accuracy, 1)},
			)

		if cint(pol_dict.get("require_reason", 0)) and not (reason or "").strip():
			raise ValueError("REASON_REQUIRED")

		if cint(pol_dict.get("require_selfie", 0)) and not photo_file_id:
			raise ValueError("SELFIE_REQUIRED")

		allow_manual = cint(pol_dict.get("allow_manual_log_type", 0))
		if not allow_manual or not log_type or log_type not in {"IN", "OUT"}:
			log_type = _derive_log_type(emp_name)

		mission_info = None
		loc_status = "Outside Radius"
		if mission:
			if not frappe.db.exists("Mobile Mission", mission):
				raise ValueError("MISSION_NOT_ELIGIBLE")
			m_doc = frappe.get_doc("Mobile Mission", mission)
			if (
				m_doc.employee != emp_name
				or (getattr(m_doc, "approval_status", None) or "Approved") != "Approved"
				or m_doc.status not in ("Planned", "In Progress")
				or not cint(getattr(m_doc, "allow_outdoor_checkin", 1))
			):
				raise ValueError("MISSION_NOT_ELIGIBLE")
			matched_location, distance, loc_details = None, None, {"mission": mission}
			loc_status = "Mission"
			mission_info = {
				"name": m_doc.name,
				"title": getattr(m_doc, "title", None) or m_doc.name,
				"from_time": str(getattr(m_doc, "from_time", "") or ""),
				"to_time": str(getattr(m_doc, "to_time", "") or ""),
			}
		else:
			covering = find_covering_effective_mission(emp_name, now_datetime())
			try:
				matched_location, distance, loc_details = _validate_location(pol_dict, employee, lat, lon)
				if matched_location:
					loc_status = "Inside Radius"
				elif covering and cint(covering.get("allow_outdoor_checkin", 0)):
					loc_status = "Mission"
					mission = covering.get("name")
				elif flt(lat) == 0.0 and flt(lon) == 0.0:
					loc_status = "No GPS"
				else:
					loc_status = "Outside Radius"
			except ValueError as loc_exc:
				if str(loc_exc) == "OUTSIDE_GEOFENCE" and covering and cint(covering.get("allow_outdoor_checkin", 0)):
					matched_location, distance, loc_details = None, None, {"mission": covering.get("name")}
					loc_status = "Mission"
					mission = covering.get("name")
				else:
					raise
			if covering:
				if not mission:
					mission = covering.get("name")
				mission_info = {
					"name": covering.get("name"),
					"title": covering.get("title") or covering.get("name"),
					"from_time": str(covering.get("from_time") or ""),
					"to_time": str(covering.get("to_time") or ""),
				}

	except ValueError as exc:
		err_code = str(exc)
		return _reject(
			user,
			emp_name,
			device_doc_name,
			err_code,
			latitude=lat if "lat" in locals() else None,
			longitude=lon if "lon" in locals() else None,
			accuracy=accuracy if "accuracy" in locals() else None,
			log_type=log_type,
			is_mock=cint(mock_location),
			photo_file=photo_file_id,
			idempotency_key=idempotency_key,
			details=loc_details,
		)

	try:
		checkin_dict = {
			"doctype": "Employee Checkin",
			"employee": emp_name,
			"time": now_datetime(),
			"log_type": log_type,
			"device_id": device or device_doc_name,
			"latitude": lat,
			"longitude": lon,
		}

		maps_link = f"https://www.openstreetmap.org/?mlat={lat:.7f}&mlon={lon:.7f}#map=17/{lat:.7f}/{lon:.7f}"
		google_maps_link = f"https://www.google.com/maps?q={flt(lat)},{flt(lon)}"
		pm_geo = json.dumps(
			{
				"type": "FeatureCollection",
				"features": [
					{
						"type": "Feature",
						"properties": {},
						"geometry": {"type": "Point", "coordinates": [lon, lat]},
					}
				],
			}
		)

		if frappe.db.has_column("Employee Checkin", "pm_mobile_device"):
			checkin_dict.update(
				{
					"pm_mobile_device": device_doc_name,
					"pm_accuracy_m": accuracy,
					"pm_client_time_utc": str(captured_at_utc or ""),
					"pm_reason": reason,
					"pm_source": "Mobile",
					"pm_is_mock_reported": 1 if mock_location else 0,
					"pm_mobile_location": matched_location,
					"pm_distance_m": distance,
				}
			)
		if frappe.db.has_column("Employee Checkin", "pm_geolocation"):
			checkin_dict["pm_geolocation"] = pm_geo
		if frappe.db.has_column("Employee Checkin", "pm_maps_link"):
			checkin_dict["pm_maps_link"] = google_maps_link
		if frappe.db.has_column("Employee Checkin", "location_status"):
			checkin_dict["location_status"] = loc_status
		if mission and frappe.db.has_column("Employee Checkin", "pm_mission"):
			checkin_dict["pm_mission"] = mission

		checkin_doc = frappe.get_doc(checkin_dict)
		checkin_doc.insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="primer_mobile checkin", message=frappe.get_traceback())
		return _reject(
			user,
			emp_name,
			device_doc_name,
			"HRMS_CHECKIN_REJECTED",
			lat,
			lon,
			accuracy,
			log_type=log_type,
			is_mock=cint(mock_location),
			photo_file=photo_file_id,
			idempotency_key=idempotency_key,
		)

	resolved_shift = getattr(checkin_doc, "shift", None) or get_employee_active_shift(
		emp_name, getdate(getattr(checkin_doc, "time", None) or nowdate())
	)
	saved_loc_status = getattr(checkin_doc, "location_status", None) or loc_status
	saved_late_min = cint(getattr(checkin_doc, "late_minutes", 0) or 0)

	result_payload = {
		"accepted": True,
		"employee_checkin": checkin_doc.name,
		"time": checkin_doc.time,
		"log_type": checkin_doc.log_type,
		"shift": resolved_shift,
		"late_minutes": saved_late_min,
		"location_status": saved_loc_status,
		"matched_location": matched_location,
		"matched_location_name": loc_details.get("location_name") if loc_details else matched_location,
		"distance_meters": distance,
		"radius_meters": loc_details.get("radius_m") if loc_details else None,
		"maps_link": maps_link,
		"location_map_link": google_maps_link,
		"mission": mission,
		"mission_info": mission_info,
	}

	_attempt(
		user,
		emp_name,
		device_doc_name,
		"ACCEPTED",
		latitude=lat,
		longitude=lon,
		accuracy=accuracy,
		location=matched_location,
		distance=distance,
		log_type=log_type,
		is_mock=cint(mock_location),
		photo_file=photo_file_id,
		idempotency_key=idempotency_key,
		meta_json=json.dumps(
			{
				"accepted": True,
				"employee_checkin": checkin_doc.name,
				"time": str(checkin_doc.time),
				"log_type": checkin_doc.log_type,
				"matched_location": matched_location,
				"distance_meters": distance,
			}
		),
	)

	if idempotency_key:
		try:
			frappe.cache.set_value(
				f"pm:idem:{user}:{idempotency_key}",
				{
					**result_payload,
					"time": str(checkin_doc.time),
				},
				expires_in_sec=86400,
			)
		except Exception:
			pass

	return result_payload


def _feature_available(profile: dict, key: str) -> bool:
	accepted_keys = {key, f"hr_{key}", f"{key}s", f"hr_{key}s"}
	return any(
		feature.get("release_state") == "AVAILABLE"
		and (feature.get("feature_key") in accepted_keys or feature.get("route_key") in accepted_keys)
		for feature in profile_features(profile)
	)


def _validate_location(policy: dict, employee: dict, latitude: float, longitude: float):
	mode = normalize_checkin_mode(policy.get("checkin_mode"))
	allowed_ids = set(policy.get("locations") or [])

	if mode == "ANYWHERE_WITH_REASON":
		return None, None, None

	today = getdate(nowdate())
	filters = {"enabled": 1}
	if allowed_ids:
		filters["name"] = ["in", list(allowed_ids)]

	all_locs = frappe.get_all(
		"Mobile Location",
		filters=filters,
		fields=[
			"name",
			"location_name",
			"latitude",
			"longitude",
			"radius_meters",
			"valid_from",
			"valid_to",
			"applies_to",
			"branch",
			"department",
		],
	)

	specific_loc_names = [loc.name for loc in all_locs if getattr(loc, "applies_to", None) == "Specific employees"]
	allowed_specific_locs: set[str] = set()
	if specific_loc_names and employee.get("name"):
		allowed_specific_locs = set(
			frappe.get_all(
				"Mobile Location Employee",
				filters={"parent": ["in", specific_loc_names], "employee": employee["name"]},
				pluck="parent",
			)
		)

	valid_locs = []
	for loc in all_locs:
		if loc.valid_from and getdate(loc.valid_from) > today:
			continue
		if loc.valid_to and getdate(loc.valid_to) < today:
			continue
		applies_to = getattr(loc, "applies_to", None) or "All"
		if applies_to == "Branch" and getattr(loc, "branch", None):
			if employee.get("branch") != loc.branch:
				continue
		elif applies_to == "Department" and getattr(loc, "department", None):
			if employee.get("department") != loc.department:
				continue
		elif applies_to == "Specific employees":
			if loc.name not in allowed_specific_locs:
				continue
		if loc.latitude is None or loc.longitude is None:
			continue
		flat_lat, flat_lon = flt(loc.latitude), flt(loc.longitude)
		if flat_lat == 0.0 and flat_lon == 0.0:
			continue
		valid_locs.append(loc)

	if mode == "ANYWHERE_WITH_GPS":
		if not valid_locs:
			return None, None, None
		nearest = min(
			((loc, _distance_meters(latitude, longitude, flt(loc.latitude), flt(loc.longitude))) for loc in valid_locs),
			key=lambda item: item[1],
		)
		nearest_loc, distance = nearest[0], round(nearest[1], 2)
		radius = flt(nearest_loc.radius_meters) or 500.0
		if distance <= radius:
			return nearest_loc.name, distance, {
				"distance_m": distance,
				"radius_m": round(radius, 1),
				"location_name": nearest_loc.location_name or nearest_loc.name,
				"location_id": nearest_loc.name,
			}
		return None, distance, None

	# mode == "GEOFENCE"
	if not valid_locs:
		raise ValueError("NO_VALID_LOCATION")

	nearest = min(
		((loc, _distance_meters(latitude, longitude, flt(loc.latitude), flt(loc.longitude))) for loc in valid_locs),
		key=lambda item: item[1],
		default=(None, None),
	)

	if not nearest[0]:
		raise ValueError("NO_VALID_LOCATION")

	nearest_loc = nearest[0]
	distance = round(nearest[1], 2)
	radius = flt(nearest_loc.radius_meters) or 500.0
	loc_name = getattr(nearest_loc, "location_name", None) or nearest_loc.name

	details = {
		"distance_m": distance,
		"radius_m": round(radius, 1),
		"location_name": loc_name,
		"location_id": nearest_loc.name,
	}

	if distance > radius:
		raise ValueError("OUTSIDE_GEOFENCE")

	return nearest_loc.name, distance, details


def _distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
	dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
	a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
	return 6371000 * 2 * asin(sqrt(a))


def _derive_log_type(employee: str) -> str:
	last = frappe.get_all(
		"Employee Checkin",
		filters={"employee": employee},
		fields=["log_type"],
		order_by="time desc",
		limit_page_length=1,
	)
	return "OUT" if last and last[0].log_type == "IN" else "IN"


def _attempt(
	user: str,
	employee: str | None,
	device: str | None,
	result: str,
	reason_code: str | None = None,
	latitude: float | None = None,
	longitude: float | None = None,
	accuracy: float | None = None,
	location: str | None = None,
	distance: float | None = None,
	log_type: str | None = None,
	is_mock: int = 0,
	photo_file: str | None = None,
	idempotency_key: str | None = None,
	meta_json: str | None = None,
) -> None:
	req_id = frappe.generate_hash(length=16)
	try:
		if frappe.db.table_exists("Mobile Log"):
			frappe.get_doc(
				{
					"doctype": "Mobile Log",
					"log_type": "Check-in",
					"status": result,
					"code": reason_code or result,
					"user": user,
					"employee": employee,
					"device": device,
					"latitude": latitude,
					"longitude": longitude,
					"accuracy_meters": accuracy,
					"matched_location": location,
					"distance_meters": distance,
					"request_id": req_id,
					"idempotency_key": idempotency_key,
					"meta_json": meta_json,
				}
			).insert(ignore_permissions=True)
		if frappe.db.table_exists("Mobile Checkin Attempt"):
			frappe.get_doc(
				{
					"doctype": "Mobile Checkin Attempt",
					"user": user,
					"employee": employee,
					"device": device,
					"attempted_at": now_datetime(),
					"result": result,
					"reason_code": reason_code,
					"log_type": log_type,
					"is_mock": cint(is_mock),
					"latitude": latitude,
					"longitude": longitude,
					"accuracy_meters": accuracy,
					"matched_location": location,
					"distance_meters": distance,
					"photo_file": photo_file,
					"idempotency_key": idempotency_key,
					"request_id": req_id,
				}
			).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error(title="Failed to log Mobile Checkin Attempt")


def _reject(
	user: str,
	employee: str | None,
	device: str | None,
	reason_code: str,
	latitude: float | None = None,
	longitude: float | None = None,
	accuracy: float | None = None,
	log_type: str | None = None,
	is_mock: int = 0,
	photo_file: str | None = None,
	idempotency_key: str | None = None,
	details: dict | None = None,
) -> dict:
	_attempt(
		user,
		employee,
		device,
		"REJECTED",
		reason_code=reason_code,
		latitude=latitude,
		longitude=longitude,
		accuracy=accuracy,
		location=details.get("location_id") if details else None,
		distance=details.get("distance_m") if details else None,
		log_type=log_type,
		is_mock=is_mock,
		photo_file=photo_file,
		idempotency_key=idempotency_key,
	)
	if employee and reason_code in ("MOCK_LOCATION_REPORTED", "OUTSIDE_GEOFENCE"):
		_maybe_emit_checkin_security_alert(employee)
	return {"accepted": False, "code": reason_code, "details": details or {}}


def _maybe_emit_checkin_security_alert(employee: str) -> None:
	try:
		if not frappe.db.table_exists("Mobile Checkin Attempt"):
			return
		today_str = now_datetime().strftime("%Y-%m-%d")
		cnt = cint(
			frappe.db.count(
				"Mobile Checkin Attempt",
				{
					"employee": employee,
					"result": "REJECTED",
					"reason_code": ["in", ["MOCK_LOCATION_REPORTED", "OUTSIDE_GEOFENCE"]],
					"attempted_at": [">=", f"{today_str} 00:00:00"],
				},
			)
		)
		if cnt < 3:
			return
		from primer_mobile.notifications.emitter import emit
		from primer_mobile.notifications.scheduler import _get_hr_alert_users

		hr_users = _get_hr_alert_users()
		if not hr_users:
			return
		emp_name = frappe.db.get_value("Employee", employee, "employee_name") or employee
		emit(
			"checkin.security_alert",
			hr_users,
			doc={"doctype": "Employee", "name": employee, "employee_name": emp_name},
			context={"employee_name": emp_name, "count": cnt, "state": today_str},
			state=today_str,
		)
	except Exception:
		frappe.log_error(title="Primers Mobile: checkin security alert failed")
