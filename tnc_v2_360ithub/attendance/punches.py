"""Student punches from the attendance machine.

The eSSL machines push every punch to clarity's `essl_login` endpoint. Clarity matches the
code to an Employee; when nothing matches it calls the `essl_unmatched_punch` hook, and we
record the punch here against the Student whose Biometric ID is that code. A code that is
neither an employee nor a student is refused, so the machine log never holds anonymous rows.
"""

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime


def _direction(punch):
	d = str(punch.get("Direction") or punch.get("DeviceDirection") or punch.get("direction") or "").strip().upper()
	return "IN" if d in ("IN", "0", "ENTRY") else "OUT" if d in ("OUT", "1", "EXIT") else ""


def _recent_punch(student, when, device):
	"""TNC Settings > Ignore repeat punches within (minutes): the student's punch on a machine within that many
	minutes before this one (a face machine fires several times while the face stays in front of it)."""
	from datetime import timedelta
	from frappe.utils import cint
	raw = frappe.db.sql("select value from tabSingles where doctype = 'TNC Settings' and field = 'attendance_repeat_minutes'")
	# never set (a site that got the field in a migrate) = the default 2; an explicit 0 = keep every punch
	minutes = 2 if not raw or raw[0][0] in (None, "") else cint(raw[0][0])
	if minutes <= 0 or device == "MANUAL" or str(device).upper().startswith("MEET:"):
		return None
	t = get_datetime(when)
	# either side: punches can arrive out of order (14:07:08 saved before 14:07:07)
	return frappe.db.get_value("Student Punch Log", {"student": student, "punch_time": ["between", [t - timedelta(minutes=minutes), t + timedelta(minutes=minutes)]],
		"device_id": ["not like", "MEET:%"]}, "name")


def relabel_day(student, day):
	"""Label a student's machine punches of one day by time: the first IN, every later one OUT.
	Used when TNC Settings > One machine for check-in and check-out is ticked, and for a machine that sends
	no IN / OUT (the face machine sends "INOUT"). Redone for the whole day after each punch, so a punch that
	arrives late or out of order (a sync after a network gap) still ends up right. Punches whose IN / OUT
	came from the machine itself (two machines) and manual punches are left as they are."""
	one = frappe.db.get_single_value("TNC Settings", "attendance_one_machine")
	rows = frappe.db.sql("""select name, direction, direction_by_time from `tabStudent Punch Log` where student = %s and date(punch_time) = %s
		and ifnull(device_id, '') not like 'MEET:%%' and ifnull(device_id, '') != 'MANUAL' order by punch_time, creation""", (student, day), as_dict=True)
	if not one:
		rows = [r for r in rows if not r.direction or r.direction_by_time]
	for i, r in enumerate(rows):
		want = "IN" if i == 0 else "OUT"
		if r.direction != want or not r.direction_by_time:
			frappe.db.set_value("Student Punch Log", r.name, {"direction": want, "direction_by_time": 1}, update_modified=False)


def _code(punch):
	for k in ("EmployeeCode", "UserId", "employee_code", "badgenumber", "enroll_id"):
		if punch.get(k) not in (None, ""):
			return str(punch[k]).strip()
	return ""


def record_punch(punch, integration_request=None):
	"""Store one raw punch dict (eSSL shape). Returns the Student Punch Log name, or None when
	the code is not a student's Biometric ID, the punch has no time, or it is already recorded."""
	code = _code(punch)
	when = punch.get("LogDate") or punch.get("LogDateTime") or punch.get("log_datetime")
	if not code or not when:
		return None
	student = frappe.db.get_value("Student", {"biometric_id": code}, "name")
	if not student:
		return None
	device = str(punch.get("SerialNumber") or punch.get("device_id") or "").strip()
	# one punch at a time per student: the machine delivers the same punch several times at once (live push,
	# retries, missed-log sync) and background workers save them in parallel. Locking the student row makes the
	# second worker wait until the first has saved, so the repeat checks below see it.
	# a named database lock per student (held to the end of this save) - a plain row lock is not enough because
	# each worker reads the punch log in its own snapshot
	got = frappe.db.sql("select get_lock(%s, 30)", f"tnc_punch_{student}")[0][0]
	if not got:
		raise frappe.ValidationError(f"Could not lock punches of {student}; the punch will be saved on the next sync.")
	try:
		return _record_locked(punch, code, when, student, device, integration_request)
	finally:
		frappe.db.sql("select release_lock(%s)", f"tnc_punch_{student}")


def _record_locked(punch, code, when, student, device, integration_request):
	# start from fresh data: what another worker saved a moment ago must be visible here
	frappe.db.commit()
	# same code at the same second is the same punch, whichever path delivered it: the live push
	# reports the device serial, the nightly eSSL sync reports the device name
	same = frappe.db.get_value("Student Punch Log", {"biometric_id": code, "punch_time": get_datetime(when)}, "name")
	if same:
		return same  # already recorded: handled, not "employee not found"
	repeat = _recent_punch(student, when, device)
	if repeat:
		return repeat  # the same face / finger again within the repeat window: already recorded, nothing new
	doc = frappe.get_doc({
		"doctype": "Student Punch Log",
		"biometric_id": code,
		"student": student,
		"punch_time": get_datetime(when),
		"direction": _direction(punch),
		"device_id": device,
		"device_name": str(punch.get("DeviceName") or "").strip(),
		"integration_request": integration_request,
	})
	frappe.db.savepoint("tnc_punch")
	try:
		doc.insert(ignore_permissions=True)  # its after_insert labels the day by time and refreshes attendance
	except Exception:
		frappe.db.rollback(save_point="tnc_punch")  # all or nothing: the next delivery of this punch tries again
		raise
	frappe.db.commit()  # saved for everyone before the student's lock is let go
	return doc.name


def on_unmatched_punch(punch, integration_request=None, **kwargs):
	"""Hook target (clarity `essl_unmatched_punch`). Returns True when the punch was recorded,
	so clarity does not count it as a failure."""
	try:
		return bool(record_punch(punch, integration_request))
	except Exception:
		frappe.log_error(title="Student punch not recorded", message=frappe.get_traceback())
		return False


@frappe.whitelist()
def add_manual(student, punch_time, direction="IN"):
	"""Office / admin: record a punch by hand (testing, or a machine that missed one). Stored
	with device "MANUAL" and the user's name, so it is never confused with a machine punch.
	Goes through record_punch, so the dedupe rule and today's attendance refresh apply."""
	frappe.only_for(("System Manager", "TNC Super Admin", "TNC Manager"))
	code = frappe.db.get_value("Student", student, "biometric_id")
	if not code:
		frappe.throw(_("{0} has no Biometric ID. Enter it on the Student first.").format(student))
	if get_datetime(punch_time) > now_datetime():
		frappe.throw(_("The punch time cannot be in the future."))
	name = record_punch({"EmployeeCode": code, "LogDate": str(get_datetime(punch_time)), "Direction": direction, "SerialNumber": "MANUAL", "DeviceName": _("Entered by {0}").format(frappe.session.user)})
	if not name:
		frappe.throw(_("A punch for this student at this time already exists."))
	return name
