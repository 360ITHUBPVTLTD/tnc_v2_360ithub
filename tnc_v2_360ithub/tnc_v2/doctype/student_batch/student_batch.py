# Copyright (c) 2026, 360ITHub and contributors
# For license information, please see license.txt
import frappe
from frappe.model.document import Document


class StudentBatch(Document):
	def validate(self):
		if self.starting_date and self.actual_ending_date and self.actual_ending_date < self.starting_date:
			frappe.throw("End Date cannot be before Start Date")
		if not self.standard_fee:
			self.standard_fee = frappe.db.get_value("Course", self.course, "default_fee")
		if self.status != "Completed":
			self.status = status_by_date(self.starting_date)
		self.validate_previous_batch()

	def validate_previous_batch(self):
		"""Next batch of: another, earlier batch, and never a loop (13.0 next of 12.0 next of 13.0)."""
		if not self.previous_batch:
			return
		from frappe import _
		from frappe.utils import getdate
		if self.previous_batch == self.name:
			frappe.throw(_("A batch cannot be the next batch of itself."))
		prev = frappe.db.get_value("Student Batch", self.previous_batch, ["starting_date"], as_dict=True)
		if prev and prev.starting_date and self.starting_date and getdate(self.starting_date) <= getdate(prev.starting_date):
			frappe.throw(_("{0} starts on {1}, so it cannot be the next batch of {2}, which starts on {3}. The next batch must start later.").format(
				self.batch_name or self.name, frappe.format_value(self.starting_date, {"fieldtype": "Date"}), self.previous_batch, frappe.format_value(prev.starting_date, {"fieldtype": "Date"})))
		seen, cur = {self.name}, self.previous_batch
		while cur:
			if cur in seen:
				frappe.throw(_("'Next batch of' makes a loop through {0}. Please correct it.").format(cur))
			seen.add(cur)
			cur = frappe.db.get_value("Student Batch", cur, "previous_batch")

	def on_update(self):
		# a batch marked Completed completes its admissions: attendance stops, the students drop out of the
		# running lists, and a student with no other running batch becomes Completed. A fee still pending
		# stays in Fee Overview (it is still owed).
		before = self.get_doc_before_save()
		if self.status == "Completed" and before and before.status != "Completed":
			complete_batch(self.name)


def complete_batch(batch):
	from frappe import _
	students = set()
	for e in frappe.get_all("Student Batch Enrollment", filters={"batch": batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, fields=["name", "student"]):
		frappe.db.set_value("Student Batch Enrollment", e.name, {"status": "Completed", "hold_type": None, "hold_reason": None, "hold_on": None}, update_modified=False)
		frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Student Batch Enrollment", "reference_name": e.name,
			"content": _("Completed: the batch {0} was marked Completed.").format(batch)}).insert(ignore_permissions=True)
		students.add(e.student)
	from tnc_v2_360ithub.tnc_v2.doctype.student.student import set_student_batches
	for s in students:
		running = frappe.db.exists("Student Batch Enrollment", {"student": s, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]})
		if not running:
			frappe.db.set_value("Student", s, "status", "Completed", update_modified=False)
		set_student_batches(s)
	return len(students)


@frappe.whitelist()
def completion_preview(batch):
	"""For the confirmation before a batch is marked Completed."""
	frappe.has_permission("Student Batch", "read", batch, throw=True)
	running = frappe.get_all("Student Batch Enrollment", filters={"batch": batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, fields=["name", "sales_order"])
	orders = [r.sales_order for r in running if r.sales_order]
	pending = frappe.db.sql("""select count(*), ifnull(sum(case when ifnull(rounded_total,0) > 0 then rounded_total else grand_total end - advance_paid), 0)
		from `tabSales Order` where name in %s and docstatus = 1 and (case when ifnull(rounded_total,0) > 0 then rounded_total else grand_total end) - advance_paid > 0.5""",
		[tuple(orders)])[0] if orders else (0, 0)
	return {"students": len(running), "with_pending": pending[0], "pending": pending[1]}


def status_by_date(start):
	"""Upcoming before the start date, Ongoing from it. Completed is never set by date: it completes every
	admission in the batch, so a person marks it, after a confirmation."""
	from frappe.utils import getdate, nowdate
	return "Upcoming" if start and getdate(start) > getdate(nowdate()) else "Ongoing"


def start_due_batches():
	"""Daily: an Upcoming batch whose start date has come becomes Ongoing."""
	from frappe.utils import nowdate
	for n in frappe.get_all("Student Batch", filters={"status": "Upcoming", "starting_date": ["<=", nowdate()]}, pluck="name"):
		frappe.db.set_value("Student Batch", n, "status", "Ongoing")
