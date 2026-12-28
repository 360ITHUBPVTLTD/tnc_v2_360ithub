# Copyright (c) 2026, 360ITHub and contributors
"""Director Dashboard workspace (TNC, 28 Dec 2026): the director's shortcuts, in the sidebar like TNC Admissions.
Who sees it: TNC Settings > "Users who see the Director Dashboard" (and Administrator); no role is used, so the
workspace is left out of the sidebar for everyone else and its content is empty if they open the address."""
import frappe

WORKSPACE = "Director Dashboard"


def can_see(user=None):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return user in [r.user for r in (frappe.get_cached_doc("TNC Settings").get("director_users") or []) if r.user]


@frappe.whitelist()
def get_workspace_sidebar_items():
	"""Desk sidebar (override of frappe.desk.desktop.get_workspace_sidebar_items): the Director Dashboard is left
	out for everyone not chosen in TNC Settings."""
	from frappe.desk.desktop import get_workspace_sidebar_items as core
	out = core()
	if not can_see():
		out["pages"] = [p for p in out.get("pages") or [] if p.get("name") != WORKSPACE]
	return out


@frappe.whitelist()
@frappe.read_only()
def get_desktop_page(page):
	"""Workspace content (override of frappe.desk.desktop.get_desktop_page): empty for the Director Dashboard when
	the user is not chosen in TNC Settings (someone typing the address directly)."""
	from frappe.desk.desktop import get_desktop_page as core
	name = (frappe.parse_json(page) or {}).get("name") if page else None
	if name == WORKSPACE and not can_see():
		return {}
	return core(page)
