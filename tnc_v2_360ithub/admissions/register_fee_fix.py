# Copyright (c) 2026, 360ITHub and contributors
"""Fee corrections from TNC's register answers (Jan 2027): set a running enrolment's fee to the figure TNC gave and,
where TNC says more was paid than the system has, enter the missing amount as a receipt.

The fee change itself is the same routine that corrected 204 fees on live on 7 Dec 2026 (cancel the receipts and
payments, amend the enrolment with the new fee, re-enter the same payments on their dates, restore Fee Hold
state). Nothing is sent to students or the face machine.

	bench --site <site> execute tnc_v2_360ithub.admissions.register_fee_fix.run --kwargs "{'path': '/abs/fees.json', 'commit': 0}"

fees.json: {"<biometric id>": {"fee": <final fee>, "paid": <total TNC says is paid>, "mode": "UPI", "date": "YYYY-MM-DD"}}
"""
import json
import frappe
from frappe.utils import cint, flt

TODAY = frappe.utils.nowdate()
HOLD_FIELDS = ["fee_hold", "fee_hold_on", "fee_hold_reason", "fee_hold_msg_pending"]
counts = {}
lines = []
GRACE = 0

def note(group, text):
    counts[group] = counts.get(group, 0) + 1
    lines.append("[" + group + "] " + text)

def money(v):
    return str(flt(v, 2)).replace(".0", "") if flt(v, 2) == int(flt(v, 2)) else str(flt(v, 2))

def find_payments(so_name):
    sis = frappe.db.sql("""select distinct si.name, si.is_return from `tabSales Invoice` si
        join `tabSales Invoice Item` i on i.parent = si.name where si.docstatus = 1 and i.sales_order = %s""", so_name, as_dict=True)
    si_names = [s.name for s in sis] or ["-"]
    pes = frappe.db.sql("""select distinct pe.name, pe.posting_date, pe.paid_amount, pe.payment_type
        from `tabPayment Entry` pe join `tabPayment Entry Reference` r on r.parent = pe.name
        where pe.docstatus = 1 and (r.reference_name = %(so)s or r.reference_name in %(si)s)
        order by pe.posting_date, pe.name""", {"so": so_name, "si": si_names}, as_dict=True)
    return {"sis": sis, "pes": pes}

def make_plan(en, fee, disc):
    if frappe.db.get_value("Sales Order", en.sales_order, "docstatus") != 1:
        return {"problem": "order " + str(en.sales_order) + " is not submitted"}
    found_pay = find_payments(en.sales_order)
    sis = found_pay["sis"]
    pes = found_pay["pes"]
    for s in sis:
        if s.is_return:
            return {"problem": "has a credit note " + s.name}
    si_names = [s.name for s in sis] or ["-"]
    for p in pes:
        if p.payment_type != "Receive":
            return {"problem": p.name + " is not a receipt"}
        other = frappe.db.sql("""select reference_name from `tabPayment Entry Reference` where parent = %(pe)s
            and reference_name != %(so)s and reference_name not in %(si)s""", {"pe": p.name, "so": en.sales_order, "si": si_names}, as_dict=True)
        if other:
            return {"problem": p.name + " also pays " + ", ".join([o.reference_name for o in other])}
    net = flt(fee - disc - flt(en.demo_fee_adjusted), 2)
    if net < 0:
        return {"problem": "fee minus discount minus demo fee is below zero"}
    left = net
    keep = []
    for p in pes:
        amt = flt(min(flt(p.paid_amount), left), 2)
        keep.append([p.name, amt, flt(p.paid_amount)])   # [payment, allocated to the fee, full amount received]
        left = flt(left - amt, 2)
    received = flt(sum([flt(p.paid_amount) for p in pes]), 2)
    kept = flt(sum([k[1] for k in keep]), 2)
    return {"net": net, "received": received, "kept": kept, "keep": keep, "sis": [s.name for s in sis]}

def receipt_invoice(so, amount, pe, posting_date, amended_from):
    # same as the app's Receive Payment receipt: invoice for exactly the amount, billed from the order in proportion
    factor = flt(amount) / flt(so.grand_total) if flt(so.grand_total) else 1
    si = frappe.new_doc("Sales Invoice")
    si.update({
        "customer": so.customer, "company": so.company, "posting_date": posting_date, "set_posting_time": 1, "due_date": posting_date,
        "currency": so.currency, "selling_price_list": so.selling_price_list, "price_list_currency": so.price_list_currency,
        "plc_conversion_rate": so.plc_conversion_rate, "conversion_rate": so.conversion_rate, "ignore_pricing_rule": 1,
        "taxes_and_charges": so.taxes_and_charges, "tax_category": so.tax_category, "place_of_supply": so.get("place_of_supply"),
        "customer_address": so.customer_address, "shipping_address_name": so.shipping_address_name, "contact_person": so.contact_person,
        "cost_center": so.get("cost_center"), "custom_student": so.get("custom_student"),
        "remarks": "Towards " + (", ".join([r.payment_term for r in pe.references if r.payment_term]) or so.name),
        "update_stock": 0, "allocate_advances_automatically": 0, "disable_rounded_total": 1,
    })
    if amended_from:
        si.amended_from = amended_from
    for it in so.items:
        rate = flt(flt(it.rate) * factor, 2)
        si.append("items", {
            "item_code": it.item_code, "item_name": it.item_name, "description": it.item_name + " - fee receipt for " + money(amount),
            "qty": flt(it.qty), "uom": it.uom, "stock_uom": it.stock_uom, "conversion_factor": it.conversion_factor or 1,
            "rate": rate, "price_list_rate": rate,
            "income_account": frappe.db.get_value("Item Default", {"parent": it.item_code, "company": so.company}, "income_account") or frappe.db.get_value("Company", so.company, "default_income_account"),
            "cost_center": it.cost_center or frappe.db.get_value("Company", so.company, "cost_center"),
            "sales_order": so.name, "so_detail": it.name, "delivery_date": it.delivery_date,
            "gst_hsn_code": it.get("gst_hsn_code"), "item_tax_template": it.get("item_tax_template"),
        })
    for t in so.taxes:
        si.append("taxes", {"charge_type": t.charge_type, "account_head": t.account_head, "description": t.description, "rate": t.rate,
            "cost_center": t.cost_center, "included_in_print_rate": t.included_in_print_rate, "row_id": t.row_id})
    if flt(so.discount_amount):
        si.apply_discount_on = so.apply_discount_on or "Net Total"
        si.discount_amount = flt(flt(so.discount_amount) * factor, 2)
    si.run_method("set_missing_values")
    si.run_method("calculate_taxes_and_totals")
    remaining = flt(si.grand_total)
    for ref in pe.references:
        if remaining <= 0.005:
            break
        alloc = flt(min(remaining, flt(ref.allocated_amount)), 2)
        si.append("advances", {"reference_type": "Payment Entry", "reference_name": pe.name, "reference_row": ref.name,
            "advance_amount": flt(ref.allocated_amount), "allocated_amount": alloc, "remarks": pe.remarks})
        remaining = flt(remaining - alloc, 2)
    si.insert(ignore_permissions=True)
    si.submit()
    return si

def repay(so, old, amount):
    # the old payment again as its amendment (same number + "-1"): same date, mode, account, reference
    pe = frappe.call("erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry", dt="Sales Order", dn=so.name, party_amount=amount)
    pe.amended_from = old.name
    pe.mode_of_payment = old.mode_of_payment
    pe.paid_to = old.paid_to
    pe.paid_amount = amount
    pe.received_amount = amount
    pe.posting_date = old.posting_date
    pe.reference_no = old.reference_no
    pe.reference_date = old.reference_date
    pe.remarks = old.remarks
    pe.custom_student = old.get("custom_student") or so.get("custom_student")
    pe.set("references", [])
    remaining = flt(amount)
    for row in sorted(so.payment_schedule, key=lambda x: (str(x.due_date), x.idx)):
        out = flt(row.payment_amount) - flt(row.paid_amount) if row.outstanding is None else flt(row.outstanding)
        if out <= 0.005 or remaining <= 0.005:
            continue
        alloc = flt(min(out, remaining), 2)
        pe.append("references", {"reference_doctype": "Sales Order", "reference_name": so.name, "due_date": row.due_date,
            "payment_term": row.payment_term, "total_amount": flt(so.grand_total), "outstanding_amount": out, "allocated_amount": alloc})
        remaining = flt(remaining - alloc, 2)
    pe.setup_party_account_field()
    pe.set_missing_values()
    pe.paid_amount = amount
    pe.received_amount = amount
    pe.set_amounts()
    pe.insert(ignore_permissions=True)
    pe.submit()
    return pe

def is_overdue(so_name):
    rows = frappe.get_all("Payment Schedule", filters={"parent": so_name, "parenttype": "Sales Order"}, fields=["due_date", "outstanding"])
    for r in rows:
        if flt(r.outstanding) > 0.5 and frappe.utils.getdate(r.due_date) <= frappe.utils.getdate(frappe.utils.add_days(TODAY, -GRACE)):
            return True
    return False

def correct(en, fee, disc, plan):
    old_so = en.sales_order
    student = en.student
    # 1. protect against the automatic Fee Hold (and its WhatsApp) while payments are cancelled / re-entered:
    #    an enrolment already on hold is skipped by the hold check. Real values are put back at the end.
    saved_holds = {}
    for e in frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1}, fields=["name"] + HOLD_FIELDS):
        saved_holds[e.name] = e
        frappe.db.set_value("Student Batch Enrollment", e.name, "fee_hold", 1, update_modified=False)
    # 2. receipts, then payments, then the enrolment (which cancels its order)
    si_for_pe = {}
    for si_name in plan["sis"]:
        si = frappe.get_doc("Sales Invoice", si_name)
        for a in si.advances:
            if a.reference_type == "Payment Entry" and a.reference_name not in si_for_pe:
                si_for_pe[a.reference_name] = si_name
        si.cancel()
    old_pes = {}
    for k in plan["keep"]:
        pe = frappe.get_doc("Payment Entry", k[0])
        old_pes[k[0]] = pe
        pe.cancel()
    so = frappe.get_doc("Sales Order", old_so)
    so.set_total_advance_paid()
    en = frappe.get_doc("Student Batch Enrollment", en.name)
    en.cancel()
    # 3. the amendment with TNC's fee; instalments keep their due dates, amounts scaled to the new total
    new = frappe.copy_doc(en)
    new.amended_from = en.name
    new.sales_order = None
    new.standard_fee = fee
    new.discount_type = "Amount" if disc else None
    new.discount_value = disc
    new.discount_reason = "Corrected to the TNC fee on " + frappe.utils.formatdate(TODAY) + " (was " + money(en.standard_fee) + " - " + money(en.discount_amount) + ")"
    # protected while its payments are re-entered; its real hold state is set at the end
    new.fee_hold = 1
    new.compute_amounts()
    old_rows = list(en.installments)
    total_old = flt(sum([flt(r.amount) for r in old_rows]), 2)
    new.set("installments", [])
    if not old_rows:
        new.first_due_date = new.first_due_date or en.enrollment_date or TODAY
        new.number_of_installments = 1
        new.generate_installments()
    else:
        running = 0
        i = 0
        for r in old_rows:
            if i == len(old_rows) - 1:
                amount = flt(new.net_payable - running, 2)
            else:
                share = flt(r.amount) / total_old if total_old else 1.0 / len(old_rows)
                amount = flt(new.net_payable * share, 2)
            running = flt(running + amount, 2)
            new.append("installments", {"installment_no": i + 1, "due_date": r.due_date, "amount": amount, "description": r.description})
            i = i + 1
        new.number_of_installments = len(old_rows)
    new.insert(ignore_permissions=True)
    new.submit()
    # 4. the payments again, capped at the corrected fee, each with its receipt
    new_so = frappe.get_doc("Sales Order", new.sales_order)
    for k in plan["keep"]:
        if k[2] <= 0:
            continue
        # the full amount received is entered again (money is never dropped); only k[1] is allocated to the fee,
        # any extra stays on the payment as an advance (to refund or adjust)
        pe = repay(new_so, old_pes[k[0]], k[2])
        if k[1] <= 0:
            continue
        new_so = frappe.get_doc("Sales Order", new.sales_order)
        receipt_invoice(new_so, k[1], pe, old_pes[k[0]].posting_date, si_for_pe.get(k[0]))
        new_so = frappe.get_doc("Sales Order", new.sales_order)
    # 5. fee follow-ups move to the corrected order (closed when their instalment is now paid)
    sched = {}
    for ps in frappe.get_all("Payment Schedule", filters={"parent": new_so.name, "parenttype": "Sales Order"}, fields=["payment_term", "outstanding"]):
        sched[ps.payment_term] = flt(ps.outstanding)
    for fu in frappe.get_all("Student Follow-Up", filters={"sales_order": old_so}, fields=["name", "status", "purpose", "payment_term"]):
        frappe.db.set_value("Student Follow-Up", fu.name, "sales_order", new_so.name, update_modified=False)
        if fu.status == "Open" and fu.purpose == "Fee" and fu.payment_term in sched:
            if sched[fu.payment_term] <= 0.5:
                frappe.db.set_value("Student Follow-Up", fu.name, "status", "Closed", update_modified=False)
            else:
                frappe.db.set_value("Student Follow-Up", fu.name, "amount_pending", sched[fu.payment_term], update_modified=False)
    # 6. holds back to their real values; a hold that is no longer due (now fully paid / nothing overdue) is lifted
    for name in saved_holds:
        if name == en.name:
            continue
        h = saved_holds[name]
        frappe.db.set_value("Student Batch Enrollment", name, {"fee_hold": h.fee_hold, "fee_hold_on": h.fee_hold_on, "fee_hold_reason": h.fee_hold_reason, "fee_hold_msg_pending": h.fee_hold_msg_pending}, update_modified=False)
    # the corrected enrolment: on Fee Hold only if the old one was AND something is still overdue;
    # otherwise no hold (the 04:00 hold check decides from tomorrow, as for every student)
    lifted = ""
    h = saved_holds[en.name]
    if frappe.utils.cint(h.fee_hold) and is_overdue(new_so.name):
        frappe.db.set_value("Student Batch Enrollment", new.name, {"fee_hold": 1, "fee_hold_on": h.fee_hold_on, "fee_hold_reason": h.fee_hold_reason, "fee_hold_msg_pending": h.fee_hold_msg_pending}, update_modified=False)
        lifted = " | stays on Fee Hold (still overdue)"
    else:
        frappe.db.set_value("Student Batch Enrollment", new.name, {"fee_hold": 0, "fee_hold_on": None, "fee_hold_reason": None, "fee_hold_msg_pending": 0}, update_modified=False)
        if frappe.utils.cint(h.fee_hold):
            lifted = " | Fee Hold lifted (nothing overdue now)"
    frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Student Batch Enrollment", "reference_name": new.name,
        "content": "Fee corrected to the TNC fee for " + new.batch + ": " + money(fee) + " - " + money(disc) + " = " + money(new.net_payable)
            + ". Was " + money(en.standard_fee) + " - " + money(en.discount_amount) + " = " + money(en.net_payable) + " on " + en.name
            + "; payments on record " + money(plan["received"]) + ", kept " + money(plan["kept"]) + "."}).insert(ignore_permissions=True)
    return new.name + " / " + new.sales_order + lifted


@frappe.whitelist()
def run(path, commit=0, finish=True):
	frappe.only_for(("System Manager",))
	global GRACE, TODAY
	TODAY = frappe.utils.nowdate()
	GRACE = cint(frappe.db.get_single_value("TNC Settings", "fee_hold_grace_days"))
	frappe.flags.tnc_import = True
	spec = json.load(open(path))
	out = {"done": [], "skipped": []}
	from tnc_v2_360ithub.admissions.fees import receive_payment
	from tnc_v2_360ithub.admissions.fee_overview import refresh_hold
	for bio, want in spec.items():
		batch = want.get("batch") or "Achievers Offline Batch"
		st = (frappe.db.get_value("Student", {"biometric_id": str(bio)}, ["name", "student_name"], as_dict=True)
			or frappe.db.get_value("Student", str(bio), ["name", "student_name"], as_dict=True))
		en = st and frappe.db.get_value("Student Batch Enrollment", {"student": st.name, "batch": batch, "docstatus": 1,
			"status": ["in", ["Active", "On Hold"]]}, ["name", "student", "student_name", "sales_order", "standard_fee", "discount_amount",
			"net_payable", "demo_fee_adjusted", "gst_applicable"], as_dict=True)
		if not en or not en.sales_order:
			out["skipped"].append((bio, f"no running {batch} fee order"))
			continue
		fee = flt(want["fee"])
		frappe.db.savepoint("tnc_fee_fix")
		try:
			gst = cint(en.gst_applicable)
			if gst:
				frappe.db.set_value("Student Batch Enrollment", en.name, "gst_applicable", 0, update_modified=False)
			std = max(flt(en.standard_fee), fee + flt(en.demo_fee_adjusted))
			disc = flt(std - fee - flt(en.demo_fee_adjusted), 2)
			result = "fee already correct"
			if abs(flt(frappe.db.get_value("Sales Order", en.sales_order, "grand_total")) - fee) > 0.5 or gst:
				plan = make_plan(en, std, disc)
				if plan.get("problem"):
					raise frappe.ValidationError(plan["problem"])
				result = correct(en, std, disc, plan)
			new_en = frappe.db.get_value("Student Batch Enrollment", {"student": st.name, "batch": batch, "docstatus": 1,
				"status": ["in", ["Active", "On Hold"]]}, ["name", "sales_order"], as_dict=True)
			so = frappe.get_doc("Sales Order", new_en.sales_order)
			paid_now = flt(so.advance_paid)
			extra = flt(flt(want.get("paid", paid_now)) - paid_now, 2)
			if extra > 0.5:
				receive_payment(so.name, extra, want.get("mode") or "UPI", reference_no=f"Register {bio}", reference_date=want.get("date") or TODAY,
					posting_date=want.get("date") or TODAY, remarks="Payment as per TNC's register (Jan 2027)")
			refresh_hold(enrollment=new_en.name, notify=False)
			so.reload()
			adv = frappe.db.sql("""select ifnull(sum(unallocated_amount), 0) from `tabPayment Entry` where docstatus = 1 and party = %s""", so.customer)[0][0]
			out["done"].append((bio, st.student_name, result, "fee", flt(so.grand_total), "paid", flt(so.advance_paid), "extra paid (advance)", flt(adv)))
		except Exception as ex:
			frappe.db.rollback(save_point="tnc_fee_fix")
			out["skipped"].append((bio, st.student_name, f"{type(ex).__name__}: {str(ex)[:200]}"))
	frappe.flags.tnc_import = False
	if finish:
		if cint(commit):
			frappe.db.commit()
		else:
			frappe.db.rollback()
	out["notes"] = lines[-20:]
	return out
