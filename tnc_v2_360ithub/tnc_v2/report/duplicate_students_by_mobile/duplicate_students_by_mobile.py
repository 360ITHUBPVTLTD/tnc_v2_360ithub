# Copyright (c) 2026, 360ITHub and contributors
# For license information, please see license.txt
"""Duplicate Students by Mobile: one row per Student record that shares its mobile (last 10
digits) with an earlier Student. The first-created record is the one to keep (TNC, Dec 2026);
each later one is listed with its enrolments and the enquiry it came from, so a manager can
decide: link the enrolment to the first student, or mark the later student Discontinued with
Merged Into = the first. Nothing is changed by this report."""
import frappe
from frappe import _


def execute(filters=None):
	columns = [
		{"fieldname": "mobile", "label": _("Mobile"), "fieldtype": "Data", "width": 120},
		{"fieldname": "keep", "label": _("Keep (first created)"), "fieldtype": "Link", "options": "Student", "width": 140},
		{"fieldname": "keep_name", "label": _("Name"), "fieldtype": "Data", "width": 160},
		{"fieldname": "keep_created", "label": _("Created"), "fieldtype": "Date", "width": 100},
		{"fieldname": "keep_enrolments", "label": _("Its enrolments"), "fieldtype": "Data", "width": 220},
		{"fieldname": "later", "label": _("Later student"), "fieldtype": "Link", "options": "Student", "width": 140},
		{"fieldname": "later_name", "label": _("Name"), "fieldtype": "Data", "width": 160},
		{"fieldname": "later_created", "label": _("Created"), "fieldtype": "Date", "width": 100},
		{"fieldname": "later_status", "label": _("Status"), "fieldtype": "Data", "width": 110},
		{"fieldname": "later_enrolments", "label": _("Its enrolments"), "fieldtype": "Data", "width": 220},
		{"fieldname": "later_enquiry", "label": _("From enquiry"), "fieldtype": "Link", "options": "Student Enquiry", "width": 140},
		{"fieldname": "later_counsellor", "label": _("Counsellor"), "fieldtype": "Data", "width": 140},
		{"fieldname": "same_batch", "label": _("Same batch twice"), "fieldtype": "Check", "width": 80},
	]
	students = frappe.db.sql("""select name, student_name, status, creation, enquiry, counsellor,
			right(regexp_replace(ifnull(mobile, ''), '[^0-9]', ''), 10) as k
		from tabStudent where length(regexp_replace(ifnull(mobile, ''), '[^0-9]', '')) >= 10
		order by k, creation""", as_dict=True)
	groups = {}
	for s in students:
		groups.setdefault(s.k, []).append(s)
	dup_names = [s.name for g in groups.values() if len(g) > 1 for s in g]
	enrol = {}
	if dup_names:
		for e in frappe.get_all("Student Batch Enrollment", filters={"student": ["in", dup_names], "docstatus": 1}, fields=["student", "batch", "status", "name"], order_by="creation"):
			enrol.setdefault(e.student, []).append(e)
	counsellor_names = {}
	def cname(user):
		if user and user not in counsellor_names:
			counsellor_names[user] = frappe.db.get_value("User", user, "full_name") or user
		return counsellor_names.get(user, "")
	def fmt(st):
		return ", ".join(f"{e.batch} ({e.status})" for e in enrol.get(st, [])) or _("none")
	rows = []
	for k, g in groups.items():
		if len(g) < 2:
			continue
		keep = g[0]
		keep_batches = {e.batch for e in enrol.get(keep.name, []) if e.status in ("Active", "On Hold")}
		for later in g[1:]:
			later_batches = {e.batch for e in enrol.get(later.name, []) if e.status in ("Active", "On Hold")}
			rows.append({
				"mobile": k, "keep": keep.name, "keep_name": keep.student_name, "keep_created": keep.creation.date(), "keep_enrolments": fmt(keep.name),
				"later": later.name, "later_name": later.student_name, "later_created": later.creation.date(), "later_status": later.status,
				"later_enrolments": fmt(later.name), "later_enquiry": later.enquiry, "later_counsellor": cname(later.counsellor),
				"same_batch": 1 if keep_batches & later_batches else 0,
			})
	rows.sort(key=lambda r: (-r["same_batch"], r["later_created"]), reverse=False)
	return columns, rows
