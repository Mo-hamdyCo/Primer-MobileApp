from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import cint, get_url


class PrimersMobileSettings(Document):
	def validate(self) -> None:
		if not cint(self.session_epoch):
			self.session_epoch = 1
		if cint(self.access_token_ttl_minutes) <= 0:
			self.access_token_ttl_minutes = 60
		if self.session_policy == "Until revoked":
			self.refresh_token_ttl_days = 0
		elif cint(self.refresh_token_ttl_days) < 0:
			self.refresh_token_ttl_days = 0
		if cint(self.max_active_devices_per_user) < 0:
			self.max_active_devices_per_user = 0
		if cint(self.log_retention_days) <= 0:
			self.log_retention_days = 90
		if cint(self.default_radius_m) <= 0:
			self.default_radius_m = 500
		if cint(self.max_accuracy_m) <= 0:
			self.max_accuracy_m = 50
		if cint(self.push_concurrency) <= 0:
			self.push_concurrency = 10
		if not self.fcm_transport:
			self.fcm_transport = "DIRECT"
		if not self.map_tile_url:
			self.map_tile_url = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
		if not self.map_attribution:
			self.map_attribution = "© OpenStreetMap contributors"
		if not getattr(self, "hr_alert_roles", None):
			self.hr_alert_roles = "HR Manager"
		if cint(getattr(self, "reminder_checkin_minutes_before", 0)) <= 0:
			self.reminder_checkin_minutes_before = 15
		if cint(getattr(self, "reminder_checkout_minutes_after", 0)) <= 0:
			self.reminder_checkout_minutes_after = 30
		if not getattr(self, "digest_time", None):
			self.digest_time = "09:00:00"
		try:
			base = get_url().rstrip("/")
			self.server_url_display = base
			self.deep_link_display = f"primersmobile://connect?server={base}"
		except Exception:
			pass
		self._apply_google_services_file()

	def _apply_google_services_file(self) -> None:
		"""Populate Firebase client fields automatically from attached google-services.json."""
		file_url = (getattr(self, "firebase_google_services_file", None) or "").strip()
		if not file_url:
			return

		file_changed = False
		try:
			file_changed = bool(self.has_value_changed("firebase_google_services_file"))
		except Exception:
			file_changed = False

		firebase_fields = (
			"firebase_project_id",
			"firebase_app_id",
			"firebase_sender_id",
			"firebase_api_key",
		)
		missing_any = any(not (getattr(self, fn, None) or "").strip() for fn in firebase_fields)
		if not (file_changed or missing_any):
			return

		from primer_mobile.notifications.fcm import load_google_services_from_file_url

		parsed = load_google_services_from_file_url(file_url)
		for fn in firebase_fields:
			val = (parsed.get(fn) or "").strip()
			if val and (file_changed or not (getattr(self, fn, None) or "").strip()):
				setattr(self, fn, val)

	def on_update(self) -> None:
		frappe.cache.delete_value("primers_mobile:config_version")
		frappe.cache.delete_value("pm:settings")
		frappe.cache.delete_value("pm:fcm:config_blocked")
		try:
			from primer_mobile.notifications.fcm import invalidate_oauth_token

			proj = (getattr(self, "firebase_project_id", None) or "").strip()
			if proj:
				invalidate_oauth_token(proj)
			before = self.get_doc_before_save()
			prev_proj = (getattr(before, "firebase_project_id", None) or "").strip() if before else ""
			if prev_proj and prev_proj != proj:
				invalidate_oauth_token(prev_proj)
		except Exception:
			pass
		_sync_categories_from_settings(self)


def _sync_categories_from_settings(doc) -> None:
	"""Keep Mobile Notification Category records synced with Settings categories table."""
	if not frappe.db.table_exists("Mobile Notification Category"):
		return
	for row in getattr(doc, "categories", None) or []:
		key = (row.get("category_key") or "").strip()
		if not key:
			continue
		if frappe.db.exists("Mobile Notification Category", key):
			frappe.db.set_value(
				"Mobile Notification Category",
				key,
				{
					"label_ar": row.get("label_ar") or key,
					"label_en": row.get("label_en") or key,
					"mandatory": cint(row.get("mandatory")),
					"default_enabled": cint(row.get("default_enabled", 1)),
					"user_configurable": cint(row.get("user_configurable", 1)),
					"importance": row.get("importance") or "default",
					"action_set": row.get("action_set") or "none",
				},
				update_modified=False,
			)
		else:
			frappe.get_doc(
				{
					"doctype": "Mobile Notification Category",
					"category_key": key,
					"category_name": row.get("label_en") or key,
					"label_ar": row.get("label_ar") or key,
					"label_en": row.get("label_en") or key,
					"enabled": 1,
					"mandatory": cint(row.get("mandatory")),
					"default_enabled": cint(row.get("default_enabled", 1)),
					"user_configurable": cint(row.get("user_configurable", 1)),
					"importance": row.get("importance") or "default",
					"action_set": row.get("action_set") or "none",
				}
			).insert(ignore_permissions=True)
