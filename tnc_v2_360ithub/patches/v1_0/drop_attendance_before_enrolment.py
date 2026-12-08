"""Student Attendance rows dated before the student's enrolment date were written by the
November 2026 rebuild of past days (and by late timesheets): every current student was marked
Absent for class days before their admission, and those days fed the Attendance Hold counter,
so a student admitted on 1 Dec showed 8 consecutive absences and was held again after every
release (TNC call, 3 Dec 2026). Remove those rows and recount, without creating new holds."""
import frappe
from frappe.utils import cint


def execute():
	rows = frappe.db.sql("""select a.name, a.enrollment from `tabStudent Attendance` a
		join `tabStudent Batch Enrollment` e on e.name = a.enrollment
		where e.enrollment_date is not null and a.date < e.enrollment_date""", as_dict=True)
	for i, r in enumerate(rows, 1):
		frappe.delete_doc("Student Attendance", r.name, ignore_permissions=True, force=True)
		if i % 500 == 0:
			frappe.db.commit()
	frappe.db.commit()
	from tnc_v2_360ithub.attendance.daily import consecutive_absences
	fixed = 0
	for e in frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, fields=["name", "consecutive_absences"]):
		n = consecutive_absences(e.name)
		if n != cint(e.consecutive_absences):
			frappe.db.set_value("Student Batch Enrollment", e.name, "consecutive_absences", n, update_modified=False)
			fixed += 1
	frappe.db.commit()
	print(f"drop_attendance_before_enrolment: removed {len(rows)} rows, recounted {fixed} enrolments")
