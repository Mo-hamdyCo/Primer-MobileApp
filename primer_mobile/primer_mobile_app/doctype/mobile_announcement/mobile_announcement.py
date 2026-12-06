from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

_AUDIENCE_DOCTYPE_MAP = {
	"Profile": "Mobile Access Profile",
	"Branch": "Branch",
	"Department": "Department",
	"Employee": "Employee",
}


class MobileAnnouncement(Document):
	def validate(self) -> None:
		if not self.is_new():
			prev_status = frappe.db.get_value("Mobile Announcement", self.name, "status")
			if prev_status == "Sent":
				frappe.throw(_("Sent announcements are read-only and cannot be edited."), frappe.ValidationError)

		if self.audience_type != "Everyone":
			expected_dt = _AUDIENCE_DOCTYPE_MAP.get(self.audience_type)
			rows = self.get("audience_rows") or []
			if not rows:
				frappe.throw(_("Please add at least one target row for audience type {0}.").format(self.audience_type))
			for row in rows:
				if expected_dt:
					row.target_doctype = expected_dt

		if self.send_at and (self.status or "Draft") == "Draft":
			self.status = "Scheduled"
		elif not self.send_at and (self.status or "Draft") == "Scheduled":
			self.status = "Draft"


def resolve_audience_users(doc) -> list[str]:
	"""Resolve distinct enabled User IDs matching the announcement audience."""
	audience_type = getattr(doc, "audience_type", "Everyone") or "Everyone"
	targets = [
		row.get("target")
		for row in (doc.get("audience_rows") or [])
		if row.get("target")
	]

	users: list[str] = []
	if audience_type == "Everyone":
		emp_users = frappe.get_all(
			"Employee",
			filters={"status": "Active", "user_id": ["is", "set"]},
			pluck="user_id",
		)
		dev_users = frappe.get_all(
			"Mobile Device",
			filters={"enabled": 1, "status": "ACTIVE"},
			pluck="user",
		)
		users = list(emp_users) + list(dev_users)
	elif audience_type == "Employee" and targets:
		users = frappe.get_all(
			"Employee",
			filters={"name": ["in", targets], "status": "Active", "user_id": ["is", "set"]},
			pluck="user_id",
		)
	elif audience_type == "Branch" and targets:
		users = frappe.get_all(
			"Employee",
			filters={"branch": ["in", targets], "status": "Active", "user_id": ["is", "set"]},
			pluck="user_id",
		)
	elif audience_type == "Department" and targets:
		users = frappe.get_all(
			"Employee",
			filters={"department": ["in", targets], "status": "Active", "user_id": ["is", "set"]},
			pluck="user_id",
		)
	elif audience_type == "Profile" and targets:
		from primer_mobile.core.access import resolve_profile

		candidate_users = frappe.get_all(
			"Employee",
			filters={"status": "Active", "user_id": ["is", "set"]},
			pluck="user_id",
		)
		target_set = set(targets)
		for u in set(candidate_users):
			prof = resolve_profile(u)
			if prof and prof.get("name") in target_set:
				users.append(u)

	clean: list[str] = []
	seen: set[str] = set()
	for u in users:
		if not u or u in seen or u in ("Guest",):
			continue
		if frappe.db.get_value("User", u, "enabled"):
			seen.add(u)
			clean.append(u)
	return clean


def _require_announcement_permission() -> None:
	roles = set(frappe.get_roles())
	if not (roles & {"System Manager", "Mobile Admin", "HR Manager"}):
		frappe.throw(_("Insufficient permissions to manage announcements."), frappe.PermissionError)


@frappe.whitelist()
def preview_audience(name: str) -> dict:
	_require_announcement_permission()
	doc = frappe.get_doc("Mobile Announcement", name)
	users = resolve_audience_users(doc)
	return {
		"count": len(users),
		"sample": users[:15],
	}


@frappe.whitelist()
def send_now(name: str) -> dict:
	_require_announcement_permission()
	doc = frappe.get_doc("Mobile Announcement", name)
	if doc.status == "Sent":
		frappe.throw(_("This announcement has already been sent."), frappe.ValidationError)

	users = resolve_audience_users(doc)
	now = now_datetime()
	frappe.db.set_value(
		"Mobile Announcement",
		doc.name,
		{
			"status": "Sent",
			"sent_at": now,
			"recipients_count": len(users),
		},
		update_modified=False,
	)

	from primer_mobile.notifications.emitter import enqueue_announcement_broadcast

	queued = enqueue_announcement_broadcast(doc, users)
	return {
		"ok": True,
		"recipients_count": len(users),
		"queued_chunks": queued.get("queued_chunks", 0),
	}
