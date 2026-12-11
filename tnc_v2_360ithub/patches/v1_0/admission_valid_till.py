"""Admission validity (TNC, 11 Dec 2026): Valid Till = admission date + TNC Settings months (12) on every
existing admission. A free extra batch takes the date of the paid admission of the same person."""
import frappe
from frappe.utils import flt


def execute():
	if not frappe.db.get_single_value("TNC Settings", "admission_validity_months"):
		frappe.db.set_single_value("TNC Settings", "admission_validity_months", 12)
	from tnc_v2_360ithub.tnc_v2.doctype.student_batch_enrollment.student_batch_enrollment import valid_till_for
	rows = frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1, "valid_till": ["is", "not set"]},
		fields=["name", "student", "enrollment_date", "creation", "sales_order", "net_payable", "fees_outside_system"])
	free = []
	for r in rows:
		if not r.sales_order and not flt(r.net_payable) and not r.fees_outside_system:
			free.append(r)
			continue
		frappe.db.set_value("Student Batch Enrollment", r.name, "valid_till", valid_till_for(r.enrollment_date or r.creation), update_modified=False)
	for r in free:
		paid = frappe.db.sql("""select max(valid_till) from `tabStudent Batch Enrollment` where student = %s and docstatus = 1 and name != %s
			and status in ('Active', 'On Hold') and valid_till is not null""", (r.student, r.name))[0][0]
		frappe.db.set_value("Student Batch Enrollment", r.name, "valid_till", paid or valid_till_for(r.enrollment_date or r.creation), update_modified=False)
