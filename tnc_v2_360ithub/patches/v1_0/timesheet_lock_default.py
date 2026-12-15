"""TNC Settings > Lock timesheets after (hours): 48 as agreed on the 3 Dec 2026 call. A field
default does not fill an existing Single row, so set it once where it is still empty."""
import frappe


def execute():
	# get_single_value casts an empty Int to 0, so look at the stored row itself
	stored = frappe.db.sql("select value from tabSingles where doctype='TNC Settings' and field='timesheet_lock_hours'")
	if not stored or stored[0][0] in (None, ""):
		frappe.db.set_single_value("TNC Settings", "timesheet_lock_hours", 48)
		frappe.clear_cache(doctype="TNC Settings")
