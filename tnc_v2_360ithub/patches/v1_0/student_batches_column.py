"""Student list > Batch column (TNC, 9 Dec 2026): fill Student.batches for the existing students."""
import frappe


def execute():
	from tnc_v2_360ithub.tnc_v2.doctype.student.student import set_student_batches
	for s in frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1}, pluck="student", distinct=True):
		set_student_batches(s)
