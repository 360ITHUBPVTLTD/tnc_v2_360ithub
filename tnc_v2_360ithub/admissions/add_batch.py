"""Student > Add to another batch: the one way a student who is already running in a batch gets one more
(TNC, 9 Dec 2026: an Advance Live student is also given High Yield, usually free).

A person is entered once: one enquiry, one student. Another batch is never a new enquiry or a second
student; it is one more admission on the same student, made here after the counsellor answers
"Extra fee for this batch?" and confirms. No = free: the fee is fully waived with the reason, no fee
order, so no reminders and no Fee Hold. Yes = the batch fee with discount and instalments, as at Admit.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from tnc_v2_360ithub.admissions.admit import can_admit, check_can_admit
from tnc_v2_360ithub.tnc_v2.doctype.student_batch_enrollment.student_batch_enrollment import needs_email, running_enrolments, same_person, set_student_email, student_email


@frappe.whitelist()
def options(student):
	"""For the dialog: the person's running admissions and the batches still open to them."""
	doc = frappe.get_doc("Student", student)
	doc.check_permission("read")
	running = running_enrolments(same_person(student))
	for r in running:
		r.net_payable = flt(frappe.db.get_value("Student Batch Enrollment", r.name, "net_payable"))
	taken = [r.batch for r in running]
	batches = frappe.get_all("Student Batch", filters={"status": ["!=", "Completed"], "name": ["not in", taken or [""]]},
		fields=["name", "course_name", "mode", "standard_fee", "starting_date", "actual_ending_date"], order_by="name")
	for b in batches:
		b.email_required = b.mode in ("Online", "Hybrid")
	return {"student_name": doc.student_name, "mobile": doc.mobile, "email": student_email(student), "running": running, "batches": batches, "can_admit": can_admit()}


@frappe.whitelist()
def add(student, batch, extra_fee, free_reason=None, discount_type=None, discount_value=0, discount_reason=None,
	number_of_installments=1, first_due_date=None, installment_gap_days=30, email=None):
	"""One more submitted admission for a student who is already running in another batch."""
	check_can_admit()
	doc = frappe.get_doc("Student", student)
	doc.check_permission("write")
	if not batch:
		frappe.throw(_("Please choose the batch."))
	if frappe.db.get_value("Student Batch", batch, "status") == "Completed":
		frappe.throw(_("Batch {0} is completed.").format(batch))
	if extra_fee not in ("Yes", "No"):
		frappe.throw(_("Please answer: extra fee for this batch, Yes or No."))
	free = extra_fee == "No"
	free_reason = (free_reason or "").strip()
	if free and not free_reason:
		frappe.throw(_("Please give the reason this batch is free."))
	if not running_enrolments(same_person(student)):
		frappe.throw(_("{0} is not in a running batch. Use Enrol in Batch.").format(doc.student_name))

	if needs_email(batch) and not student_email(student) and not (email or "").strip():
		frappe.throw(_("{0} is an online batch: please enter the student's email (the Google account used to join the class).").format(batch), title=_("Email required"))
	set_student_email(student, email)

	by = frappe.utils.get_fullname(frappe.session.user)
	en = frappe.get_doc({"doctype": "Student Batch Enrollment", "student": student, "batch": batch, "enrollment_date": nowdate(),
		"number_of_installments": 1 if free else max(cint(number_of_installments), 1),
		"installment_gap_days": cint(installment_gap_days) or 30, "first_due_date": first_due_date or nowdate()})
	if free:
		# the whole batch fee is waived: kept on record as fee minus a full discount with the reason
		en.flags.free_admission = True
		en.discount_type = "Amount"
		en.discount_value = flt(frappe.db.get_value("Student Batch", batch, "standard_fee"))
		en.discount_reason = _("Free: {0}").format(free_reason)
		en.remarks = _("Added to another batch from the Student page by {0}. No fee: {1}").format(by, free_reason)
	else:
		en.discount_type = discount_type or None
		en.discount_value = flt(discount_value) if discount_type else 0
		en.discount_reason = discount_reason if discount_type else None
		en.remarks = _("Added to another batch from the Student page by {0}, with fee.").format(by)
	en.flags.additional_batch = True
	en.flags.regenerate = True
	en.insert()
	en.submit()
	en.reload()
	doc.add_comment("Info", _("Added to {0} ({1}) by {2}: {3}.").format(batch, en.name, by,
		_("free, {0}").format(free_reason) if free else _("fee {0}").format(frappe.format_value(en.net_payable, {"fieldtype": "Currency"}))))
	return {"enrollment": en.name, "batch": batch, "net_payable": flt(en.net_payable), "sales_order": en.sales_order, "free": free}
