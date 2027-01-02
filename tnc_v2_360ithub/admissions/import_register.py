# Copyright (c) 2026, 360ITHub and contributors
"""One-off import of TNC's office register (Google Sheet, Dec 2026): Old offline batch 101-583 and Achiever batch
584-1067 (plus old numbers that renewed into Achievers). Each student gets the same chain a normal admission makes:

- Student Enquiry (Converted, counsellor from the register range) -> Student (Biometric ID = register number);
- Old tab: an enrolment in the Old Offline Batch, fees outside the system, status Completed (history);
- Achiever tab: an enrolment in Achievers Offline Batch with the register's final fee as the fee order (paid part
  due on the admission date, the rest 30 days later) and the register's payments as receipts on their dates;
  a fee of 0 with nothing paid is enrolled with fees outside the system.

Matching never creates a second student: first by Biometric ID, then by mobile with a similar name. A student
already running in Achievers keeps their fee order and payments as they are (no payment is added twice).
Rows listed in `exclude` (the open questions sent to TNC) are skipped. Each student runs in its own savepoint:
one failure is reported and rolled back without touching the others. Nothing is sent to the eSSL machine and
no message goes out (frappe.flags.tnc_import; switch WhatsApp sending off in TNC Settings before running on live).

	bench --site <site> execute tnc_v2_360ithub.admissions.import_register.run --kwargs "{'path': '/abs/rows.json', 'exclude_path': '/abs/excluded.json', 'commit': 0}"
"""
import difflib
import json
import re

import frappe
from frappe.utils import add_days, cint, flt, getdate

OLD_BATCH = "Old Offline Batch"
ACH_BATCH = "Achievers Offline Batch"
REMARK = "Imported from the office register (Dec 2026)."


def _m10(v):
	return re.sub(r"\D", "", v or "")[-10:]


def _tok(s):
	return [t for t in re.sub(r"[^a-z ]", " ", (s or "").lower()).split() if t not in ("kumar", "kumari", "kr", "md", "mohd", "singh", "raj") and len(t) > 1]


def _same_name(a, b):
	A, B = _tok(a), _tok(b)
	if not A or not B:
		return True
	return any(difflib.SequenceMatcher(None, x, y).ratio() >= 0.7 or x.startswith(y) or y.startswith(x) for x in A for y in B)


def _ensure_old_batch(first_date):
	if frappe.db.exists("Student Batch", OLD_BATCH):
		return
	frappe.get_doc({"doctype": "Student Batch", "batch_name": OLD_BATCH, "course": "TNC Offline", "mode": "Offline", "status": "Completed",
		"standard_fee": 0, "starting_date": first_date, "actual_ending_date": "2026-04-01"}).insert(ignore_permissions=True)


def _find_student(row):
	"""(student name, how) or (None, None). Never guesses: a mobile match needs a similar name."""
	reg = str(row["reg"])
	by_id = frappe.get_all("Student", filters={"biometric_id": reg}, fields=["name", "student_name"])
	if by_id:
		return by_id[0].name, "number"
	if not row["mobile"]:
		return None, None
	cands = frappe.db.sql("""select name, student_name, biometric_id from `tabStudent` where right(regexp_replace(ifnull(mobile, ''), '[^0-9]', ''), 10) = %s""",
		_m10(row["mobile"]), as_dict=True)
	for c in cands:
		if _same_name(row["name"], c.student_name):
			return c.name, "mobile"
	return None, None


def _new_student(row, counsellor, batch, admitted_on):
	from tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry import convert_to_student
	enq = frappe.get_doc({"doctype": "Student Enquiry", "student_name": row["name"], "mobile": _m10(row["mobile"]), "counsellor": counsellor,
		"source": "Other", "batch_interested": batch, "enquiry_date": admitted_on, "status": "New", "notes": REMARK})
	enq.flags.skip_duplicate_check = True
	enq.flags.ignore_permissions = True
	enq.insert()
	return convert_to_student(enq.name)


def _link_enquiry(student, row, counsellor, batch, admitted_on):
	"""An existing student without an enquiry for this batch gets one (Converted), so every batch's enquiry and
	admission counts match: a renewed old student has one for the Old Offline Batch and one for Achievers."""
	if frappe.db.exists("Student Enquiry", {"student": student, "batch_interested": batch}):
		return
	if batch != OLD_BATCH and frappe.db.exists("Student Enquiry", {"student": student}):
		return  # already has an enquiry (any batch): not doubled for the current batch
	from tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry import convert_to_student
	enq = frappe.get_doc({"doctype": "Student Enquiry", "student_name": row["name"], "mobile": _m10(row["mobile"]), "counsellor": counsellor,
		"source": "Other", "batch_interested": batch, "enquiry_date": admitted_on, "status": "New", "notes": REMARK})
	enq.flags.skip_duplicate_check = True
	enq.flags.ignore_permissions = True
	enq.insert()
	convert_to_student(enq.name, link_student=student)


def _running(student, batch=None):
	f = {"student": student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}
	if batch:
		f["batch"] = batch
	return frappe.get_all("Student Batch Enrollment", filters=f, pluck="name")


def _enrol(student, batch, admitted_on, outside=True, fee=0, commit=0, paid=0):
	others = _running(student)
	en = frappe.get_doc({"doctype": "Student Batch Enrollment", "student": student, "batch": batch,
		"course": frappe.db.get_value("Student Batch", batch, "course"), "enrollment_date": admitted_on, "enrollment_type": "New Admission",
		"status": "Active", "remarks": REMARK})
	if outside:
		en.fees_outside_system = 1
	else:
		en.standard_fee = max(fee, commit)
		disc = flt(en.standard_fee - commit, 2)
		if disc > 0:
			en.discount_type = "Amount"; en.discount_value = disc; en.discount_reason = "As per office register"
		en.gst_applicable = 0
		due = flt(commit - paid, 2)
		if paid > 0 and due > 0.5:
			en.number_of_installments = 2
			en.append("installments", {"installment_no": 1, "due_date": admitted_on, "amount": flt(paid, 2), "description": "Paid at admission"})
			en.append("installments", {"installment_no": 2, "due_date": add_days(admitted_on, 30), "amount": due, "description": "Balance"})
		else:
			en.number_of_installments = 1
			en.append("installments", {"installment_no": 1, "due_date": admitted_on if paid >= commit - 0.5 else add_days(admitted_on, 30), "amount": flt(commit, 2), "description": "Fee"})
	if others:
		en.flags.additional_batch = True
	en.flags.ignore_permissions = True
	en.insert()
	en.submit()
	return en


def _pay(en, row, admitted_on):
	from tnc_v2_360ithub.admissions.fees import receive_payment
	so = frappe.db.get_value("Student Batch Enrollment", en.name, "sales_order")
	if not so:
		return []
	def d(v):
		if re.match(r"^\d{4}-\d{2}-\d{2}$", str(v or "")):
			return str(v)
		m = re.match(r"^\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2,4})", str(v or ""))
		if not m:
			return admitted_on
		y = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
		try:
			return str(getdate(f"{y}-{int(m[2]):02d}-{int(m[1]):02d}"))
		except Exception:
			return admitted_on
	made = []
	for amt, mode, when, label in ((row["online"], "UPI", admitted_on, "online"), (row["cash"], "Cash", admitted_on, "cash"), (row["p2"], "UPI", d(row["p2date"]), "2nd payment")):
		if flt(amt) > 0.5:
			r = receive_payment(so, flt(amt, 2), mode, reference_no=f"Register {row['reg']} {label}", reference_date=when, posting_date=when, remarks=REMARK)
			made.append(r["sales_invoice"])
	return made


@frappe.whitelist()
def run(path, exclude_path=None, commit=0, finish=True, counsellor_old="shrvesh1999@gmail.com", counsellor_ach="pandaylovely82@gmail.com", only=None):
	frappe.only_for(("System Manager",))
	data = json.load(open(path))
	exclude = set(json.load(open(exclude_path))) if exclude_path else set()
	only = set(only) if only else None
	frappe.flags.tnc_import = True          # essl._queue sends nothing while this is set
	frappe.flags.mute_messages = True
	frappe.flags.mute_emails = True
	old_rows = {r["reg"]: r for r in data["old"]}
	ach_rows = {}
	for r in data["ach"]:
		ach_rows.setdefault(r["reg"], []).append(r)
	first = min((r["date"] for r in data["old"] if r["date"] and not r["date"].startswith("BAD")), default="2023-01-01")
	_ensure_old_batch(first)
	out = {"created": 0, "matched_number": 0, "matched_mobile": 0, "old_enrolled": 0, "ach_enrolled_fee": 0, "ach_enrolled_zero": 0,
		"ach_already": 0, "receipts": 0, "skipped_excluded": 0, "errors": []}
	last_date = first
	regs = sorted(set(old_rows) | set(ach_rows))
	for reg in regs:
		if only and reg not in only:
			continue
		if reg in exclude:
			out["skipped_excluded"] += 1
			continue
		o = old_rows.get(reg)
		a = ach_rows.get(reg, [None])[0]
		row = a or o
		in_ach = a is not None
		frappe.db.savepoint("tnc_imp")
		try:
			adm = row["date"] if row["date"] and not row["date"].startswith("BAD") else last_date
			last_date = adm
			counsellor = counsellor_ach if reg >= 584 else counsellor_old
			# the first enquiry is where the student first came: an old-series number came to the Old Offline Batch
			# first (renewed into Achievers later), so their enquiry is for the old batch on the old admission date
			came_old = bool(o) or reg < 584
			o_date = (o or row)["date"] if (o or row)["date"] and not (o or row)["date"].startswith("BAD") else adm
			enq_batch, enq_date = (OLD_BATCH, min(o_date, "2026-04-01")) if came_old else (ACH_BATCH, adm)
			student, how = _find_student(row)
			if student:
				out["matched_" + how] += 1
				_link_enquiry(student, row, counsellor, enq_batch, enq_date)
			else:
				student = _new_student(row, counsellor, enq_batch, enq_date)
				out["created"] += 1
			cur = (frappe.db.get_value("Student", student, "biometric_id") or "").strip()
			if not cur:
				frappe.db.set_value("Student", student, "biometric_id", str(reg), update_modified=False)
			elif cur != str(reg) and not frappe.db.get_value("Student", student, "old_registration_no"):
				# same person under an older register number (rejoined with a new Biometric ID): keep the old one
				frappe.db.set_value("Student", student, "old_registration_no", str(reg), update_modified=False)
			if not frappe.db.get_value("Student", student, "counsellor"):
				frappe.db.set_value("Student", student, "counsellor", counsellor, update_modified=False)
			# Old offline batch (history): old-tab students, and old numbers now in the Achiever tab
			if (o or reg < 584) and not frappe.db.exists("Student Batch Enrollment", {"student": student, "batch": OLD_BATCH, "docstatus": 1}):
				old_date = (o or row)["date"] if (o or row)["date"] and not (o or row)["date"].startswith("BAD") else adm
				e = _enrol(student, OLD_BATCH, min(old_date, "2026-04-01"), outside=True)
				frappe.db.set_value("Student Batch Enrollment", e.name, "status", "Completed", update_modified=False)
				out["old_enrolled"] += 1
			if in_ach:
				if _running(student, ACH_BATCH):
					out["ach_already"] += 1
				elif flt(a["commit"]) <= 0 and flt(a["total"]) <= 0:
					_enrol(student, ACH_BATCH, adm, outside=True)
					out["ach_enrolled_zero"] += 1
				else:
					# an earlier Achievers enrolment marked Left with no fee order (the Oct online-list import moved them
					# online): replaced by the register's paid admission, so it is cancelled, not left showing "Left"
					for old_en in frappe.get_all("Student Batch Enrollment", filters={"student": student, "batch": ACH_BATCH, "docstatus": 1,
							"status": "Left", "fees_outside_system": 1, "sales_order": ["is", "not set"]}, pluck="name"):
						od = frappe.get_doc("Student Batch Enrollment", old_en)
						od.flags.ignore_permissions = True
						od.cancel()
					en = _enrol(student, ACH_BATCH, adm, outside=False, fee=flt(a["fee"]), commit=flt(a["commit"]), paid=flt(a["total"]))
					out["receipts"] += len(_pay(en, a, adm))
					out["ach_enrolled_fee"] += 1
			from tnc_v2_360ithub.tnc_v2.doctype.student.student import set_student_batches
			set_student_batches(student)
			if not _running(student):
				frappe.db.set_value("Student", student, "status", "Completed", update_modified=False)
			else:
				# running in a batch: Active (or Attendance Hold), the same as a normal admission
				if frappe.db.get_value("Student", student, "status") in ("Enrolment Pending", "Completed"):
					frappe.db.set_value("Student", student, "status", "Active", update_modified=False)
				from tnc_v2_360ithub.attendance.daily import sync_student_status
				sync_student_status(student)
		except Exception as ex:
			frappe.db.rollback(save_point="tnc_imp")
			out["errors"].append((reg, row["name"], f"{type(ex).__name__}: {str(ex)[:200]}"))
	frappe.flags.tnc_import = False
	if finish:
		if cint(commit):
			frappe.db.commit()
		else:
			frappe.db.rollback()
	return out


@frappe.whitelist()
def run_all(folder=None, commit=0, paths=None):
	"""The whole register update in the order it needs, in ONE transaction: commit=0 is a true test run (everything
	is done and then undone, so the counts are real and nothing is saved); commit=1 saves it all.
	1. corrections (mobiles, names, old numbers, cancelled, jyoti's payment moved) - before the import, because a
	   student is only added once the student sharing the mobile has the right one;
	2. the import (Old Offline Batch + Achievers, fees and payments);
	3. fee corrections from TNC's answers - after the payment move, so no payment is entered twice."""
	frappe.only_for(("System Manager",))
	import os
	from tnc_v2_360ithub.admissions import register_corrections, register_fee_fix
	f = lambda n: (paths or {}).get(n) or os.path.join(folder, n)
	out = {}
	try:
		out["1 corrections"] = register_corrections.run(f("corrections.json"), commit=commit, finish=False)
		out["2 import"] = run(f("rows.json"), f("excluded.json"), commit=commit, finish=False)
		out["3 fees"] = register_fee_fix.run(f("fees.json"), commit=commit, finish=False)
	except Exception:
		frappe.db.rollback()
		raise
	if cint(commit):
		frappe.db.commit()
	else:
		frappe.db.rollback()
	out["saved"] = bool(cint(commit))
	return out


FILES = ("rows.json", "excluded.json", "corrections.json", "fees.json")
RESULT_KEY = "tnc_register_import_result"


def _uploaded_paths():
	"""The four data files uploaded in the browser (File list / attach), newest of each name."""
	paths, missing = {}, []
	for n in FILES:
		base = n.rsplit(".", 1)[0]
		f = frappe.get_all("File", filters={"file_name": ["like", base + "%.json"]}, fields=["name", "file_name"], order_by="creation desc", limit=1)
		if not f:
			missing.append(n)
			continue
		paths[n] = frappe.get_doc("File", f[0].name).get_full_path()
	if missing:
		frappe.throw("Upload these files first (File list > Upload): " + ", ".join(missing))
	return paths


@frappe.whitelist()
def start(commit=0):
	"""System Console: start the register update in the background (no 2-minute limit).
	commit=0 is a test run (nothing saved), commit=1 saves. See the result with result()."""
	frappe.only_for(("System Manager",))
	paths = _uploaded_paths()
	frappe.cache().set_value(RESULT_KEY, {"status": "running", "commit": cint(commit), "started": frappe.utils.now()})
	frappe.enqueue("tnc_v2_360ithub.admissions.import_register._job", queue="long", timeout=3600, job_id="tnc_register_import",
		deduplicate=True, paths=paths, commit=cint(commit))
	return "Started (" + ("REAL run, will save" if cint(commit) else "TEST run, saves nothing") + "). Check with result() in 5 minutes."


def _job(paths, commit=0):
	try:
		out = run_all(commit=commit, paths=paths)
		res = {"status": "finished", "commit": cint(commit), "finished": frappe.utils.now(), "summary": {
			"corrections": {k: len(v) for k, v in out["1 corrections"].items() if isinstance(v, list)},
			"import": {k: (v if not isinstance(v, list) else len(v)) for k, v in out["2 import"].items()},
			"import_errors": out["2 import"].get("errors"),
			"fees_done": len(out["3 fees"]["done"]), "fees_skipped": out["3 fees"]["skipped"], "saved": out["saved"]}}
	except Exception:
		res = {"status": "FAILED - nothing saved", "commit": cint(commit), "error": frappe.get_traceback()[-1500:]}
	frappe.cache().set_value(RESULT_KEY, res)
	frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "TNC Settings", "reference_name": "TNC Settings",
		"content": "Register import " + ("REAL" if cint(commit) else "TEST") + " run: " + frappe.as_json(res)[:4000]}).insert(ignore_permissions=True)
	frappe.db.commit()


@frappe.whitelist()
def result():
	frappe.only_for(("System Manager",))
	return frappe.cache().get_value(RESULT_KEY) or "not started"
