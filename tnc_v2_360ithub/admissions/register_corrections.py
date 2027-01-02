# Copyright (c) 2026, 360ITHub and contributors
"""One-off corrections to students already in the system, from TNC's answers to the register check (Jan 2027).
Runs after admissions.import_register. Nothing is sent to the face machine or by WhatsApp.

	bench --site <site> execute tnc_v2_360ithub.admissions.register_corrections.run --kwargs "{'path': '/abs/corrections.json', 'commit': 0}"

corrections.json:
	{"mobiles": {"<biometric id>": "<10-digit mobile>"},          # TNC's correct mobile
	 "rename": {"<biometric id>": "<name>"},
	 "lower_fee": {"<biometric id>": <new final fee>},             # only ever LOWERS a fee, never below what is paid
	 "leave_batch": {"<student id>": "<batch>"},                   # enrolment set Left (the student is in another batch)
	 "move_admission": {"<student id>": ["<from batch>", "<to batch>"]}}  # cancel the from-batch admission and move its
	                                                                   # payments (same date, mode) to the to-batch fee
"""
import json
import re

import frappe
from frappe.utils import cint, flt

REMARK = "Corrected from TNC's register check (Jan 2027)."


def _m10(v):
	return re.sub(r"\D", "", v or "")[-10:]


def _running_any(student):
	return frappe.db.exists("Student Batch Enrollment", {"student": student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]})


def _student(bio):
	return frappe.db.get_value("Student", {"biometric_id": str(bio)}, ["name", "student_name", "mobile"], as_dict=True)


def _lower_fee(student, new_fee, out):
	"""Reduce the fee order of the student's running Achievers enrolment to new_fee: the last unpaid instalments
	are reduced first. Never below what is already received; never raised."""
	from tnc_v2_360ithub.admissions.fee_overview import _rows, refresh_hold
	rows = [r for r in _rows() if r.student == student.name and r.batch == "Achievers Offline Batch"]
	if not rows:
		out["skipped"].append((student.student_name, "no running Achievers fee order"))
		return
	r = rows[0]
	cut = flt(flt(r.total) - flt(new_fee), 2)
	if cut <= 0.5:
		out["skipped"].append((student.student_name, f"fee already {r.total}, not lowered to {new_fee}"))
		return
	if flt(new_fee) < flt(r.paid) - 0.5:
		out["skipped"].append((student.student_name, f"new fee {new_fee} is below the {r.paid} already paid"))
		return
	so = frappe.get_doc("Sales Order", r.sales_order)
	sched = sorted(so.payment_schedule, key=lambda x: (str(x.due_date), x.idx), reverse=True)
	unpaid = sum(flt(x.payment_amount) - flt(x.paid_amount) for x in sched)
	if unpaid + 0.5 < cut:
		out["skipped"].append((student.student_name, f"only {unpaid} unpaid in the instalments, cannot remove {cut}"))
		return
	# the order's item rate is lowered by the amendment-free route ERPNext offers for submitted orders
	from erpnext.controllers.accounts_controller import update_child_qty_rate
	item = so.items[0]
	new_rate = flt(flt(item.rate) - cut / flt(item.qty or 1), 2)
	update_child_qty_rate("Sales Order", json.dumps([{"docname": item.name, "item_code": item.item_code, "qty": item.qty, "rate": new_rate,
		"conversion_factor": item.conversion_factor or 1, "uom": item.uom}]), so.name)
	so.reload()
	# payment schedule: take the cut from the latest unpaid instalments; a fully cut instalment is removed
	left = cut
	for x in sorted(so.payment_schedule, key=lambda x: (str(x.due_date), x.idx), reverse=True):
		if left <= 0.005:
			break
		free = flt(flt(x.payment_amount) - flt(x.paid_amount), 2)
		take = min(free, left)
		if take > 0:
			frappe.db.set_value("Payment Schedule", x.name, {"payment_amount": flt(x.payment_amount - take, 2), "outstanding": flt(free - take, 2)}, update_modified=False)
			left = flt(left - take, 2)
	total = flt(so.grand_total)
	for x in frappe.get_all("Payment Schedule", filters={"parent": so.name, "parenttype": "Sales Order"}, fields=["name", "payment_amount"]):
		frappe.db.set_value("Payment Schedule", x.name, "invoice_portion", flt(x.payment_amount) * 100 / total if total else 0, update_modified=False)
	en = frappe.get_doc("Student Batch Enrollment", r.name)
	frappe.db.set_value("Student Batch Enrollment", en.name, {"net_payable": new_fee, "discount_amount": flt(en.standard_fee) - flt(new_fee) - flt(en.demo_fee_adjusted)}, update_modified=False)
	en.add_comment("Info", f"Fee lowered from {r.total} to {new_fee}. {REMARK}")
	refresh_hold(enrollment=en.name, notify=False)
	out["fees_lowered"].append((student.student_name, r.total, new_fee))


@frappe.whitelist()
def run(path, commit=0, finish=True):
	frappe.only_for(("System Manager",))
	c = json.load(open(path))
	frappe.flags.tnc_import = True
	out = {"mobiles": [], "renamed": [], "fees_lowered": [], "left_batch": [], "skipped": []}
	for bio, mob in (c.get("mobiles") or {}).items():
		s = _student(bio)
		if not s:
			out["skipped"].append((bio, "no student with this Biometric ID"))
			continue
		if _m10(s.mobile) == _m10(mob):
			continue
		other = frappe.db.sql("""select name, student_name from `tabStudent` where name != %s and right(regexp_replace(ifnull(mobile, ''), '[^0-9]', ''), 10) = %s""",
			(s.name, _m10(mob)), as_dict=True)
		if other:
			out["skipped"].append((s.student_name, f"mobile {mob} already belongs to {other[0].student_name} ({other[0].name})"))
			continue
		frappe.db.set_value("Student", s.name, "mobile", _m10(mob))
		frappe.get_doc("Student", s.name).add_comment("Info", f"Mobile changed from {s.mobile} to {_m10(mob)}. {REMARK}")
		out["mobiles"].append((bio, s.student_name, s.mobile, _m10(mob)))
	# a register number that is no longer a Biometric ID (cancelled admission, moved online, same student under a
	# newer number): kept on the student as Old Registration No., so it counts as used and is searchable
	for student, number in (c.get("old_numbers") or {}).items():
		if not frappe.db.exists("Student", student):
			out["skipped"].append((student, "no such student"))
			continue
		cur = (frappe.db.get_value("Student", student, "old_registration_no") or "").strip()
		if cur and cur != str(number):
			out["skipped"].append((student, f"already has old number {cur}, not {number}"))
			continue
		if not cur:
			frappe.db.set_value("Student", student, "old_registration_no", str(number), update_modified=False)
			out.setdefault("old_numbers", []).append((student, number))
	# admissions TNC cancelled: the student has no running batch, so the student is Discontinued (not counted as current)
	for student in (c.get("discontinue") or []):
		if frappe.db.exists("Student", student) and not _running_any(student):
			frappe.db.set_value("Student", student, "status", "Discontinued", update_modified=False)
			frappe.get_doc("Student", student).add_comment("Info", f"Discontinued: admission cancelled. {REMARK}")
			out.setdefault("discontinued", []).append(student)
	for bio, name in (c.get("rename") or {}).items():
		s = _student(bio)
		if s and s.student_name != name:
			frappe.db.set_value("Student", s.name, "student_name", name)
			out["renamed"].append((bio, s.student_name, name))
	for bio, fee in (c.get("lower_fee") or {}).items():
		s = _student(bio)
		if not s:
			out["skipped"].append((bio, "no student"))
			continue
		frappe.db.savepoint("tnc_fee")
		try:
			_lower_fee(s, flt(fee), out)
		except Exception as ex:
			frappe.db.rollback(save_point="tnc_fee")
			out["skipped"].append((s.student_name, f"{type(ex).__name__}: {str(ex)[:150]}"))
	for student, batch in (c.get("leave_batch") or {}).items():
		for e in frappe.get_all("Student Batch Enrollment", filters={"student": student, "batch": batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="name"):
			others = frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]], "name": ["!=", e]}, pluck="batch")
			if not others:
				out["skipped"].append((student, f"not left from {batch}: no other running batch"))
				continue
			frappe.db.set_value("Student Batch Enrollment", e, {"status": "Left", "fee_hold": 0}, update_modified=False)
			frappe.get_doc("Student Batch Enrollment", e).add_comment("Info", f"Left {batch}: TNC confirmed the student is in {', '.join(others)}. {REMARK}")
			out["left_batch"].append((student, batch, others))
		from tnc_v2_360ithub.tnc_v2.doctype.student.student import set_student_batches
		set_student_batches(student)
	for student, pair in (c.get("move_admission") or {}).items():
		frappe.db.savepoint("tnc_move")
		try:
			out.setdefault("moved", []).append(_move_admission(student, pair[0], pair[1]))
		except Exception as ex:
			frappe.db.rollback(save_point="tnc_move")
			out["skipped"].append((student, f"move {pair[0]} -> {pair[1]}: {type(ex).__name__}: {str(ex)[:150]}"))
	frappe.flags.tnc_import = False
	if finish:
		if cint(commit):
			frappe.db.commit()
		else:
			frappe.db.rollback()
	return out


def _move_admission(student, from_batch, to_batch):
	"""TNC: the student belongs only in to_batch. The from_batch admission is cancelled (receipts, payments, the
	enrolment and its order) and every payment is entered again on the to_batch order with the same date and mode."""
	from tnc_v2_360ithub.admissions.register_fee_fix import find_payments, repay, receipt_invoice
	from tnc_v2_360ithub.admissions.fee_overview import refresh_hold
	src = frappe.db.get_value("Student Batch Enrollment", {"student": student, "batch": from_batch, "docstatus": 1}, ["name", "sales_order"], as_dict=True)
	dst = frappe.db.get_value("Student Batch Enrollment", {"student": student, "batch": to_batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]},
		["name", "sales_order"], as_dict=True)
	if not src or not dst or not dst.sales_order:
		frappe.throw("both admissions are needed, the target with a fee order")
	pays = find_payments(src.sales_order) if src.sales_order else {"sis": [], "pes": []}
	si_for_pe = {}
	for s_ in pays["sis"]:
		si = frappe.get_doc("Sales Invoice", s_.name)
		for a in si.advances:
			if a.reference_type == "Payment Entry":
				si_for_pe.setdefault(a.reference_name, si.name)
		si.cancel()
	old = []
	for p in pays["pes"]:
		pe = frappe.get_doc("Payment Entry", p.name)
		old.append(pe)
		pe.cancel()
	en = frappe.get_doc("Student Batch Enrollment", src.name)
	en.flags.ignore_permissions = True
	en.cancel()
	moved = 0
	for pe in old:
		so = frappe.get_doc("Sales Order", dst.sales_order)
		new_pe = repay(so, pe, flt(pe.paid_amount))
		so = frappe.get_doc("Sales Order", dst.sales_order)
		receipt_invoice(so, min(flt(pe.paid_amount), flt(so.grand_total)), new_pe, pe.posting_date, si_for_pe.get(pe.name))
		moved += flt(pe.paid_amount)
	frappe.get_doc("Student Batch Enrollment", dst.name).add_comment("Info", f"{moved} moved from the cancelled {from_batch} admission {src.name}. {REMARK}")
	refresh_hold(enrollment=dst.name, notify=False)
	from tnc_v2_360ithub.tnc_v2.doctype.student.student import set_student_batches
	set_student_batches(student)
	so = frappe.db.get_value("Sales Order", dst.sales_order, ["grand_total", "advance_paid"], as_dict=True)
	return (student, from_batch, "cancelled", to_batch, "fee", flt(so.grand_total), "paid", flt(so.advance_paid))
