# Copyright (c) 2026, 360ITHub and contributors
"""eSSL biometric machines (eBioserver web service), driven from the system (TNC, 11 Dec 2026):

- a student admitted into an offline batch is added to the eSSL server under their Biometric ID
  (UpdateEmployee; the fingerprint is still enrolled at the machine);
- Fee Hold set -> blocked on every machine of the location (DeviceCommand_BlockUnBlockUser);
- fee received / hold released -> unblocked at once, unless another admission of theirs is still on Fee Hold.

Nothing is sent while TNC Settings > Send to eSSL is off. While "Test: only these Biometric IDs" has
codes, only those are sent. Every call is an eSSL Sync Log row; a failed one is retried by the
scheduler. Calls run in the background after the save commits, so a slow machine never blocks a
counsellor."""
import html
import re

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

NS = "http://tempuri.org/"
MAX_ATTEMPTS = 5
RESEND_BLOCK = "Fee Hold: daily re-send of the block."
RESEND_UNBLOCK = "Fee Hold released: unblock sent again."


def _settings():
	s = frappe.get_cached_doc("TNC Settings")
	return frappe._dict(enabled=cint(s.get("essl_enabled")), url=(s.get("essl_url") or "").strip(), user=(s.get("essl_username") or "").strip(),
		password=s.get_password("essl_password", raise_exception=False) if s.get("essl_password") else "",
		location=(s.get("essl_location") or "").strip(), only={c.strip() for c in re.split(r"[,\s]+", s.get("essl_only_codes") or "") if c.strip()},
		# seconds between two commands to the machine (TNC 28 Dec 2026: 9 blocks sent in the same second were not
		# applied by the face machine, one block alone was); empty = 5
		gap=max(0, cint(s.get("essl_command_gap"))) if s.get("essl_command_gap") not in (None, "") else 5)


def _call(op, **params):
	"""One SOAP call; returns the Result text. Raises on a transport error."""
	import requests
	s = _settings()
	if not (s.url and s.user):
		raise frappe.ValidationError(_("eSSL web service URL and username are not set in TNC Settings."))
	body = "".join(f"<{k}>{html.escape(str(v))}</{k}>" for k, v in params.items())
	envelope = ('<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
		'xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
		f'<{op} xmlns="{NS}"><UserName>{html.escape(s.user)}</UserName><Password>{html.escape(s.password or "")}</Password>{body}</{op}>'
		"</soap:Body></soap:Envelope>")
	r = requests.post(s.url, data=envelope.encode(), timeout=30,
		headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{NS}{op}"'})
	r.raise_for_status()
	m = re.search(rf"<{op}Result>(.*?)</{op}Result>", r.text, re.S)
	if m:
		return html.unescape(m.group(1)).strip()
	if re.search(rf"<{op}Result\s*/>", r.text):
		return ""  # the server answered with an empty result
	return r.text[:500]


def _ok(reply):
	"""The server answers in words; anything mentioning a failure counts as failed."""
	t = (reply or "").lower()
	return bool(t) and not any(w in t for w in ("fail", "error", "invalid", "not found", "exception"))


def devices():
	"""Machine serials of the configured location, from the eSSL server ('name,serial,location;...')."""
	reply = _call("GetDeviceList", Location=_settings().location)
	out = []
	for part in (reply or "").split(";"):
		bits = [b.strip() for b in part.split(",")]
		if len(bits) >= 2 and bits[1]:
			out.append(frappe._dict(name=bits[0], serial=bits[1], location=bits[2] if len(bits) > 2 else ""))
	return out


# ---------------------------------------------------------------------------
# queueing
# ---------------------------------------------------------------------------

def _queue(student, action, reason, code=None):
	"""Log the wish and send it in the background after commit. Returns the log name, or None when off.
	`code`: the number to act on when it is not the student's current one (Remove of an old number)."""
	s = _settings()
	if not s.enabled or frappe.flags.tnc_import:
		return None  # switched off, or the office-register import is running (nothing goes to the machine)
	code = (code or frappe.db.get_value("Student", student, "biometric_id") or "").strip()
	log = frappe.get_doc({"doctype": "eSSL Sync Log", "student": student, "employee_code": code, "action": action, "reason": reason, "status": "Pending"})
	# testing: the list may name Biometric IDs or Student IDs; everyone else is skipped
	allowed = not s.only or student in s.only or (code and code in s.only)
	if not allowed:
		log.status = "Skipped"; log.response = _("Testing: this student / Biometric ID is not in TNC Settings > Test: only these Biometric IDs.")
	elif not code and action == "Add":
		# a new offline student: give the Biometric ID now, so the counsellor sees it at once on the admission
		# screen and on the student (the face / finger is enrolled at the machine under it). If the eSSL server
		# cannot be reached, the background job gives it when it runs.
		# a failure here must never spoil the admission: it is contained in a savepoint, and the background job
		# gives the number later
		frappe.db.savepoint("tnc_bio_id")
		try:
			code = assign_biometric_id(student)
			log.employee_code = code
		except Exception:
			frappe.db.rollback(save_point="tnc_bio_id")
			frappe.log_error(title=f"Biometric ID not given at admission for {student} (will retry)", message=frappe.get_traceback())
	elif not code:
		log.status = "Skipped"; log.response = _("The student has no Biometric ID. Fill it on the student, then add them again.")
	log.insert(ignore_permissions=True)
	if log.status == "Pending" and not frappe.flags.essl_now:
		_start_sender()
	return log.name


def _start_sender():
	"""One background sender for all pending eSSL calls: they go out one by one, never in a burst."""
	frappe.enqueue("tnc_v2_360ithub.essl.send_pending", queue="long", job_id="tnc_essl_sender", deduplicate=True,
		enqueue_after_commit=True, timeout=1800)


def send_pending():
	"""Send every pending eSSL call, oldest first, one at a time (run() waits the gap after each machine command).
	Calls logged while this runs are picked up too, so nothing waits for the half-hourly retry."""
	done = set()
	for _i in range(500):
		name = frappe.db.get_value("eSSL Sync Log", {"status": "Pending", "attempts": ["<", MAX_ATTEMPTS],
			"name": ["not in", list(done) or [""]]}, "name", order_by="creation asc")
		if not name:
			break
		done.add(name)
		run(name)


def run(log):
	"""Send one logged action to the eSSL server (background job and retries)."""
	# one machine command at a time from the whole site (several workers may run calls): a burst of commands
	# in the same second is what the face machine did not apply
	if not frappe.db.sql("select get_lock('tnc_essl_device', 600)")[0][0]:
		return  # another call is still busy after 10 minutes: the retry job sends this one
	try:
		# after waiting for the lock, read fresh data: the call may have been sent meanwhile by another worker
		frappe.db.commit()
		_run(log)
	finally:
		frappe.db.sql("select release_lock('tnc_essl_device')")


def _pause():
	import time
	gap = _settings().gap
	if gap:
		time.sleep(gap)


def _run(log):
	l = frappe.get_doc("eSSL Sync Log", log)
	if l.status == "Success" or not _settings().enabled:
		return
	l.attempts = cint(l.attempts) + 1
	l.last_tried = now_datetime()
	try:
		if l.action == "Remove":
			reply = _call("DeleteEmployee", EmployeeCode=l.employee_code)
			_pause()
			l.status = "Success" if _ok(reply) or reply == "" else "Failed"
			l.response = reply or "removed"
		elif l.action == "Add":
			if not l.employee_code:
				l.employee_code = assign_biometric_id(l.student)
			name = frappe.db.get_value("Student", l.student, "student_name") or l.employee_code
			reply = _call("UpdateEmployee", EmployeeCode=l.employee_code, EmployeeName=name[:40], EmployeeLocation=_settings().location,
				EmployeeRole="Normal User", EmployeeVerificationType="0")
			_pause()
			l.status = "Success" if _ok(reply) else "Failed"
			l.response = reply
			if l.status == "Success" and l.student and _on_offline_fee_hold(l.student):
				# sending the user again can make the machine accept them: a student on Fee Hold is blocked again
				frappe.flags.essl_after_add = True
		else:
			block = l.action == "Block"
			replies, good = [], True
			machines = devices()
			if not machines:
				raise frappe.ValidationError(_("No machines found for location {0} on the eSSL server.").format(_settings().location))
			for d in machines:
				reply = _call("DeviceCommand_BlockUnBlockUser", DeviceSerialNumber=d.serial, EmployeeCode=l.employee_code, BlockUser="1" if block else "0")
				_pause()
				# the server answers a device command with an empty result once it has queued it for the machine
				replies.append(f"{d.name} ({d.serial}): {reply or 'command queued'}")
				good = good and (reply == "" or _ok(reply))
			l.device = ", ".join(d.serial for d in machines)
			l.status = "Success" if good else "Failed"
			l.response = "\n".join(replies)
	except Exception as e:
		l.status = "Failed"
		l.response = f"{type(e).__name__}: {e}"[:1000]
	l.flags.ignore_permissions = True
	l.save()
	frappe.db.commit()
	if frappe.flags.pop("essl_after_add", None):
		_queue(l.student, "Block", _("Added to the machine again while on Fee Hold."))
		frappe.db.commit()
		_start_sender()


def remove_old_number(student, old):
	"""A student's Biometric ID was changed by hand: take the old number off the machine, so it does not stay
	there as a leftover (which skewed the numbering and left gaps, TNC 28 Dec 2026). Only when nobody else has it
	and it never punched - a number that punched may carry a real face, so it is kept and the log says so."""
	old = (old or "").strip()
	if not old or not _settings().enabled:
		return
	if frappe.db.exists("Student", {"biometric_id": old}) or old in {str(x) for x in _staff_numbers()}:
		return
	if frappe.db.exists("Student Punch Log", {"biometric_id": old}):
		log = _queue(student, "Remove", _("Old number {0} not removed: it has punches on the machine.").format(old), code=old)
		if log:
			frappe.db.set_value("eSSL Sync Log", log, {"status": "Skipped"})
		return
	_queue(student, "Remove", _("Biometric ID changed by hand: old number {0} removed from the machine.").format(old), code=old)


def _on_offline_fee_hold(student):
	return any(is_offline(b) for b in frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1,
		"fee_hold": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="batch"))


def reblock_after_punch(student, punch_time, device_id=None):
	"""A student on Fee Hold punched at the machine, so the block did not hold: send it again (at most once in
	30 minutes per student, so the machine has time to collect it) and say so on the log."""
	if not _settings().enabled or not student or not _on_offline_fee_hold(student):
		return
	dev = str(device_id or "").upper()
	if dev == "MANUAL" or dev.startswith("MEET:"):
		return
	from frappe.utils import add_to_date, get_datetime
	# only a punch AFTER the last block shows the block did not hold (old punches arriving late through a sync do not)
	last = frappe.db.get_value("eSSL Sync Log", {"student": student, "action": "Block", "status": "Success"}, "modified", order_by="modified desc")
	if last and get_datetime(punch_time) <= get_datetime(last):
		return
	recent = frappe.db.exists("eSSL Sync Log", {"student": student, "action": "Block",
		"creation": [">", add_to_date(now_datetime(), minutes=-30)]})
	if recent:
		return
	_queue(student, "Block", _("Punched at {0} while on Fee Hold: block sent again.").format(frappe.format_value(get_datetime(punch_time), {"fieldtype": "Datetime"})))


def block_unsent_holds():
	"""Offline students on Fee Hold who have had no Block sent since the hold started get one Block - once.
	Students already blocked for this hold are never sent another (TNC 2 Jan 2027: block once)."""
	if not _settings().enabled:
		return 0
	n = 0
	for e in frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1, "fee_hold": 1, "status": ["in", ["Active", "On Hold"]]},
			fields=["name", "student", "batch", "fee_hold_on"]):
		if not is_offline(e.batch) or not (frappe.db.get_value("Student", e.student, "biometric_id") or "").strip():
			continue
		since = e.fee_hold_on or "2000-01-01"
		if frappe.db.exists("eSSL Sync Log", {"student": e.student, "action": "Block", "status": ["in", ["Success", "Pending"]],
				"creation": [">=", f"{since} 00:00:00"]}):
			continue
		_queue(e.student, "Block", _("Fee Hold on {0} ({1}): block sent once.").format(e.batch, e.name))
		n += 1
	return n


def resync_holds():
	"""After every Fee Hold check (04:00, 16:00): send the block again to every offline student on Fee Hold, and
	the unblock again to anyone released since yesterday, one by one. If the machine lost a command (or a user
	was sent to it again), it is corrected within hours instead of never."""
	s = _settings()
	if not s.enabled:
		return
	from frappe.utils import add_days, nowdate

	def sendable(st):
		# no Biometric ID, or outside the test list: nothing can be sent, so no log twice a day
		code = (frappe.db.get_value("Student", st, "biometric_id") or "").strip()
		return bool(code) and (not s.only or st in s.only or code in s.only)
	held = sorted({e.student for e in frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1, "fee_hold": 1,
		"status": ["in", ["Active", "On Hold"]]}, fields=["student", "batch"]) if is_offline(e.batch)})
	for st in held:
		if sendable(st):
			_queue(st, "Block", _(RESEND_BLOCK))
	# the real releases of the last day only: a re-sent unblock is not a new release (else it would repeat for ever)
	released = frappe.db.sql_list("""select distinct student from `tabeSSL Sync Log` where action = 'Unblock' and status = 'Success'
		and creation >= %s and ifnull(reason, '') != %s""", (add_days(nowdate(), -1), _(RESEND_UNBLOCK)))
	for st in released:
		if st and st not in held and sendable(st):
			_queue(st, "Unblock", _(RESEND_UNBLOCK))


@frappe.whitelist()
def student_status(student):
	"""For the Student / Enquiry forms: the student's Biometric ID and whether they are on the machine."""
	frappe.has_permission("Student", "read", student, throw=True)
	code = frappe.db.get_value("Student", student, "biometric_id")
	offline = any(is_offline(b) for b in frappe.get_all("Student Batch Enrollment",
		filters={"student": student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="batch"))
	last = frappe.get_all("eSSL Sync Log", filters={"student": student, "action": "Add"}, fields=["status", "response", "creation"], order_by="creation desc", limit=1)
	# the proof that the number really works at the machine: a punch from it (the face / finger is enrolled)
	punch = frappe.db.sql("""select max(punch_time) from `tabStudent Punch Log` where student = %s
		and ifnull(device_id, '') not like 'MEET:%%' and ifnull(device_id, '') != 'MANUAL'""", student)[0][0] if code else None
	# ask the machine itself: is this number there, and under which name? (cached 10 minutes)
	on_machine, machine_name = None, None
	if code and _settings().enabled and _settings().url:
		key = f"tnc_essl_user_{code}"
		cached = frappe.cache().get_value(key)
		if cached is None:
			try:
				reply = _call("GetEmployeeDetails", EmployeeCode=code)
				m = re.search(r"EmployeeName=([^,]*)", reply or "")
				cached = {"on": bool(m), "name": (m.group(1).strip() if m else "")}
			except Exception:
				cached = {"on": None, "name": ""}  # server not reachable: unknown, not "missing"
			frappe.cache().set_value(key, cached, expires_in_sec=600)
		on_machine, machine_name = cached.get("on"), cached.get("name")
	return {"biometric_id": code, "offline": offline, "enabled": _settings().enabled,
		"added": bool(last and last[0].status == "Success"), "last": last[0] if last else None,
		"last_punch": str(punch) if punch else None, "on_machine": on_machine, "machine_name": machine_name}


def _numbers(values):
	return {int(str(c).strip()) for c in values if str(c or "").strip().isdigit()}


def machine_numbers():
	"""Every numeric user code on the eSSL server (students and staff on the machines). Raises if the server
	cannot be read: a number must never be given without knowing who is on the machine."""
	server = _numbers(re.split(r"[,\s]+", _call("GetEmployeeCodes", EmployeeLocation="") or ""))
	if not server:
		raise frappe.ValidationError(_("The eSSL server returned no users; the Biometric ID is not given now and will be tried again."))
	return server


def _staff_numbers():
	return _numbers(frappe.get_all("Employee", filters={"attendance_device_id": ["is", "set"]}, pluck="attendance_device_id")) if frappe.db.has_column("Employee", "attendance_device_id") else set()


def next_biometric_id(machine=None):
	"""The next Biometric ID (TNC 28 Dec 2026): one above the highest number a STUDENT (or staff member) has in the
	system, skipping any number that is already on the machine or on a student. A number left on the machine
	no longer pushes everyone higher: it is skipped only when the count reaches it (and a number changed by hand
	is now removed from the machine, so such leftovers do not stay). Codes like EMP00007 are not numbers."""
	machine = machine if machine is not None else machine_numbers()
	students = _numbers(frappe.get_all("Student", filters={"biometric_id": ["is", "set"]}, pluck="biometric_id"))
	staff = _staff_numbers()
	code = max(students | staff | {0}) + 1
	while code in machine or code in students or code in staff:
		code += 1
	return str(code)


def assign_biometric_id(student):
	"""Give a new offline student the next Biometric ID and save it on the Student. One at a time: the counter
	row (last number given) is locked with SELECT ... FOR UPDATE until this transaction ends, so a second
	admission at the same moment waits and then takes the next number; nothing is committed early, so a failed
	admission gives its number back. The number is checked free again under the lock."""
	current = (frappe.db.get_value("Student", student, "biometric_id") or "").strip()
	if current:
		return current
	key = "tnc_last_biometric_id"
	# the machine is read first, outside the lock (a slow eSSL server must not hold up other admissions)
	machine = machine_numbers()
	lock = lambda: frappe.db.sql("select defvalue from `tabDefaultValue` where parent = '__default' and defkey = %s for update", key)
	got = lock()
	if not got:
		frappe.db.sql("""insert into `tabDefaultValue` (name, parent, parenttype, parentfield, defkey, defvalue, creation, modified, owner, modified_by)
			values (%s, '__default', '__default', 'system_defaults', %s, '0', now(), now(), 'Administrator', 'Administrator')""", (frappe.generate_hash(length=10), key))
		got = lock()
	# under the lock only locking reads, so a number another admission saved a moment ago is always seen
	# highest number a student has + 1 (read under the lock, so a number saved a moment ago is seen), skipping
	# numbers already on the machine, on a student or on staff
	top = frappe.db.sql("select max(cast(biometric_id as unsigned)) from `tabStudent` where biometric_id regexp '^[0-9]+$' for update")[0][0]
	staff = _staff_numbers()
	n = max(cint(top), max(staff | {0})) + 1
	while n in machine or n in staff or frappe.db.sql("select name from `tabStudent` where biometric_id = %s for update", str(n)):
		n += 1
	code = str(n)
	frappe.db.set_value("Student", student, "biometric_id", code, update_modified=False)
	frappe.db.sql("update `tabDefaultValue` set defvalue = %s where parent = '__default' and defkey = %s", (code, key))
	frappe.get_doc("Student", student).add_comment("Info", _("Biometric ID {0} given by the system for the attendance machine. Enrol the face / finger at the machine under this number.").format(code))
	return code


@frappe.whitelist()
def add_student(student):
	"""Student > Add to eSSL machines: send this student now (a skipped one, or the test student once listed).
	Gives the Biometric ID first when the student has none."""
	frappe.only_for(("System Manager", "TNC Super Admin", "TNC Manager"))
	if not _settings().enabled:
		frappe.throw(_("Switch on 'Send to eSSL' in TNC Settings first."))
	running_offline = [b for b in frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="batch") if is_offline(b)]
	if not running_offline:
		frappe.throw(_("The student is not in a running offline batch, so they are not put on the machines."))
	frappe.flags.essl_now = True
	name = _queue(student, "Add", _("Added by hand from the Student page by {0}.").format(frappe.session.user))
	if name and frappe.db.get_value("eSSL Sync Log", name, "status") == "Pending":
		run(name)
	return frappe.db.get_value("eSSL Sync Log", name, ["name", "status", "employee_code", "response"], as_dict=True) if name else None


@frappe.whitelist()
def block_existing_holds():
	"""TNC Settings > eSSL > Block students already on Fee Hold: a one-time step after eSSL is switched on.
	Students held before that never had a block sent; this sends it now for every offline student on Fee Hold."""
	frappe.only_for(("System Manager", "TNC Super Admin", "TNC Manager"))
	if not _settings().enabled:
		frappe.throw(_("Switch on 'Send to eSSL' first."))
	students = sorted({e.student for e in frappe.get_all("Student Batch Enrollment", filters={"docstatus": 1, "fee_hold": 1,
		"status": ["in", ["Active", "On Hold"]]}, fields=["student", "batch"]) if is_offline(e.batch)})
	out = {"queued": 0, "no_id": [], "skipped": 0}
	for st in students:
		name = _queue(st, "Block", _("Already on Fee Hold when eSSL was switched on."))
		status = frappe.db.get_value("eSSL Sync Log", name, ["status", "employee_code"], as_dict=True) if name else None
		if status and status.status == "Pending":
			out["queued"] += 1
		elif status and not status.employee_code:
			out["no_id"].append(st)
		else:
			out["skipped"] += 1
	return out


@frappe.whitelist()
def test_command(code, action):
	"""TNC Settings > eSSL > Test block / unblock: try one code on the real machines (for a staff member at the
	machine). Runs at once and returns the server's reply. Needs the switch on."""
	frappe.only_for(("System Manager", "TNC Super Admin", "TNC Manager"))
	code = (code or "").strip()
	if action not in ("Block", "Unblock") or not code:
		frappe.throw(_("Give a Biometric ID and choose Block or Unblock."))
	s = _settings()
	if not s.enabled:
		frappe.throw(_("Switch on 'Send to eSSL' first."))
	if s.only and code not in s.only:
		frappe.throw(_("{0} is not in 'Test: only these Biometric IDs'. Add it there first.").format(code))
	log = frappe.get_doc({"doctype": "eSSL Sync Log", "employee_code": code, "action": action, "status": "Pending",
		"reason": _("Test from TNC Settings by {0}.").format(frappe.session.user)}).insert(ignore_permissions=True)
	run(log.name)
	l = frappe.db.get_value("eSSL Sync Log", log.name, ["name", "status", "response", "device"], as_dict=True)
	return l


def retry_failed():
	"""Scheduler: try failed / stuck calls again, a few times, oldest first."""
	if not _settings().enabled:
		return
	for name in frappe.get_all("eSSL Sync Log", filters={"status": ["in", ["Failed", "Pending"]], "attempts": ["<", MAX_ATTEMPTS]}, order_by="creation asc", pluck="name", limit=50):
		run(name)


# ---------------------------------------------------------------------------
# hooks
# ---------------------------------------------------------------------------

def is_offline(batch):
	return (frappe.db.get_value("Student Batch", batch, "mode") or "") == "Offline"


def on_admission(doc, method=None):
	"""Student Batch Enrollment submitted into an offline batch: add the student to the eSSL server."""
	if doc.batch and is_offline(doc.batch):
		_queue(doc.student, "Add", _("Admitted into {0} ({1}).").format(doc.batch, doc.name))


def on_fee_hold(enrollment, held):
	"""Called when a Fee Hold is set (held=True) or released (held=False)."""
	e = frappe.db.get_value("Student Batch Enrollment", enrollment, ["student", "batch"], as_dict=True)
	if not e or not is_offline(e.batch):
		return
	if held:
		_queue(e.student, "Block", _("Fee Hold on {0} ({1}).").format(e.batch, enrollment))
		return
	still = [x for x in frappe.get_all("Student Batch Enrollment", filters={"student": e.student, "docstatus": 1, "fee_hold": 1,
		"status": ["in", ["Active", "On Hold"]], "name": ["!=", enrollment]}, pluck="batch") if is_offline(x)]
	if still:
		return  # another admission of theirs is still on Fee Hold: stays blocked
	_queue(e.student, "Unblock", _("Fee Hold released on {0} ({1}).").format(e.batch, enrollment))


@frappe.whitelist()
def resend(log):
	"""eSSL Sync Log > Send again."""
	frappe.only_for(("System Manager", "TNC Super Admin", "TNC Manager"))
	frappe.db.set_value("eSSL Sync Log", log, {"status": "Pending", "attempts": 0})
	run(log)
	return frappe.db.get_value("eSSL Sync Log", log, "status")
