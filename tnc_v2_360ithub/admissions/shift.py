# Copyright (c) 2026, 360ITHub and contributors
"""Student > Shift to next batch (TNC, 3 and 11 Dec 2026).

A student who joined late continues in the next batch of the same course without paying again,
as long as the admission is valid (Valid Till = admission date + TNC Settings months, never
extended by a shift). The old admission closes as Shifted; a new admission in the new batch
takes over the same fee, discount, instalments and fee order, so what was pending stays pending
and nothing is charged twice. Attendance already recorded stays on the old admission; from the
shift on, attendance and the Google Meet guest list follow the new batch. After Valid Till the
student finishes the batch they are in; a further batch needs a new admission with a fee."""
import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from tnc_v2_360ithub.admissions.admit import check_can_admit, can_admit
from tnc_v2_360ithub.tnc_v2.doctype.student_batch_enrollment.student_batch_enrollment import running_enrolments, same_person

COPY = ("standard_fee", "discount_type", "discount_value", "discount_amount", "discount_reason", "demo_fee_adjusted", "net_payable",
	"gst_applicable", "taxes_and_charges", "fees_outside_system", "number_of_installments", "first_due_date", "installment_gap_days",
	"fee_hold", "fee_hold_on", "fee_hold_reason", "fee_hold_msg_pending")


def _is_free(e):
	"""A batch given free (Add to another batch > No fee): nothing to pay, no order, not an import."""
	return not e.sales_order and not flt(e.net_payable) and not e.fees_outside_system


def later_batches(batch):
	"""Every batch that continues `batch` (Student Batch > Next batch of), directly or further down the line:
	Advance Live 12.0 -> 13.0 -> 14.0. Several online batches share one course, so the link is set by TNC
	on the new batch, never guessed from the course."""
	found, todo = [], [batch]
	while todo:
		kids = frappe.get_all("Student Batch", filters={"previous_batch": ["in", todo]}, pluck="name")
		kids = [k for k in kids if k not in found and k != batch]
		found += kids
		todo = kids
	return found


def _next_batches(e, taken):
	"""Open (not Completed) batches that continue this admission's batch, the student is not already in."""
	names = [n for n in later_batches(e.batch) if n not in taken]
	if not names:
		return []
	return frappe.get_all("Student Batch", filters={"name": ["in", names], "status": ["!=", "Completed"]},
		fields=["name", "batch_name", "mode", "starting_date", "actual_ending_date", "status"], order_by="starting_date asc")


@frappe.whitelist()
def options(student):
	"""For the Shift dialog: each running admission, whether it is still valid, and the batches it can move to."""
	frappe.has_permission("Student", "read", student, throw=True)
	running = running_enrolments(same_person(student))
	taken = {r.batch for r in running}
	today = getdate(nowdate())
	out = []
	for r in running:
		e = frappe.db.get_value("Student Batch Enrollment", r.name, ["name", "batch", "course", "status", "valid_till", "enrollment_date",
			"sales_order", "net_payable", "fees_outside_system"], as_dict=True)
		e.free = _is_free(e)
		e.expired = bool(e.valid_till and getdate(e.valid_till) < today)
		e.next_batches = _next_batches(e, taken)
		e.pending = 0
		if e.sales_order:
			so = frappe.db.get_value("Sales Order", e.sales_order, ["grand_total", "rounded_total", "advance_paid"], as_dict=True) or {}
			e.pending = max(flt((so.get("rounded_total") or so.get("grand_total") or 0)) - flt(so.get("advance_paid")), 0)
		out.append(e)
	return {"admissions": out, "can_admit": can_admit(), "any_next": any(x.next_batches for x in out)}


@frappe.whitelist()
def shift(enrollment, batch, also=None):
	"""Shift one admission to `batch`; `also` = [{"enrollment", "batch"}] shifts free batches with it
	(e.g. the High Yield given free with Advance Live). Returns the new admissions."""
	check_can_admit()
	if isinstance(also, str):
		also = frappe.parse_json(also)
	done = [_shift_one(enrollment, batch)]
	for x in also or []:
		if x.get("enrollment") and x.get("batch"):
			done.append(_shift_one(x["enrollment"], x["batch"], free_only=True))
	return done


def _shift_one(enrollment, batch, free_only=False):
	old = frappe.get_doc("Student Batch Enrollment", enrollment)
	frappe.has_permission("Student", "write", old.student, throw=True)
	if old.docstatus != 1 or old.status not in ("Active", "On Hold"):
		frappe.throw(_("{0} is {1}; only a running admission can be shifted.").format(old.name, old.status if old.docstatus == 1 else _("not submitted")))
	if free_only and not _is_free(old):
		frappe.throw(_("{0} is not a free batch; shift it on its own.").format(old.name))
	b = frappe.db.get_value("Student Batch", batch, ["name", "course", "status"], as_dict=True)
	if not b:
		frappe.throw(_("Batch {0} not found").format(batch))
	if batch not in later_batches(old.batch):
		frappe.throw(_("{0} is not a next batch of {1}. On the new batch, set 'Next batch of' = {1}; for a different kind of batch use Add to another batch.").format(batch, old.batch))
	if b.status == "Completed":
		frappe.throw(_("{0} is Completed.").format(batch))
	if batch == old.batch:
		frappe.throw(_("The student is already in {0}.").format(batch))
	if not old.valid_till:
		old.db_set("valid_till", _default_valid_till(old), update_modified=False)
	if getdate(old.valid_till) < getdate(nowdate()):
		frappe.throw(_("This admission was valid till {0}. The validity is over: the student can finish {1}, and a new batch needs a new admission with a fee.").format(
			frappe.format_value(old.valid_till, {"fieldtype": "Date"}), old.batch), title=_("Validity ended"))

	new = frappe.new_doc("Student Batch Enrollment")
	new.update({"student": old.student, "batch": batch, "enrollment_date": nowdate(), "enrollment_type": "Batch Change",
		"previous_enrollment": old.name, "valid_till": old.valid_till, "sales_order": old.sales_order,
		"remarks": _("Shifted from {0} ({1}). Same fee and fee order; no new fee.").format(old.batch, old.name)})
	for f in COPY:
		new.set(f, old.get(f))
	for r in old.installments:
		new.append("installments", {"installment_no": r.installment_no, "due_date": r.due_date, "amount": r.amount, "description": r.description})
	new.flags.shift = True
	new.flags.type_confirmed = True
	new.flags.additional_batch = True  # the other running batches of the person (e.g. a free High Yield) are not a conflict
	new.flags.ignore_permissions = True

	order = old.sales_order
	# close the old one first, so the person is never running in the same batch line twice
	old.db_set({"status": "Shifted", "sales_order": None, "fee_hold": 0, "fee_hold_msg_pending": 0}, update_modified=False)
	new.insert()
	new.submit()
	if order:
		frappe.db.set_value("Sales Order", order, {"custom_student_batch_enrollment": new.name, "custom_student_batch": batch}, update_modified=False)
	old.add_comment("Info", _("Shifted to {0} ({1}) by {2}. The fee order {3} moved with it.").format(
		batch, new.name, frappe.utils.get_fullname(frappe.session.user), order or _("(none)")))
	frappe.get_doc("Student", old.student).add_comment("Info", _("Shifted from {0} to {1} ({2} → {3}), valid till {4}.").format(
		old.batch, batch, old.name, new.name, frappe.format_value(old.valid_till, {"fieldtype": "Date"})))
	from tnc_v2_360ithub.meet import queue_guest_sync
	from tnc_v2_360ithub.tnc_v2.doctype.student.student import set_student_batches
	queue_guest_sync(old.batch)
	set_student_batches(old.student)
	return {"from": old.name, "from_batch": old.batch, "enrollment": new.name, "batch": batch, "valid_till": old.valid_till, "sales_order": new.sales_order}


def _default_valid_till(e):
	from tnc_v2_360ithub.tnc_v2.doctype.student_batch_enrollment.student_batch_enrollment import valid_till_for
	return valid_till_for(e.enrollment_date or e.creation)


def first_admission_date(e):
	"""The date the student was first admitted: a shifted admission goes back along Shifted from ... to the first one."""
	seen = set()
	while e and e.name not in seen:
		seen.add(e.name)
		prev = e.previous_enrollment and frappe.db.get_value("Student Batch Enrollment", e.previous_enrollment,
			["name", "enrollment_date", "creation", "previous_enrollment", "status"], as_dict=True)
		if not (prev and prev.status == "Shifted" and (e.remarks or "").startswith("Shifted from")):
			break
		prev.remarks = frappe.db.get_value("Student Batch Enrollment", prev.name, "remarks")
		e = prev
	return e.enrollment_date or e.creation


def recompute_valid_till():
	"""Every submitted admission: Valid Till = first admission date + TNC Settings months. A free extra batch
	takes the date of the person's paid running admission. Returns how many changed."""
	from tnc_v2_360ithub.tnc_v2.doctype.student_batch_enrollment.student_batch_enrollment import valid_till_for
	rows = frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1},
		fields=["name", "student", "enrollment_date", "creation", "previous_enrollment", "remarks", "status", "valid_till", "sales_order", "net_payable", "fees_outside_system"])
	changed, free = 0, []
	for r in rows:
		if _is_free(r):
			free.append(r)
			continue
		v = valid_till_for(first_admission_date(r))
		if str(v) != str(r.valid_till):
			frappe.db.set_value("Student Batch Enrollment", r.name, "valid_till", v, update_modified=False)
			changed += 1
	for r in free:
		paid = frappe.db.sql("""select max(valid_till) from `tabStudent Batch Enrollment` where student = %s and docstatus = 1 and name != %s
			and status in ('Active', 'On Hold') and ifnull(sales_order, '') != '' and valid_till is not null""", (r.student, r.name))[0][0]
		v = paid or valid_till_for(first_admission_date(r))
		if str(v) != str(r.valid_till):
			frappe.db.set_value("Student Batch Enrollment", r.name, "valid_till", v, update_modified=False)
			changed += 1
	return changed
