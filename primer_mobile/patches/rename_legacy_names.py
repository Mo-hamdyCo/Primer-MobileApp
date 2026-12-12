"""Opt-in batch renamer for legacy random/hash-named Primer Mobile records.

Usage:
  bench --site <site> execute primer_mobile.patches.rename_legacy_names.run --kwargs "{'dry_run': True}"
  bench --site <site> execute primer_mobile.patches.rename_legacy_names.run --kwargs "{'dry_run': False}"
"""

from __future__ import annotations

import re
from typing import Any

import frappe
from frappe.model.naming import make_autoname

NAMED_SERIES_PREFIXES: dict[str, str] = {
	"Mobile Announcement": "MANC-.YYYY.-.#####",
	"Mobile Checkin Attempt": "MCHK-.YYYY.-.#####",
	"Mobile Device": "MDEV-.YYYY.-.#####",
	"Mobile Idempotency Record": "MIDM-.YYYY.-.#####",
	"Mobile Log": "MLOG-.YYYY.-.#####",
	"Mobile Mission": "MM-.YYYY.-.#####",
	"Mobile Notification": "MNOT-.YYYY.-.#####",
	"Mobile Push Log": "MPSH-.YYYY.-.#####",
	"Mobile Temporary Upload": "MTUP-.YYYY.-.#####",
}

MASTER_NAME_FIELDS: dict[str, str] = {
	"Mobile Access Profile": "profile_name",
	"Mobile Approval Source": "doctype_target",
	"Mobile Doc Config": "config_key",
	"Mobile Feature": "feature_key",
	"Mobile KPI": "kpi_key",
	"Mobile Location": "location_name",
	"Mobile Mission Type": "type_name",
	"Mobile Notification Category": "category_key",
	"Mobile User Settings": "user",
}

_HEX_HASH_RE = re.compile(r"^[0-9a-f]{10}$")


def looks_legacy_or_random(name: str, expected_prefix: str | None = None, master_val: str | None = None) -> bool:
	if not name:
		return True
	if _HEX_HASH_RE.match(name):
		return True
	if expected_prefix:
		head = expected_prefix.split("-.")[0] + "-"
		if not name.startswith(head):
			return True
	if master_val and name != master_val:
		return True
	return False


def run(dry_run: bool = True, batch_size: int = 50) -> dict[str, Any]:
	"""Audit or batch-rename legacy random-named records without touching valid records."""
	summary: dict[str, Any] = {"dry_run": bool(dry_run), "doctypes": {}}

	# 1. Master DocTypes (field:...)
	for dt, fieldname in MASTER_NAME_FIELDS.items():
		if not frappe.db.table_exists(dt):
			continue
		rows = frappe.get_all(dt, fields=["name", fieldname], order_by="creation asc")
		candidates = [
			{"old_name": r["name"], "new_name": r.get(fieldname)}
			for r in rows
			if r.get(fieldname) and looks_legacy_or_random(r["name"], master_val=str(r.get(fieldname)))
		]
		renamed, skipped = _process_candidates(dt, candidates, dry_run=dry_run, batch_size=batch_size, is_master=True)
		summary["doctypes"][dt] = {"total": len(rows), "legacy_count": len(candidates), "renamed": renamed, "skipped": skipped, "sample": candidates[:5]}

	# 2. Transactional / Log DocTypes (naming_series:...)
	for dt, series in NAMED_SERIES_PREFIXES.items():
		if not frappe.db.table_exists(dt):
			continue
		rows = frappe.get_all(dt, fields=["name"], order_by="creation asc")
		candidates = [
			{"old_name": r["name"], "series": series}
			for r in rows
			if looks_legacy_or_random(r["name"], expected_prefix=series)
		]
		renamed, skipped = _process_candidates(dt, candidates, dry_run=dry_run, batch_size=batch_size, is_master=False)
		summary["doctypes"][dt] = {"total": len(rows), "legacy_count": len(candidates), "renamed": renamed, "skipped": skipped, "sample": candidates[:5]}

	return summary


def _process_candidates(
	dt: str,
	candidates: list[dict[str, Any]],
	*,
	dry_run: bool,
	batch_size: int,
	is_master: bool,
) -> tuple[int, int]:
	if dry_run or not candidates:
		return 0, 0
	renamed = 0
	skipped = 0
	for i, item in enumerate(candidates, 1):
		old_name = item["old_name"]
		try:
			new_name = str(item["new_name"]).strip() if is_master else make_autoname(item["series"], doc=None)
			if not new_name or new_name == old_name or frappe.db.exists(dt, new_name):
				skipped += 1
				continue
			frappe.rename_doc(dt, old_name, new_name, merge=False, force=True)
			renamed += 1
		except Exception:
			frappe.log_error(title=f"rename_legacy_names failed: {dt} {old_name}")
			skipped += 1
		if i % max(1, int(batch_size)) == 0:
			frappe.db.commit()
	frappe.db.commit()
	return renamed, skipped
