# Copyright (c) 2026, 360ITHub and contributors
# For license information, please see license.txt
"""Student: the admitted person. Customer = Student, always (ADR-0006): a Customer
is created on insert and kept in step, so fees run on standard ERPNext documents."""
import frappe
from frappe import _
from frappe.model.document import Document

from tnc_v2_360ithub.admissions.setup import CUSTOMER_GROUP, ensure_customer_group


class Student(Document):
	def check_biometric_id(self):
		"""One Biometric ID = one person on the attendance machine: a number already on another student is refused."""
		code = (self.biometric_id or "").strip()
		self.biometric_id = code or None
		before = self.get_doc_before_save()
		old = ((before.biometric_id or "") if before else "").strip()
		if before and old != code:
			# changed or cleared by hand: the new number goes on the machine, the old one comes off it
			self.flags.biometric_changed = True
			self.flags.biometric_old = old
		if not code:
			return
		other = frappe.db.get_value("Student", {"biometric_id": code, "name": ["!=", self.name or ""]}, ["name", "student_name"], as_dict=True)
		if other:
			frappe.throw(_("Biometric ID {0} already belongs to {1} ({2}). One number can belong to one student only.").format(
				code, other.student_name, frappe.utils.get_link_to_form("Student", other.name)), title=_("Biometric ID in use"))

	def sync_biometric_to_machine(self):
		if not self.flags.biometric_changed:
			return
		from tnc_v2_360ithub import essl
		if self.biometric_id and any(essl.is_offline(b) for b in frappe.get_all("Student Batch Enrollment",
			filters={"student": self.name, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="batch")):
			essl._queue(self.name, "Add", _("Biometric ID changed by hand to {0}.").format(self.biometric_id))
		if self.flags.biometric_old:
			essl.remove_old_number(self.name, self.flags.biometric_old)

	def guard_hold_mirror(self):
		# Student.status mirrors the enrolments. A hold is released on the enrolment (with remarks),
		# never by editing the student; an edit here is put back and the user is told where to go.
		before = self.get_doc_before_save()
		if before and before.status == "Attendance Hold" and self.status != "Attendance Hold" and not self.flags.ignore_hold_mirror:
			held = frappe.get_all("Student Batch Enrollment", filters={"student": self.name, "docstatus": 1, "status": "On Hold", "hold_type": "Attendance"}, pluck="name")
			if held:
				self.status = "Attendance Hold"
				frappe.msgprint(_("The hold is on the enrolment, not on the student. Open {0}, set Status to Active and write the reason in Remarks; the student becomes Active by itself.").format(
					", ".join(frappe.utils.get_link_to_form("Student Batch Enrollment", h) for h in held)), title=_("Release the hold on the enrolment"), indicator="orange")

	def on_trash(self):
		# the enquiry points back at this student; unlink it so either record can be deleted first.
		# The enquiry goes back to New (its data is intact) and keeps a note of what happened.
		for enq in frappe.get_all("Student Enquiry", filters={"student": self.name}, pluck="name"):
			frappe.db.set_value("Student Enquiry", enq, {"student": None, "status": "New", "converted_on": None, "converted_by": None}, update_modified=False)
			frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Student Enquiry", "reference_name": enq,
				"content": _("Student {0} was deleted; enquiry reopened as New.").format(self.name)}).insert(ignore_permissions=True)

	def block_duplicate_mobile(self):
		"""One student per mobile number, for every user and every way a student is made (conversion,
		admission, the form, imports). The same person in another batch is a new enrolment on the
		existing student, never a second student (TNC, 7 Dec 2026: Chanchal Kumari admitted twice).
		Existing duplicates are left alone until they are cleaned up; only a new student or a changed
		mobile is checked."""
		digits = "".join(ch for ch in (self.mobile or "") if ch.isdigit())[-10:]
		if len(digits) < 10:
			return
		other = frappe.db.sql("""select name, student_name, status from tabStudent
			where right(regexp_replace(ifnull(mobile, ''), '[^0-9]', ''), 10) = %s and name != %s order by creation limit 1""",
			(digits, self.name or ""), as_dict=True)
		if other:
			o = other[0]
			frappe.throw(_("Mobile {0} already belongs to student {1} ({2}, {3}). One mobile number can have only one student: open that student and use Add to another batch (or Enrol in Batch) for a new batch.").format(
				self.mobile, o.student_name, frappe.utils.get_link_to_form("Student", o.name), o.status), frappe.DuplicateEntryError, title=_("Student already exists"))

	def validate(self):
		from tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry import guard_counsellor
		guard_counsellor(self)  # only an admin can change the counsellor (TNC, 22 Dec 2026)
		self.check_biometric_id()
		self.guard_hold_mirror()
		if self.mobile:
			self.mobile = self.mobile.strip()
		from tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry import NAME_REQUIRED, has_real_name
		before = None if self.is_new() else self.get_doc_before_save()
		if (self.is_new() or (before and (before.student_name or "").strip() != (self.student_name or "").strip())) and not has_real_name(self.student_name, self.mobile):
			# new students and name edits need a real name; an old number-only record can still be edited (biometric ID, mobile...)
			frappe.throw(_(NAME_REQUIRED), title=_("Name required"))
		if self.is_new() or (before and (before.mobile or "") != (self.mobile or "")):
			self.block_duplicate_mobile()
		# one Google account per student: the Meet email falls back to the plain email, both kept tidy
		# (Google compares addresses case-insensitively; our matching and guest list rely on lower-case)
		self.email = (self.email or "").strip().lower() or None
		self.meet_email = (self.meet_email or "").strip().lower() or self.email
		if self.status == "Discontinued" and self.merged_into == self.name:
			frappe.throw("A student cannot be merged into itself")
		if self.status not in ("Attendance Hold", "Discontinued"):
			self.status_reason = None

	def after_insert(self):
		self.ensure_customer()

	def on_update(self):
		self.sync_biometric_to_machine()
		if self.customer and frappe.db.exists("Customer", self.customer):
			frappe.db.set_value("Customer", self.customer, {"customer_name": self.student_name, "mobile_no": self.mobile, "email_id": self.email,
				"disabled": 1 if self.status == "Discontinued" else 0}, update_modified=False)

	def ensure_customer(self):
		if self.customer and frappe.db.exists("Customer", self.customer):
			return self.customer
		if self.enquiry:
			c = frappe.db.get_value("Student Enquiry", self.enquiry, "customer")
			if c and frappe.db.exists("Customer", c):
				self.db_set("customer", c, update_modified=False)
				return c
		ensure_customer_group()
		customer = frappe.get_doc({
			"doctype": "Customer",
			"customer_name": self.student_name,
			"customer_type": "Individual",
			"customer_group": CUSTOMER_GROUP,
			"territory": "India" if frappe.db.exists("Territory", "India") else "All Territories",
			"mobile_no": self.mobile,
			"email_id": self.email,
		})
		customer.flags.ignore_permissions = True
		customer.insert()
		self.db_set("customer", customer.name, update_modified=False)
		return customer.name


@frappe.whitelist()
def holds(student):
	"""Enrolments of this student that are On Hold, for the Release Hold dialog."""
	return frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1, "status": "On Hold"},
		fields=["name", "batch", "hold_type", "hold_on", "hold_reason", "consecutive_absences"])


@frappe.whitelist()
def release_hold(student, enrollment, remarks):
	"""Release one enrolment's hold from the Student form. A reason is required; any staff member
	who can open the student may do it (TNC, 26 Nov 2026: no role restriction)."""
	frappe.has_permission("Student", "read", student, throw=True)
	if not (remarks or "").strip():
		frappe.throw(_("Please write why the hold is released."))
	e = frappe.get_doc("Student Batch Enrollment", enrollment)
	if e.student != student or e.status != "On Hold":
		frappe.throw(_("{0} is not an enrolment of this student on hold.").format(enrollment))
	e.status = "Active"
	e.remarks = remarks.strip()
	e.flags.ignore_permissions = True
	e.save()
	return {"status": e.status, "student_status": frappe.db.get_value("Student", student, "status")}


def set_student_batches(student):
	"""Student.batches (the Batch column of the Student list): the batches the student is running in
	(Active / On Hold), oldest first; with none running, the last batch attended. Kept in step by the
	admission (submit, cancel, status change)."""
	if not student or not frappe.db.exists("Student", student):
		return
	rows = frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1}, fields=["batch", "status"], order_by="enrollment_date asc, creation asc")
	running = [r.batch for r in rows if r.status in ("Active", "On Hold")]
	names = running or [r.batch for r in rows][-1:]
	value = ", ".join(dict.fromkeys(names))[:140] or None
	if frappe.db.get_value("Student", student, "batches") != value:
		frappe.db.set_value("Student", student, "batches", value, update_modified=False)


@frappe.whitelist()
def can_change_counsellor():
	"""For the forms: lock the Counsellor field for everyone but the admins."""
	from tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry import can_change_counsellor as ok
	return ok()
