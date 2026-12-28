"""A class filed more than once (same batch, date, subject at an overlapping time: one teacher saving it on
5 timesheets, TNC 25 Dec 2026) was stored as 5 classes on every student's day. class_windows now keeps it
once; this rewrites the stored days that carried the duplicates. Rows only: holds are not touched here and
no message is sent (the nightly run recounts holds as usual)."""
import frappe
from frappe.utils import cint, getdate, nowdate


def execute():
	from tnc_v2_360ithub.attendance.daily import (ENROLMENT_FILTERS, _before_enrolment, _punches, batches_with_class,
		consecutive_absences, is_online, write_row)
	pairs = frappe.db.sql("""
		select distinct ts1.date, a1.batch
		from `tabActivities` a1 join `tabTeachers Timesheet` ts1 on ts1.name = a1.parent
		join `tabActivities` a2 on a2.batch = a1.batch and ifnull(a2.subject, '') = ifnull(a1.subject, '') and a2.name != a1.name
		join `tabTeachers Timesheet` ts2 on ts2.name = a2.parent and ts2.date = ts1.date
		where ts1.docstatus < 2 and ts2.docstatus < 2 and ifnull(a1.batch, '') != ''
			and a1.from_time is not null and a1.to_time is not null and a2.from_time is not null and a2.to_time is not null
			and a1.from_time < a2.to_time and a2.from_time < a1.to_time and ts1.date <= %s""", getdate(nowdate()), as_dict=True)
	fixed = 0
	for p in pairs:
		for b in batches_with_class(p.date):
			if b.name != p.batch:
				continue
			for e in frappe.get_all("Student Batch Enrollment", filters=dict(ENROLMENT_FILTERS, batch=b.name),
					fields=["name", "student", "student_name", "status", "fee_hold", "fee_hold_on", "enrollment_date"]):
				if _before_enrolment(e, p.date) or not frappe.db.exists("Student Attendance", {"enrollment": e.name, "date": p.date}):
					continue
				write_row(e, b, p.date, _punches(e.student, p.date, is_online(b), b.name))
				n = consecutive_absences(e.name)
				if n != cint(frappe.db.get_value("Student Batch Enrollment", e.name, "consecutive_absences")):
					frappe.db.set_value("Student Batch Enrollment", e.name, "consecutive_absences", n, update_modified=False)
				fixed += 1
		frappe.db.commit()
	print(f"days with a duplicate class: {len(pairs)} | student days rewritten: {fixed}")
