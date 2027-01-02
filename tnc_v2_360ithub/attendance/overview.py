"""Attendance overview page: one student's attendance (days, subjects, holds) or a whole batch,
over a period. Reads Student Attendance and its class rows; nothing is computed here that the
nightly build has not already written."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate, get_first_day, get_last_day


def _pct(p, a):
	return round(flt(p) / (p + a) * 100, 1) if (p + a) else 0


@frappe.whitelist()
def get_overview(batch=None, student=None, from_date=None, to_date=None, all_time=0):
	if cint(all_time) and (student or batch):
		# from the first attendance day on record for this student / batch, up to today
		first = frappe.get_all("Student Attendance", filters={k: v for k, v in (("student", student), ("batch", batch)) if v},
			fields=["min(date) as d"])[0].d
		from_date, to_date = first or nowdate(), nowdate()
	from_date = getdate(from_date or get_first_day(nowdate()))
	to_date = getdate(to_date or get_last_day(nowdate()))
	from tnc_v2_360ithub.branding import institute_logo
	if student:
		return dict(student_overview(student, batch, from_date, to_date), logo=institute_logo())
	if batch:
		return dict(batch_overview(batch, from_date, to_date), logo=institute_logo())
	return {"batches": frappe.get_all("Student Batch", filters={"status": ["!=", "Completed"]}, fields=["name", "batch_name", "mode"], order_by="batch_name")}


def _days(filters, from_date, to_date):
	return frappe.get_all("Student Attendance", filters=dict(filters, date=["between", [from_date, to_date]]),
		fields=["name", "student", "student_name", "enrollment", "batch", "date", "status", "in_time", "out_time", "duration", "note", "source", "remarks", "classes_held", "classes_present", "classes_absent"],
		order_by="date asc")


def _classes(day_names):
	if not day_names:
		return []
	rows = frappe.get_all("Student Class Attendance", filters={"parent": ["in", day_names]},
		fields=["parent", "subject", "chapter", "teacher_name", "from_time", "to_time", "status", "covered_minutes", "class_minutes", "cover_pct"], order_by="from_time asc")
	dates = dict(frappe.get_all("Student Attendance", filters={"name": ["in", day_names]}, fields=["name", "date"], as_list=True))
	for r in rows:
		r.parent_date = str(dates.get(r.parent))
	return rows


def _subject_table(classes):
	subj = {}
	for c in classes:
		s = subj.setdefault(c.subject or _("(no subject)"), {"subject": c.subject or _("(no subject)"), "held": 0, "present": 0, "partial": 0, "absent": 0, "leave": 0, "minutes": 0, "sessions": set()})
		s["held"] += 1
		s["sessions"].add((c.parent_date, str(c.from_time)))
		s[{"Present": "present", "Late": "present", "Partial": "partial", "Leave": "leave"}.get(c.status, "absent")] += 1
		s["minutes"] += cint(c.covered_minutes)
	for s in subj.values():
		s["pct"] = _pct(s["present"], s["partial"] + s["absent"])
		s["classes"] = len(s.pop("sessions"))  # distinct class sessions (date + start time)
	return sorted(subj.values(), key=lambda s: s["pct"])


def student_overview(student, batch, from_date, to_date):
	filters = {"student": student}
	if batch:
		filters["batch"] = batch
	days = _days(filters, from_date, to_date)
	classes = _classes([d.name for d in days])
	by_day = {}
	for c in classes:
		by_day.setdefault(c.parent, []).append(c)
	for d in days:
		d.classes = by_day.get(d.name, [])
	st = frappe.db.get_value("Student", student, ["student_name", "status", "mobile", "biometric_id"], as_dict=True) or {}
	enrols = frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1}, fields=["name", "batch", "status", "hold_type", "hold_on", "hold_reason", "consecutive_absences"])
	counts = {k: sum(1 for d in days if d.status == k) for k in ("Present", "Late", "Partial", "Absent", "Leave")}
	present_days = counts["Present"] + counts["Late"]
	cls_present = sum(1 for c in classes if c.status in ("Present", "Late"))
	cls_counted = sum(1 for c in classes if c.status != "Leave")
	daily = [{"date": str(d.date), "status": d.status, "pct": (round(cint(d.classes_present) / cint(d.classes_held) * 100) if cint(d.classes_held) else (100 if d.status in ("Present", "Late") else 0))} for d in days]
	return {
		"student": dict(st, name=student), "enrolments": enrols, "from_date": from_date, "to_date": to_date, "daily": daily,
		"days": days, "subjects": _subject_table(classes),
		"totals": {"class_days": len(days), "present": present_days, "late": counts["Late"], "partial": counts["Partial"], "absent": counts["Absent"], "leave": counts["Leave"],
			"day_pct": _pct(present_days, counts["Absent"] + counts["Partial"]), "classes_held": len(classes), "classes_present": cls_present, "class_pct": _pct(cls_present, cls_counted - cls_present)},
	}


def batch_overview(batch, from_date, to_date):
	days = _days({"batch": batch}, from_date, to_date)
	classes = _classes([d.name for d in days])
	by_student = {}
	for d in days:
		s = by_student.setdefault(d.student, {"student": d.student, "student_name": d.student_name, "enrollment": d.enrollment, "days": 0, "present": 0, "late": 0, "partial": 0, "absent": 0, "leave": 0, "classes": 0, "classes_present": 0})
		s["days"] += 1
		s[d.status.lower()] += 1
		s["classes"] += cint(d.classes_held)
		s["classes_present"] += cint(d.classes_present)
	bio = _bio_map(by_student.keys())
	for s in by_student.values():
		s["biometric_id"] = bio.get(s["student"]) or ""
		s["day_pct"] = _pct(s["present"] + s["late"], s["absent"] + s["partial"])
		s["class_pct"] = _pct(s["classes_present"], s["classes"] - s["classes_present"])
		e = frappe.db.get_value("Student Batch Enrollment", s["enrollment"], ["status", "hold_type", "hold_on", "hold_reason", "consecutive_absences"], as_dict=True) or {}
		s.update({"enrol_status": e.get("status"), "hold_type": e.get("hold_type"), "hold_on": e.get("hold_on"), "hold_reason": e.get("hold_reason"), "consecutive_absences": cint(e.get("consecutive_absences"))})
	class_dates = sorted({str(d.date) for d in days})
	date_of = {d.name: str(d.date) for d in days}
	b = frappe.db.get_value("Student Batch", batch, ["batch_name", "mode"], as_dict=True) or {}
	enrolled = frappe.db.count("Student Batch Enrollment", {"batch": batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]})
	# status On Hold is the attendance (or manual) hold; a Fee Hold is a separate tick on the enrolment and is counted on Fee Overview
	# the card and its list read the same enrolments, so a student with no attendance rows in the period still shows
	held = frappe.get_all("Student Batch Enrollment", filters={"batch": batch, "docstatus": 1, "status": "On Hold"},
		fields=["student", "student_name", "hold_type", "hold_on", "hold_reason", "consecutive_absences"], order_by="hold_on desc, student_name")
	# the popup search says "name, mobile…": carry the mobile so a search by number finds the student
	mobiles = dict(frappe.get_all("Student", filters={"name": ["in", [h.student for h in held] or [""]]}, fields=["name", "mobile"], as_list=True))
	# fee visibility on the hold list (TNC 25 Dec): pending, overdue and Fee Hold from the same numbers as Fee Overview
	fees = {}
	if held:
		from tnc_v2_360ithub.admissions.fee_overview import _rows as fee_rows
		for f in fee_rows(batch=batch):
			fees[f.student] = f
	hbio = _bio_map([h.student for h in held])
	for h in held:
		h["mobile"] = mobiles.get(h.student) or ""
		h["biometric_id"] = hbio.get(h.student) or ""
		f = fees.get(h.student)
		h["fee"] = {"pending": f.pending, "overdue_amount": f.overdue_amount, "overdue_days": f.overdue_days, "fee_hold": f.fee_hold} if f else None
	on_hold = len(held)
	rows = sorted(by_student.values(), key=lambda s: (s["class_pct"] if s["classes"] else s["day_pct"], s["student_name"]))
	# per class day: share of students present (day level)
	per_day = {}
	for d in days:
		x = per_day.setdefault(str(d.date), {"present": 0, "total": 0})
		x["total"] += 1
		x["present"] += 1 if d.status in ("Present", "Late") else 0
	daily = [{"date": k, "pct": round(v["present"] / v["total"] * 100) if v["total"] else 0, "present": v["present"], "total": v["total"]} for k, v in sorted(per_day.items())]
	status_counts = {k: sum(1 for d in days if d.status == k) for k in ("Present", "Late", "Partial", "Absent", "Leave")}
	one = [d for d in days if (d.note or "").startswith(("In only", "Out only"))]
	# the saved day is refreshed by a punch only when the batch has a class that day; check the machine's own
	# punches too, so a student who has punched out since is not shown as "no OUT" (TNC 31 Dec 2026)
	if one:
		cnt = {(r.student, str(r.d)): r.n for r in frappe.db.sql("""select student, date(punch_time) d, count(*) n from `tabStudent Punch Log`
			where student in %(s)s and date(punch_time) in %(d)s and ifnull(device_id, '') not like 'MEET:%%'
			group by student, date(punch_time)""", {"s": list({d.student for d in one}), "d": list({str(d.date) for d in one})}, as_dict=True)}
		one = [d for d in one if cnt.get((d.student, str(d.date)), 0) < 2]
	# the student's mobile, so the office can call from the table (TNC, 3 Dec 2026)
	mobiles = dict(frappe.get_all("Student", filters={"name": ["in", list({d.student for d in one}) or [""]]}, fields=["name", "mobile"], as_list=True))
	sbio = _bio_map({d.student for d in one})
	single_punch = [{"name": d.name, "student": d.student, "student_name": d.student_name, "mobile": mobiles.get(d.student), "biometric_id": sbio.get(d.student) or "", "date": str(d.date), "status": d.status, "in_time": d.in_time, "out_time": d.out_time, "note": d.note}
		for d in one]
	# per class day: which classes ran (one entry per subject + time), and how many came
	day_detail = {}
	for c in classes:
		dd = day_detail.setdefault(date_of.get(c.parent), {"date": date_of.get(c.parent), "classes": {}})
		key = (c.subject, str(c.from_time), str(c.to_time))
		cl = dd["classes"].setdefault(key, {"subject": c.subject, "chapter": c.chapter, "teacher_name": c.teacher_name, "from_time": c.from_time, "to_time": c.to_time, "present": 0, "partial": 0, "absent": 0})
		cl[{"Present": "present", "Late": "present", "Partial": "partial"}.get(c.status, "absent")] += 1
	for k, v in per_day.items():
		day_detail.setdefault(k, {"date": k, "classes": {}})
		day_detail[k].update({"present": v["present"], "total": v["total"]})
	class_days_detail = [dict(v, classes=sorted(v["classes"].values(), key=lambda x: str(x["from_time"]))) for k, v in sorted(day_detail.items())]
	return {
		"batch": dict(b, name=batch), "from_date": from_date, "to_date": to_date, "enrolled": enrolled, "on_hold": on_hold, "held": held, "today": today_punches(batch, from_date, to_date),
		"class_days": len(class_dates), "classes_held": len({(date_of.get(c.parent), c.subject, str(c.from_time)) for c in classes}),
		"students": rows, "subjects": _subject_table(classes), "daily": daily, "status_counts": status_counts, "class_days_detail": class_days_detail, "single_punch": single_punch,
		"avg_pct": round(sum(s["day_pct"] for s in rows) / len(rows), 1) if rows else 0,
	}


def today_punches(batch, from_date=None, to_date=None):
	"""Who punched, straight from the punch log, before the teacher's timesheet marks the day (TNC, 3 Dec
	2026). Follows the dates chosen on the page (TNC, 8 Dec 2026); with no dates, today. One row per
	student per day: first IN and last OUT of that day."""
	today = nowdate()
	start, end = str(getdate(from_date or today)), str(getdate(to_date or from_date or today))
	empty = {"date": today, "from_date": start, "to_date": end, "is_today": start == end == today, "in": 0, "out": 0, "inside": 0, "rows": []}
	students = frappe.get_all("Student Batch Enrollment", filters={"batch": batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="student")
	if not students:
		return empty
	# a punch with no direction (one face machine sends "INOUT") counts by time: the first is the check-in and,
	# when there is more than one, the last is the check-out
	rows = frappe.db.sql("""select student, student_name, date(punch_time) date,
			coalesce(min(case when direction = 'IN' then punch_time end), min(case when ifnull(direction, '') = '' then punch_time end)) in_time,
			coalesce(max(case when direction = 'OUT' then punch_time end),
				case when sum(ifnull(direction, '') = '') > 1 then max(case when ifnull(direction, '') = '' then punch_time end) end) out_time, count(*) punches
		from `tabStudent Punch Log` where student in %(students)s and punch_time between %(start)s and %(end)s
		and ifnull(device_id, '') not like 'MEET:%%' group by student, student_name, date(punch_time)
		order by date(punch_time) desc, coalesce(min(case when direction = 'IN' then punch_time end), max(punch_time))""",
		{"students": students, "start": f"{start} 00:00:00", "end": f"{end} 23:59:59"}, as_dict=True)
	mobiles = dict(frappe.get_all("Student", filters={"name": ["in", list({r.student for r in rows}) or [""]]}, fields=["name", "mobile"], as_list=True))
	tbio = _bio_map({r.student for r in rows})
	# Fee Hold (TNC 2 Jan 2027): the machine still lets them in, but their punch is not counted as attendance -
	# the lists mark them, and the "not yet out" figure counts them separately so it matches the One punch table
	held = set(frappe.get_all("Student Batch Enrollment", filters={"batch": batch, "docstatus": 1, "status": ["in", ["Active", "On Hold"]],
		"fee_hold": 1, "student": ["in", list({r.student for r in rows}) or [""]]}, pluck="student"))
	for r in rows:
		r.mobile = mobiles.get(r.student)
		r.biometric_id = tbio.get(r.student) or ""
		r.fee_hold = 1 if r.student in held else 0
		r.date = str(r.date)
		r.in_time, r.out_time = (str(r.in_time)[11:19] if r.in_time else None), (str(r.out_time)[11:19] if r.out_time else None)
	return dict(empty, **{"in": sum(1 for r in rows if r.in_time), "out": sum(1 for r in rows if r.out_time),
		"inside": sum(1 for r in rows if r.in_time and not r.out_time),
		"inside_held": sum(1 for r in rows if r.in_time and not r.out_time and r.fee_hold), "rows": rows})


def _bio_map(students):
	"""Biometric ID of each student (TNC 28 Dec 2026: shown first in every attendance list)."""
	return dict(frappe.get_all("Student", filters={"name": ["in", list(students) or [""]]}, fields=["name", "biometric_id"], as_list=True))


def _hm(t):
	"""A Time / timedelta as HH:MM ('' when empty)."""
	if not t:
		return ""
	h, m = (str(t).split(":") + ["0"])[:2]
	return f"{int(h):02d}:{int(m):02d}"


@frappe.whitelist()
def student_tab(student, period="month"):
	"""Student > Attendance tab (TNC, 11 Dec 2026): one line of totals per batch and one list of every
	attendance day, all batches together, newest first; this month / last month / all time."""
	frappe.has_permission("Student", "read", student, throw=True)
	from frappe.utils import add_days
	today = getdate(nowdate())
	if period == "all":
		first = frappe.get_all("Student Attendance", filters={"student": student}, fields=["min(date) as d"])[0].d
		from_date = getdate(first or today)
	if period == "last":
		from_date = get_first_day(add_days(get_first_day(today), -1))
		to_date = get_last_day(from_date)
	elif period != "all":
		from_date = get_first_day(today)
	to_date = to_date if period == "last" else today
	days = frappe.get_all("Student Attendance", filters={"student": student, "date": ["between", [from_date, to_date]]},
		fields=["name", "date", "batch", "status", "in_time", "out_time"], order_by="date desc, batch asc")
	classes = {}
	if days:
		for c in frappe.get_all("Student Class Attendance", filters={"parent": ["in", [x.name for x in days]]},
				fields=["parent", "subject", "from_time", "to_time", "status"], order_by="from_time asc"):
			classes.setdefault(c.parent, []).append({"subject": c.subject or "", "from": _hm(c.from_time), "to": _hm(c.to_time), "status": c.status})
	enrols = frappe.get_all("Student Batch Enrollment", filters={"student": student, "docstatus": 1},
		fields=["batch", "status", "fee_hold"], order_by="enrollment_date desc, creation desc")
	summary = []
	for e in enrols:
		d = [x for x in days if x.batch == e.batch]
		present = sum(1 for x in d if x.status in ("Present", "Late"))
		absent = sum(1 for x in d if x.status in ("Absent", "Partial"))
		summary.append({"batch": e.batch, "status": e.status, "fee_hold": cint(e.fee_hold), "days": len(d), "present": present,
			"absent": absent, "pct": _pct(present, absent)})
	rows = [{"date": str(x.date), "batch": x.batch, "status": x.status, "in": _hm(x.in_time), "out": _hm(x.out_time),
		"classes": classes.get(x.name, [])} for x in days]
	for b in summary:
		cl = [c for x in rows if x["batch"] == b["batch"] for c in x["classes"]]
		b["classes"] = len(cl)
		b["classes_present"] = sum(1 for c in cl if c["status"] in ("Present", "Late"))
	return {"from_date": str(from_date), "to_date": str(to_date), "summary": summary, "rows": rows}
