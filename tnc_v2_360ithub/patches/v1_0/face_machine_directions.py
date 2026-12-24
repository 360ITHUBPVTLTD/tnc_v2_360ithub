"""Face machine (Dec 2026): it sends no IN/OUT and records the same face several times per pass.
For every student-day that has machine punches without a direction:
1. repeats are removed - a punch within the repeat window (TNC Settings, default 2 minutes) of the
   previous kept punch of the same student is deleted; the first of each group stays;
2. the day is labelled by time - first punch IN, every later one OUT;
3. the attendance of those days is built again (no parent messages).
Punches with an IN/OUT from the machine (old two machines), manual and Google Meet punches are not touched."""
from datetime import timedelta

import frappe
from frappe.utils import cint, get_datetime


def execute():
	from tnc_v2_360ithub.attendance.punches import relabel_day
	minutes = cint(frappe.db.get_single_value("TNC Settings", "attendance_repeat_minutes")) or 2
	window = timedelta(minutes=minutes)
	days = frappe.db.sql("""select distinct student, date(punch_time) d from `tabStudent Punch Log`
		where ifnull(direction, '') = '' and ifnull(device_id, '') not like 'MEET:%%' and ifnull(device_id, '') != 'MANUAL'
		and ifnull(student, '') != ''""", as_dict=True)
	deleted, dates = 0, set()
	for r in days:
		rows = frappe.db.sql("""select name, punch_time from `tabStudent Punch Log` where student = %s and date(punch_time) = %s
			and ifnull(direction, '') = '' and ifnull(device_id, '') not like 'MEET:%%' and ifnull(device_id, '') != 'MANUAL'
			order by punch_time, creation""", (r.student, r.d), as_dict=True)
		last = None
		for p in rows:
			t = get_datetime(p.punch_time)
			if last is not None and t - last <= window:
				frappe.db.delete("Student Punch Log", {"name": p.name})
				deleted += 1
				continue
			last = t
		relabel_day(r.student, r.d)
		dates.add(r.d)
	frappe.db.commit()
	from tnc_v2_360ithub.attendance.daily import build_day
	for d in sorted(dates):
		try:
			build_day(d, notify=False)
			frappe.db.commit()
		except Exception:
			frappe.log_error(title=f"Face machine cleanup: attendance rebuild failed for {d}", message=frappe.get_traceback())
	print(f"face machine cleanup: {deleted} repeat punches removed, {len(days)} student-days labelled, {len(dates)} days rebuilt")
