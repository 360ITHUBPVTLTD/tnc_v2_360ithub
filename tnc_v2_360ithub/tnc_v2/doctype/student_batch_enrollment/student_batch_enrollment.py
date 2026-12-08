# Copyright (c) 2026, 360ITHub and contributors
# For license information, please see license.txt
"""Student Batch Enrollment: this Student in this Batch. Submitting it IS the
admission: exactly one standard Sales Order is created for the Student's Customer,
one line (the course fee item) at the batch fee, the discount applied at order
level, GST if ticked, and the instalments as the order's Payment Schedule.
The Sales Order is the commitment record; paid / pending live there (ADR-0006)."""
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, flt, getdate, nowdate

from tnc_v2_360ithub.admissions.setup import ensure_fee_item, payment_term_for

DEFAULT_GST_TEMPLATE = "Output GST In-state - 3"


class StudentBatchEnrollment(Document):
	# ---- amounts -------------------------------------------------------------
	def validate(self):
		self.set_batch_window()
		if self.fees_outside_system:
			# enrolled before this system: no order, no instalments, amounts kept at zero
			self.discount_type = None; self.discount_value = 0; self.discount_amount = 0
			self.demo_fee_adjusted = 0; self.net_payable = 0; self.gst_applicable = 0; self.taxes_and_charges = None
			self.set("installments", []); self.number_of_installments = 0
		else:
			self.compute_amounts()
			if not self.installments or self.flags.regenerate:
				self.generate_installments()
			self.validate_installments()
		self.validate_hold()
		if self.gst_applicable and not self.taxes_and_charges:
			self.taxes_and_charges = DEFAULT_GST_TEMPLATE if frappe.db.exists("Sales Taxes and Charges Template", DEFAULT_GST_TEMPLATE) else None
		self.suggest_admission_type()
		if self.enrollment_type == "New Admission":
			self.previous_enrollment = None
		if self.status != "On Hold":
			self.hold_reason = None; self.hold_type = None; self.hold_on = None
		if not self.is_new() or self.docstatus == 0:
			self.block_duplicate_ongoing()

	def validate_hold(self):
		"""A hold needs a type; releasing one needs remarks (why); any staff member who can open the
		enrolment may release it (TNC, 26 Nov 2026: no role restriction). Who released it is on the timeline."""
		before = self.get_doc_before_save()
		if self.status == "On Hold":
			if not self.hold_type:
				frappe.throw(_("Please choose the Hold Type."))
			if not self.hold_on:
				self.hold_on = nowdate()
		elif before and before.status == "On Hold":
			if not (self.remarks or "").strip() or (self.remarks or "").strip() == (before.remarks or "").strip():
				frappe.throw(_("Please write in Remarks why the hold is released."))
			self.consecutive_absences = 0
			if before.hold_type == "Attendance":
				# the count starts afresh after a release; without this the next attendance run
				# re-counted the same old Absent days and held the student again (TNC, 3 Dec 2026)
				self.hold_released_on = nowdate()

	def before_update_after_submit(self):
		# status/hold edits on a submitted enrolment do not go through validate()
		if self.status != "On Hold":
			self.hold_reason = None; self.hold_type = None; self.hold_on = None
		self.validate_hold()

	def on_update_after_submit(self):
		from tnc_v2_360ithub.attendance.daily import sync_student_status
		sync_student_status(self.student)

	def set_batch_window(self):
		if not self.batch:
			return
		b = frappe.db.get_value("Student Batch", self.batch, ["starting_date", "actual_ending_date"], as_dict=True)
		self.batch_start = b.starting_date
		self.batch_end = b.actual_ending_date

	def compute_amounts(self):
		fee = flt(self.standard_fee)
		if self.discount_type == "Percentage":
			if not 0 <= flt(self.discount_value) <= 100:
				frappe.throw(_("Discount percentage must be between 0 and 100"))
			self.discount_amount = flt(fee * flt(self.discount_value) / 100, 2)
		elif self.discount_type == "Amount":
			self.discount_amount = flt(self.discount_value, 2)
		else:
			self.discount_value = 0
			self.discount_amount = 0
		if self.discount_amount > fee:
			frappe.throw(_("Discount cannot exceed the fee"))
		if self.discount_type and flt(self.discount_amount) > 0 and not (self.discount_reason or "").strip():
			frappe.throw(_("Please give the reason for the discount"))
		if not self.discount_type:
			self.discount_reason = None
		if self.docstatus == 0:
			from tnc_v2_360ithub.admissions.demo_fee import adjustable_for_student
			self.demo_fee_adjusted, _rows = adjustable_for_student(self.student) if self.student else (0, [])
		if flt(self.discount_amount) + flt(self.demo_fee_adjusted) > fee:
			frappe.throw(_("Discount plus demo fee adjustment cannot exceed the fee"))
		self.net_payable = flt(fee - flt(self.discount_amount) - flt(self.demo_fee_adjusted), 2)

	def generate_installments(self):
		"""Equal split of Net Payable, `installment_gap_days` apart from `first_due_date`;
		the last row absorbs rounding. Counsellor edits rows afterwards."""
		n = max(int(self.number_of_installments or 1), 1)
		start = getdate(self.first_due_date or nowdate())
		gap = int(self.installment_gap_days or 30)
		base = flt(self.net_payable / n, 2) if n else 0
		self.set("installments", [])
		running = 0
		for i in range(n):
			amount = flt(self.net_payable - running, 2) if i == n - 1 else base
			running += amount
			self.append("installments", {"installment_no": i + 1, "due_date": add_days(start, gap * i), "amount": amount,
				"description": _("Instalment {0} of {1}").format(i + 1, n)})
		self.number_of_installments = n

	def validate_installments(self):
		total = flt(sum(flt(r.amount) for r in self.installments), 2)
		if abs(total - flt(self.net_payable)) > 0.5:
			frappe.throw(_("Instalments total {0} but Net Payable is {1}. Adjust the rows or press Generate Instalments.").format(
				frappe.format_value(total, {"fieldtype": "Currency"}), frappe.format_value(self.net_payable, {"fieldtype": "Currency"})))
		batch_end = getdate(self.batch_end) if self.batch_end else None
		beyond = [r for r in self.installments if batch_end and r.due_date and getdate(r.due_date) > batch_end]
		if beyond and not frappe.flags.get("enrolment_window_warned"):
			# validate runs on insert and again on submit (Admit does both in one call): warn once per request
			frappe.flags.enrolment_window_warned = True
			frappe.msgprint(_("{0} instalment(s) fall after the batch ends on {1} (latest due {2}). Collect the fee within the batch unless this was agreed.").format(
				len(beyond), frappe.format_value(batch_end, {"fieldtype": "Date"}), frappe.format_value(max(getdate(r.due_date) for r in beyond), {"fieldtype": "Date"})),
				title=_("Instalments beyond batch end"), indicator="orange")
		last = None
		for i, r in enumerate(self.installments, 1):
			r.installment_no = i
			if not r.due_date:
				frappe.throw(_("Row #{0}: due date is required").format(i))
			if last and getdate(r.due_date) < last:
				frappe.throw(_("Row #{0}: due dates must be in order").format(i))
			last = getdate(r.due_date)
		self.number_of_installments = len(self.installments)

	def suggest_admission_type(self):
		"""Rejoining when the student completed the same course before; Batch Change when
		another enrolment in the same course is still active (linked as previous)."""
		if not (self.student and self.course) or self.flags.type_confirmed:
			return
		same_course = frappe.get_all("Student Batch Enrollment", filters={"student": self.student, "course": self.course, "docstatus": 1, "name": ["!=", self.name or ""]},
			fields=["name", "status", "batch"], order_by="enrollment_date desc")
		active = [e for e in same_course if e.status in ("Active", "On Hold")]
		done = [e for e in same_course if e.status in ("Completed", "Left")]
		if active and self.enrollment_type != "Batch Change":
			self.enrollment_type = "Batch Change"
			self.previous_enrollment = self.previous_enrollment or active[0].name
		elif done and not active and self.enrollment_type == "New Admission":
			self.enrollment_type = "Rejoining"
			self.previous_enrollment = self.previous_enrollment or done[0].name

	def block_duplicate_ongoing(self):
		"""One running admission per person. While this student (or another Student with the same mobile)
		is running in any batch, no new admission is saved: same batch or another, from any screen,
		import or API. To move a student, first set the running admission to Left or Completed.
		An amendment (the corrected copy of a cancelled admission) replaces it and is allowed."""
		if self.amended_from:
			return
		running = running_enrolments(same_person(self.student), exclude=self.name)
		if running:
			r = running[0]
			frappe.throw(_("{0} is already enrolled in {1} ({2}, {3}). A new admission is not allowed while a batch is running. To move the student, first set {2} to Left or Completed.").format(
				r.student_name, r.batch, r.name, r.status), frappe.DuplicateEntryError, title=_("Already enrolled"))

	# ---- submit: the Sales Order ---------------------------------------------
	def on_submit(self):
		if self.fees_outside_system:
			return
		if not self.sales_order:
			so = self.make_sales_order()
			self.db_set("sales_order", so.name)
		if flt(self.demo_fee_adjusted):
			from tnc_v2_360ithub.admissions.demo_fee import mark_adjusted
			mark_adjusted(self)
		if self.amended_from:
			# corrected enrolment (wrong fee or discount fixed by Cancel + Amend): the attendance already
			# recorded stays with the student's enrolment, it does not stay behind on the cancelled one
			frappe.db.sql("update `tabStudent Attendance` set enrollment = %s where enrollment = %s", (self.name, self.amended_from))
		# first paid-for enrolment ends the trial
		if frappe.db.get_value("Student", self.student, "status") == "Enrolment Pending":
			frappe.db.set_value("Student", self.student, "status", "Active", update_modified=False)

	def on_cancel(self):
		from tnc_v2_360ithub.admissions.demo_fee import unmark_adjusted
		unmark_adjusted(self)
		if self.sales_order:
			so = frappe.get_doc("Sales Order", self.sales_order)
			if so.docstatus == 1:
				if flt(so.advance_paid) or frappe.db.exists("Sales Invoice Item", {"sales_order": so.name, "docstatus": 1}):
					frappe.throw(_("Sales Order {0} already has payments or invoices. Cancel those first.").format(so.name))
				so.flags.ignore_permissions = True
				so.cancel()
			# the order points back at this enrolment; clear that so a cancelled pair can be deleted
			# (enrolment first, then the order) instead of each blocking the other
			frappe.db.set_value("Sales Order", so.name, "custom_student_batch_enrollment", None, update_modified=False)

	def make_sales_order(self):
		student = frappe.get_doc("Student", self.student)
		customer = student.customer or student.ensure_customer()
		course = frappe.get_doc("Course", self.course)
		item = course.fee_item or ensure_fee_item(course)
		batch = frappe.get_doc("Student Batch", self.batch)
		so = frappe.get_doc({
			"doctype": "Sales Order",
			"customer": customer,
			"order_type": "Sales",
			"transaction_date": self.enrollment_date or nowdate(),
			"delivery_date": batch.actual_ending_date or batch.starting_date or self.enrollment_date or nowdate(),
			"company": frappe.defaults.get_global_default("company") or frappe.db.get_single_value("Global Defaults", "default_company"),
			"skip_delivery_note": 1,  # a fee is not delivered; order goes To Bill -> Completed as receipts come in
			"custom_student": self.student,
			"custom_student_batch_enrollment": self.name,
			"custom_student_batch": self.batch,
			"items": [{"item_code": item, "item_name": f"{course.course_name} - {batch.batch_name}", "description": f"Course fee: {course.course_name}, batch {batch.batch_name}",
				"qty": 1, "rate": flt(self.standard_fee), "uom": "Nos", "delivery_date": batch.actual_ending_date or batch.starting_date or self.enrollment_date or nowdate()}],
		})
		deduction = flt(self.discount_amount) + flt(self.demo_fee_adjusted)
		if deduction:
			so.apply_discount_on = "Net Total"
			so.discount_amount = deduction
			terms = []
			if flt(self.discount_amount):
				terms.append(_("Discount {0}: {1}").format(frappe.format_value(self.discount_amount, {"fieldtype": "Currency"}), self.discount_reason or ""))
			if flt(self.demo_fee_adjusted):
				terms.append(_("Demo fee already paid {0}, adjusted").format(frappe.format_value(self.demo_fee_adjusted, {"fieldtype": "Currency"})))
			so.terms = "\n".join(terms)
		if self.gst_applicable and self.taxes_and_charges:
			so.taxes_and_charges = self.taxes_and_charges
		so.flags.ignore_permissions = True
		so.set_missing_values()
		if so.taxes_and_charges and not so.taxes:
			from erpnext.controllers.accounts_controller import get_taxes_and_charges
			for t in get_taxes_and_charges("Sales Taxes and Charges Template", so.taxes_and_charges) or []:
				so.append("taxes", t)
		so.run_method("calculate_taxes_and_totals")
		# instalments -> Payment Schedule, scaled to the grand total (GST spreads evenly)
		grand = flt(so.grand_total) or flt(self.net_payable)
		so.set("payment_schedule", [])
		running = 0
		for i, r in enumerate(self.installments):
			portion = flt(r.amount) / flt(self.net_payable) * 100 if self.net_payable else 100 / len(self.installments)
			amount = flt(grand - running, 2) if i == len(self.installments) - 1 else flt(grand * portion / 100, 2)
			running += amount
			so.append("payment_schedule", {"payment_term": payment_term_for(i + 1), "due_date": r.due_date, "invoice_portion": flt(portion, 6), "payment_amount": amount,
				"description": r.description or _("Instalment {0}").format(i + 1)})
		so.insert()
		so.submit()
		return so


def same_person(student=None, mobile=None):
	"""This student plus every other Student with the same mobile (the same person entered twice)."""
	from tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry import _normalize_mobile
	key = _normalize_mobile(mobile or (frappe.db.get_value("Student", student, "mobile") if student else None))
	names = [student] if student else []
	if key:
		names += frappe.db.sql_list("""select name from tabStudent
			where right(regexp_replace(ifnull(mobile, ''), '[^0-9]', ''), 10) = %s""", key)
	return list(dict.fromkeys(n for n in names if n))


def running_enrolments(students, exclude=None):
	"""Admissions that are still running: Active / On Hold, submitted, in a batch that is not Completed.
	While one exists, nothing new is saved for that person anywhere (TNC, 8 Dec 2026)."""
	if not students:
		return []
	return frappe.db.sql("""select e.name, e.student, e.student_name, e.batch, e.status from `tabStudent Batch Enrollment` e
		join `tabStudent Batch` b on b.name = e.batch
		where e.student in %(st)s and e.docstatus = 1 and e.status in ('Active', 'On Hold')
		and ifnull(b.status, '') != 'Completed' and e.name != %(ex)s order by e.creation""",
		{"st": tuple(students), "ex": exclude or ""}, as_dict=True)


@frappe.whitelist()
def running_for_student(student):
	"""For Student > Enrol in Batch: this person's running admissions (empty = may enrol)."""
	return running_enrolments(same_person(student))


@frappe.whitelist()
def active_enrolments(student, batch):
	"""For the form when a batch is picked: what is this student already active in?
	Returns same_batch (duplicate), same_course (batch change) and other (parallel course)."""
	course = frappe.db.get_value("Student Batch", batch, "course")
	rows = running_enrolments(same_person(student))
	for r in rows:
		r.course, r.course_name = frappe.db.get_value("Student Batch", r.batch, ["course", "course_name"]) or (None, None)
	return {
		"same_batch": next((r for r in rows if r.batch == batch), None),
		"same_course": next((r for r in rows if r.course == course and r.batch != batch), None),
		"other": [r for r in rows if r.course != course],
	}
