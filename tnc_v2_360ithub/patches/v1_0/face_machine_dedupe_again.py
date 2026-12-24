"""Second clean-up of face machine repeats (24 Dec 2026): punches delivered several times at once slipped past
the repeat check while being saved in parallel. For every student-day since 22 Dec with machine punches:
a punch within the repeat window of the previous kept punch is deleted, the day is labelled again by time,
and attendance of those days is rebuilt (no parent messages). Manual and Google Meet punches are not touched."""
from datetime import timedelta

import frappe
from frappe.utils import cint, get_datetime


def execute():
	from tnc_v2_360ithub.attendance.punches import relabel_day
	# the setting came in with 0 (= keep every punch), which left the repeat filter off: put the intended 2
	if not cint(frappe.db.get_single_value("TNC Settings", "attendance_repeat_minutes")):
		frappe.db.set_single_value("TNC Settings", "attendance_repeat_minutes", 2)
	minutes = cint(frappe.db.get_single_value("TNC Settings", "attendance_repeat_minutes")) or 2
	window = timedelta(minutes=minutes)
	cond = "ifnull(device_id, '') not like 'MEET:%%' and ifnull(device_id, '') != 'MANUAL' and ifnull(student, '') != ''"
	days = frappe.db.sql(f"""select distinct student, date(punch_time) d from `tabStudent Punch Log`
		where punch_time >= '2026-12-22' and {cond}""", as_dict=True)
	deleted, dates = 0, set()
	for r in days:
		rows = frappe.db.sql(f"""select name, punch_time from `tabStudent Punch Log` where student = %s and date(punch_time) = %s
			and {cond} order by punch_time, creation""", (r.student, r.d), as_dict=True)
		last, removed = None, False
		for p in rows:
			t = get_datetime(p.punch_time)
			if last is not None and t - last <= window:
				frappe.db.delete("Student Punch Log", {"name": p.name})
				deleted += 1
				removed = True
				continue
			last = t
		if removed:
			relabel_day(r.student, r.d)
			dates.add(r.d)
	frappe.db.commit()
	from tnc_v2_360ithub.attendance.daily import build_day
	for d in sorted(dates):
		try:
			build_day(d, notify=False)
			frappe.db.commit()
		except Exception:
			frappe.log_error(title=f"Face machine clean-up: attendance rebuild failed for {d}", message=frappe.get_traceback())
	print(f"face machine clean-up 2: {deleted} repeat punches removed, {len(dates)} days rebuilt")
