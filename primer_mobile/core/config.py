"""Configuration invalidation with no-op save protection."""

from __future__ import annotations

import frappe


def bump_version(doc, method: str | None = None) -> None:
	"""Advance bootstrap version only for a material insert/update/delete."""
	flags = getattr(frappe, "flags", None)
	if flags and (
		getattr(flags, "in_install", False)
		or getattr(flags, "in_migrate", False)
		or getattr(flags, "in_import", False)
		or getattr(flags, "in_patch", False)
	):
		return
	before_save = doc.get_doc_before_save()
	if method == "on_update" and before_save and _same_effective_config(doc, before_save):
		return
	cache_key = "primers_mobile:config_version"
	frappe.cache.delete_value(cache_key)
	# Single DocType values live in tabSingles, so use Frappe's supported API.
	# Pass update_modified=False so bumping config_version during on_update does not
	# advance Primers Mobile Settings.modified after doc.save() (which causes
	# TimestampMismatchError on the next Desk save without reload).
	current_version = frappe.db.get_single_value("Primers Mobile Settings", "config_version") or 0
	new_version = int(current_version) + 1
	frappe.db.set_single_value(
		"Primers Mobile Settings",
		"config_version",
		new_version,
		update_modified=False,
	)
	if getattr(doc, "doctype", None) == "Primers Mobile Settings":
		doc.config_version = new_version


def _same_effective_config(current, previous) -> bool:
	"""Ignore Frappe bookkeeping fields when detecting a no-op Desk save."""
	ignore = {"modified", "modified_by", "creation", "owner", "idx", "config_version"}
	left = {key: value for key, value in current.as_dict().items() if key not in ignore}
	right = {key: value for key, value in previous.as_dict().items() if key not in ignore}
	return left == right
