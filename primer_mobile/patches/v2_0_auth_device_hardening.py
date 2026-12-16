"""Idempotent migration patch (v2_0): deduplicate Mobile Device rows & FCM hashes, add auth indexes.

Preserves existing valid hashed tokens so active sessions stay logged in.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint


def _existing_indexes(table_name: str) -> set[str]:
	rows = frappe.db.sql(f"SHOW INDEX FROM `{table_name}`", as_dict=True)
	return {r.get("Key_name") for r in rows if r.get("Key_name")}


def _ensure_index(table_name: str, index_name: str, columns_sql: str, unique: bool = False) -> bool:
	existing = _existing_indexes(table_name)
	if index_name in existing:
		return False
	kind = "UNIQUE INDEX" if unique else "INDEX"
	frappe.db.sql(f"ALTER TABLE `{table_name}` ADD {kind} `{index_name}` ({columns_sql})")
	return True


def execute() -> dict:
	"""Merge duplicate (user, device_id) rows, deduplicate fcm_token_hash, fill status, add indexes."""
	summary = {
		"skipped": False,
		"total_before": 0,
		"total_after": 0,
		"status_backfilled": 0,
		"device_dups_merged": 0,
		"fcm_dups_cleared": 0,
		"indexes_added": [],
	}
	if not frappe.db.table_exists("Mobile Device"):
		summary["skipped"] = True
		return summary

	summary["total_before"] = cint(frappe.db.count("Mobile Device"))

	# 1. Backfill missing status without modifying token hashes
	missing_status = frappe.get_all(
		"Mobile Device",
		filters={"status": ["in", ["", None]]},
		fields=["name", "access_token_hash", "enabled"],
		limit_page_length=5000,
	)
	for row in missing_status:
		if not cint(row.get("enabled", 1)):
			new_status = "REVOKED"
		elif row.get("access_token_hash"):
			new_status = "ACTIVE"
		else:
			new_status = "SIGNED_OUT"
		frappe.db.set_value("Mobile Device", row.name, "status", new_status, update_modified=False)
		summary["status_backfilled"] += 1

	# 2. Merge duplicate (user, device_id) rows — keep the freshest row with valid token hashes
	dup_groups = frappe.db.sql(
		"""
		SELECT user, device_id, COUNT(*) AS cnt
		FROM `tabMobile Device`
		WHERE IFNULL(user, '') != '' AND IFNULL(device_id, '') != ''
		GROUP BY user, device_id
		HAVING COUNT(*) > 1
		""",
		as_dict=True,
	)
	for grp in dup_groups:
		rows = frappe.db.sql(
			"""
			SELECT name, status, enabled, access_token_hash, refresh_token_hash,
			       fcm_token_hash, fcm_token_updated_at, last_seen_at, modified
			FROM `tabMobile Device`
			WHERE user = %s AND device_id = %s
			ORDER BY
				(CASE WHEN IFNULL(access_token_hash, '') != '' THEN 1 ELSE 0 END) DESC,
				(CASE WHEN status = 'ACTIVE' THEN 1 ELSE 0 END) DESC,
				COALESCE(last_seen_at, modified) DESC,
				modified DESC
			""",
			(grp.user, grp.device_id),
			as_dict=True,
		)
		if len(rows) <= 1:
			continue
		keeper = rows[0]
		for dup in rows[1:]:
			# Preserve FCM token hash onto keeper if keeper lacks one
			if not keeper.get("fcm_token_hash") and dup.get("fcm_token_hash"):
				try:
					from frappe.utils.password import set_encrypted_password

					dup_doc = frappe.get_doc("Mobile Device", dup.name)
					raw_fcm = dup_doc.get_password("fcm_token", raise_exception=False) or ""
					if raw_fcm:
						set_encrypted_password("Mobile Device", keeper.name, raw_fcm, "fcm_token")
				except Exception:
					pass
				frappe.db.set_value(
					"Mobile Device",
					keeper.name,
					{
						"fcm_token_hash": dup.get("fcm_token_hash"),
						"fcm_token_updated_at": dup.get("fcm_token_updated_at"),
					},
					update_modified=False,
				)
				keeper["fcm_token_hash"] = dup.get("fcm_token_hash")

			frappe.delete_doc("Mobile Device", dup.name, ignore_permissions=True, force=True)
			summary["device_dups_merged"] += 1

	# 3. Resolve duplicate fcm_token_hash across remaining rows — keep newest updated row
	dup_fcm = frappe.db.sql(
		"""
		SELECT fcm_token_hash, COUNT(*) AS cnt
		FROM `tabMobile Device`
		WHERE IFNULL(fcm_token_hash, '') != ''
		GROUP BY fcm_token_hash
		HAVING COUNT(*) > 1
		""",
		as_dict=True,
	)
	for grp in dup_fcm:
		rows = frappe.db.sql(
			"""
			SELECT name
			FROM `tabMobile Device`
			WHERE fcm_token_hash = %s
			ORDER BY COALESCE(fcm_token_updated_at, last_seen_at, modified) DESC, modified DESC
			""",
			(grp.fcm_token_hash,),
			as_dict=True,
		)
		for stale in rows[1:]:
			try:
				from frappe.utils.password import remove_encrypted_password

				remove_encrypted_password("Mobile Device", stale.name, "fcm_token")
			except Exception:
				pass
			frappe.db.set_value(
				"Mobile Device",
				stale.name,
				{"fcm_token_hash": "", "fcm_token_updated_at": None},
				update_modified=False,
			)
			summary["fcm_dups_cleared"] += 1

	# 4. Ensure DB indexes idempotently
	index_specs = [
		("uq_pm_mobile_device_user_dev", "`user`, `device_id`", True),
		("idx_pm_mobile_device_fcm_hash", "`fcm_token_hash`", False),
		("idx_pm_mobile_device_access_hash", "`access_token_hash`", False),
		("idx_pm_mobile_device_refresh_hash", "`refresh_token_hash`", False),
		("idx_pm_mobile_device_prev_refresh_hash", "`previous_refresh_token_hash`", False),
	]
	for idx_name, cols, unique in index_specs:
		try:
			if _ensure_index("tabMobile Device", idx_name, cols, unique=unique):
				summary["indexes_added"].append(idx_name)
		except Exception:
			frappe.log_error(title=f"v2_0_auth_device_hardening index {idx_name}")

	summary["total_after"] = cint(frappe.db.count("Mobile Device"))
	try:
		frappe.logger("primer_mobile.auth").info(
			"migration=v2_0_auth_device_hardening before=%s after=%s status_backfilled=%s "
			"device_dups_merged=%s fcm_dups_cleared=%s indexes=%s",
			summary["total_before"],
			summary["total_after"],
			summary["status_backfilled"],
			summary["device_dups_merged"],
			summary["fcm_dups_cleared"],
			",".join(summary["indexes_added"]) or "none",
		)
	except Exception:
		pass
	return summary
