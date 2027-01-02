"""Enquiry Overview page: the enquiry pipeline at a glance for one batch, one counsellor, or
everything. Counts come straight from Student Enquiry, Student Follow-Up and Demo Class; nothing
is stored. Counsellors (no manager role) only ever see their own enquiries."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate, date_diff

MANAGER_ROLES = {"TNC Manager", "TNC Super Admin", "System Manager"}
OPEN = ("New", "Demo Scheduled", "Demo Attended")


def _outcome(notes):
	"""What was said on the call: the text after the last 'Outcome:' (log_outcome appends it), else the whole note."""
	n = (notes or "").strip()
	return n.rsplit("Outcome:", 1)[-1].strip() if "Outcome:" in n else n


def _plan(notes):
	"""What the pending call is for: the note without any earlier outcome lines."""
	return (notes or "").split("Outcome:", 1)[0].strip()


def _rate(converted, total):
	return round(flt(converted) / total * 100, 1) if total else 0


def is_manager(user=None):
	"""Who sees every counsellor's enquiries: the manager roles, plus the users listed under
	TNC Settings > Admissions > "Users who see all enquiries"."""
	user = user or frappe.session.user
	if user == "Administrator" or MANAGER_ROLES & set(frappe.get_roles(user)):
		return True
	return user in [r.user for r in (frappe.get_cached_doc("TNC Settings").get("overview_users") or []) if r.user]


@frappe.whitelist()
def sees_all():
	"""For the pages: whether the current user gets the Counsellor / Everyone filters."""
	return is_manager()


@frappe.whitelist()
def batch_options():
	"""Batch filter choices: every batch."""
	return [{"value": b.name, "label": b.batch_name or b.name} for b in frappe.get_all("Student Batch", fields=["name", "batch_name"], order_by="status, batch_name")]


@frappe.whitelist()
def get_overview(batch=None, counsellor=None, from_date=None, to_date=None):
	manager = is_manager()
	if not manager:
		counsellor = frappe.session.user  # a counsellor sees their own enquiries whatever the request says
	filters = {}
	if batch:
		filters["batch_interested"] = batch
	if counsellor:
		filters["counsellor"] = counsellor
	ENQ_FIELDS = ["name", "student_name", "mobile", "status", "enquiry_date", "counsellor", "next_follow_up", "batch_interested", "course_interested",
		"preferred_mode", "source", "converted_on", "lost_reason", "lost_on", "student", "creation"]
	period = bool(from_date and to_date)
	if period:
		filters["enquiry_date"] = ["between", [getdate(from_date), getdate(to_date)]]
	enquiries = frappe.get_all("Student Enquiry", filters=filters, order_by="enquiry_date desc, creation desc", fields=ENQ_FIELDS)
	for e in enquiries:
		e.in_period = True
	if period:
		# the day's work (TNC, 3 Dec 2026): with Today / Yesterday / a week chosen, follow-ups due today and
		# overdue ones belong to older enquiries too. They are fetched as well and shown separately; the
		# counts, charts and tables of the period stay about the period's enquiries only.
		outside = dict(filters, status=["in", OPEN], name=["not in", [e.name for e in enquiries] or [""]])
		outside.pop("enquiry_date", None)
		for e in frappe.get_all("Student Enquiry", filters=outside, order_by="enquiry_date desc", fields=ENQ_FIELDS):
			e.in_period = False
			enquiries.append(e)
	names = [e.name for e in enquiries]
	today = getdate(nowdate())

	# follow-ups per enquiry: how many were done, what is still open and when it is due
	fups = frappe.get_all("Student Follow-Up", filters={"reference_type": "Student Enquiry", "reference_name": ["in", names or [""]]},
		fields=["name", "reference_name", "status", "purpose", "followup_type", "follow_up_date", "next_follow_up_date", "notes", "assigned_to", "modified"],
		order_by="modified desc")
	by_enq = {}
	for f in fups:
		x = by_enq.setdefault(f.reference_name, {"done": 0, "open": 0, "last_on": None, "last_notes": None, "next_on": None, "open_name": None, "open_notes": None})
		if f.status == "Closed":
			x["done"] += 1
			if not x["last_on"] or (f.follow_up_date and getdate(f.follow_up_date) > getdate(x["last_on"])):
				x["last_on"], x["last_notes"] = f.follow_up_date, _outcome(f.notes)
		else:
			x["open"] += 1
			if f.next_follow_up_date and (not x["next_on"] or getdate(f.next_follow_up_date) < getdate(x["next_on"])):
				x["next_on"], x["open_name"], x["open_notes"] = f.next_follow_up_date, f.name, _plan(f.notes)

	# demos per enquiry
	demos = frappe.get_all("Demo Class", filters={"enquiry": ["in", names or [""]]}, fields=["enquiry", "result", "demo_date", "batch"], order_by="demo_date desc")
	demo_of = {}
	for d in demos:
		x = demo_of.setdefault(d.enquiry, {"scheduled": 0, "attended": 0, "last": None})
		x["scheduled"] += 1
		x["attended"] += 1 if d.result == "Attended" else 0
		x["last"] = x["last"] or d

	user_names = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", list({e.counsellor for e in enquiries if e.counsellor} | {f.assigned_to for f in fups if f.assigned_to} or {""})]}, fields=["name", "full_name"])}
	batch_names = {b.name: b.batch_name for b in frappe.get_all("Student Batch", fields=["name", "batch_name"])}

	enq_of = {e.name: e for e in enquiries}
	# Biometric ID of the admitted student (TNC 25 Dec): shown serial-wise so a skipped number is caught at once
	bio_of, old_of = {}, {}
	has_old = frappe.get_meta("Student").has_field("old_registration_no")
	for s in frappe.get_all("Student", filters={"name": ["in", [e.student for e in enquiries if e.student] or [""]]},
			fields=["name", "biometric_id"] + (["old_registration_no"] if has_old else [])):
		bio_of[s.name] = s.biometric_id
		old_of[s.name] = (s.get("old_registration_no") or "").strip()
	# the number each student has in each batch's own series, for the missing-number check (TNC 2 Jan 2027):
	# in a completed batch a student who later got a new Biometric ID is counted by the old number; in a running
	# batch a student who came from a completed batch (renewed, old-series number) is left out of its series
	completed = set(frappe.get_all("Student Batch", filters={"status": "Completed"}, pluck="name"))
	renewed = {(r.student, r.batch) for r in frappe.db.sql("""select e.student, e.batch from `tabStudent Batch Enrollment` e
		where e.docstatus = 1 and e.student in %(s)s and exists (select 1 from `tabStudent Batch Enrollment` o where o.student = e.student
		and o.docstatus = 1 and o.status = 'Completed' and o.batch != e.batch and o.batch in %(c)s)""",
		{"s": [e.student for e in enquiries if e.student] or [""], "c": list(completed) or [""]}, as_dict=True)}
	rows = []
	for e in enquiries:
		f = by_enq.get(e.name, {"done": 0, "open": 0, "last_on": None, "last_notes": None, "next_on": None, "open_name": None, "open_notes": None})
		dm = demo_of.get(e.name, {"scheduled": 0, "attended": 0, "last": None})
		nxt = f["next_on"] or (e.next_follow_up if e.status in OPEN else None)
		due = None
		if e.status in OPEN and nxt:
			due = "overdue" if getdate(nxt) < today else "today" if getdate(nxt) == today else "upcoming"
		rows.append({
			"name": e.name, "student_name": e.student_name, "mobile": e.mobile, "status": e.status, "enquiry_date": e.enquiry_date, "creation": e.creation,
			"counsellor": e.counsellor, "counsellor_name": user_names.get(e.counsellor) or e.counsellor or "", "batch": e.batch_interested,
			"batch_name": batch_names.get(e.batch_interested) or e.batch_interested or "", "mode": e.preferred_mode, "source": e.source,
			"converted_on": e.converted_on, "lost_reason": e.lost_reason, "student": e.student,
			"biometric_id": (bio_of.get(e.student) or "").strip() if e.student else "",
			"old_registration_no": old_of.get(e.student, "") if e.student else "",
			"series_no": (old_of.get(e.student) or (bio_of.get(e.student) or "").strip()) if e.batch_interested in completed
				else ("" if (e.student, e.batch_interested) in renewed else (bio_of.get(e.student) or "").strip()) if e.student else "",
			"followups_done": f["done"], "followups_open": f["open"], "last_followup_on": f["last_on"], "last_followup_notes": f["last_notes"],
			"next_followup_on": nxt, "next_followup": f["open_name"], "next_followup_notes": f["open_notes"], "due": due,
			"demo_attended": dm["attended"] > 0 or e.status == "Demo Attended", "demos": dm["scheduled"],
			"hot": e.status in OPEN and (dm["attended"] > 0 or e.status == "Demo Attended"),  # attended a demo, not yet admitted or lost
			"days_open": date_diff(today, e.enquiry_date) if e.status in OPEN and e.enquiry_date else None,
			"in_period": e.in_period,
		})
		# work order of the Remaining list (client video, 30 Oct): enquiries with a follow-up on top, soonest date first
		# (overdue, today, upcoming), then the ones nobody has called yet, newest first; admitted and lost at the end
		r = rows[-1]
		r["work"] = (0 if due == "overdue" else 1 if due == "today" else 2 if due == "upcoming" else 3) if e.status in OPEN else 4 if e.status == "Converted" else 5
		r["group"] = "followup" if r["work"] <= 2 else "fresh" if r["work"] == 3 else "closed"
	# older enquiries are kept only when their follow-up is due today or overdue
	rows = [r for r in rows if r["in_period"] or r["due"] in ("today", "overdue")]
	rows.sort(key=lambda r: (r["work"], str(r["next_followup_on"] or "") if r["work"] <= 2 else ""))  # stable: newest enquiry first where dates tie
	prows = [r for r in rows if r["in_period"]]  # the period's own enquiries: totals, charts, buckets
	pnames = {r["name"] for r in prows}

	def bucket(key, label_of):
		out = {}
		for r in prows:
			k = r[key] or ""
			x = out.setdefault(k, {"key": k, "label": label_of(k), "total": 0, "open": 0, "demo": 0, "converted": 0, "lost": 0, "due_today": 0, "overdue": 0, "no_followup": 0})
			x["total"] += 1
			x["converted" if r["status"] == "Converted" else "lost" if r["status"] == "Lost" else "open"] += 1
			x["demo"] += 1 if r["hot"] else 0
			x["due_today"] += 1 if r["due"] == "today" else 0
			x["overdue"] += 1 if r["due"] == "overdue" else 0
			x["no_followup"] += 1 if r["status"] in OPEN and not r["followups_done"] and not r["followups_open"] else 0
		for x in out.values():
			x["rate"] = _rate(x["converted"], x["total"])
		return sorted(out.values(), key=lambda x: (-x["total"], x["label"]))

	status_counts = {k: sum(1 for r in prows if r["status"] == k) for k in ("New", "Demo Scheduled", "Demo Attended", "Converted", "Lost")}
	total = len(prows)
	converted = status_counts["Converted"]
	# enquiries over time: by day when the span is short, by month otherwise
	dates = [getdate(r["enquiry_date"]) for r in prows if r["enquiry_date"]]
	by_month = bool(dates) and date_diff(max(dates), min(dates)) > 62
	trend = {}
	for r in prows:
		if not r["enquiry_date"]:
			continue
		d = getdate(r["enquiry_date"])
		k = d.strftime("%Y-%m") if by_month else str(d)
		t = trend.setdefault(k, {"key": k, "total": 0, "converted": 0})
		t["total"] += 1
		t["converted"] += 1 if r["status"] == "Converted" else 0
	# fill the gaps so the chart has one bar per day (or month) over the whole span
	if dates:
		from frappe.utils import add_days, add_months
		lo, hi = min(dates), max(max(dates), today if not to_date else getdate(to_date))
		if by_month:
			k, end = lo.replace(day=1), hi.replace(day=1)
			while k <= end:
				trend.setdefault(k.strftime("%Y-%m"), {"key": k.strftime("%Y-%m"), "total": 0, "converted": 0})
				k = add_months(k, 1)
		else:
			k = lo
			while k <= hi:
				trend.setdefault(str(k), {"key": str(k), "total": 0, "converted": 0})
				k = add_days(k, 1)
	lost_reasons = {}
	for r in prows:
		if r["status"] == "Lost":
			lost_reasons[r["lost_reason"] or _("(no reason)")] = lost_reasons.get(r["lost_reason"] or _("(no reason)"), 0) + 1
	b = frappe.db.get_value("Student Batch", batch, ["batch_name", "mode", "status", "seats"], as_dict=True) if batch else None
	live = _enrolled_statuses(batch) if b else ("Active", "On Hold")
	enrolled = frappe.db.count("Student Batch Enrollment", {"batch": batch, "docstatus": 1, "status": ["in", list(live)]}) if b else None
	# enrolled students whose enquiry is not for this batch: added from another batch (one person has one
	# enquiry), or enrolled with no enquiry. This is why "enrolled" can be more than "converted enquiries".
	enrolled_other = frappe.db.sql(f"""select count(distinct e.student) from `tabStudent Batch Enrollment` e
		where e.batch = %s and e.docstatus = 1 and e.status in {live}
		and not exists(select 1 from `tabStudent Enquiry` k where k.student = e.student and k.status = 'Converted' and k.batch_interested = %s)""", (batch, batch))[0][0] if b else None
	# the other direction: a converted enquiry of this batch whose student is not running in it (enrolled in
	# another batch, left, or not admitted yet). enrolled = converted (all time) + enrolled_other - converted_elsewhere
	converted_elsewhere = frappe.db.sql(f"""select count(*) from `tabStudent Enquiry` k where k.batch_interested = %s and k.status = 'Converted'
		and not exists(select 1 from `tabStudent Batch Enrollment` e where e.student = k.student and e.batch = %s and e.docstatus = 1 and e.status in {live})""", (batch, batch))[0][0] if b else None
	from tnc_v2_360ithub.branding import institute_logo
	# every Biometric ID in use (any student, any batch, and staff): a number in none of these is really skipped
	from tnc_v2_360ithub.essl import _numbers
	bio_taken = _numbers(frappe.get_all("Student", filters={"biometric_id": ["is", "set"]}, pluck="biometric_id"))
	# an old register number of a student who rejoined under a new Biometric ID is used, not missing
	if frappe.get_meta("Student").has_field("old_registration_no"):
		bio_taken |= _numbers(frappe.get_all("Student", filters={"old_registration_no": ["is", "set"]}, pluck="old_registration_no"))
	if frappe.db.has_column("Employee", "attendance_device_id"):
		bio_taken |= _numbers(frappe.get_all("Employee", filters={"attendance_device_id": ["is", "set"]}, pluck="attendance_device_id"))
	return {
		"bio_taken": sorted(bio_taken),
		"logo": institute_logo(), "manager": manager, "batch": dict(b, name=batch) if b else None, "counsellor": counsellor, "counsellor_name": user_names.get(counsellor) or (frappe.db.get_value("User", counsellor, "full_name") if counsellor else None),
		"from_date": from_date or None, "to_date": to_date or None, "enrolled": enrolled, "enrolled_other": enrolled_other, "converted_elsewhere": converted_elsewhere,
		"total": total, "converted": converted, "lost": status_counts["Lost"], "open": total - converted - status_counts["Lost"],
		"demo_attended": sum(1 for r in prows if r["hot"]), "rate": _rate(converted, total),
		"open_new": sum(1 for r in prows if r["status"] in OPEN and not r["hot"] and r["status"] != "Demo Scheduled"), "open_scheduled": sum(1 for r in prows if r["status"] == "Demo Scheduled" and not r["hot"]),
		# due today / overdue: every open enquiry, not only the period's (the day's work)
		"due_today": sum(1 for r in rows if r["due"] == "today"), "overdue": sum(1 for r in rows if r["due"] == "overdue"),
		"due_outside": sum(1 for r in rows if not r["in_period"]),
		"upcoming": sum(1 for r in prows if r["due"] == "upcoming"),
		"no_followup": sum(1 for r in prows if r["status"] in OPEN and not r["followups_done"] and not r["followups_open"]),
		"followups_done": sum(r["followups_done"] for r in prows),
		"done_list": [{"name": f.name, "enquiry": f.reference_name, "student_name": enq_of.get(f.reference_name, {}).get("student_name"), "mobile": enq_of.get(f.reference_name, {}).get("mobile"),
			"purpose": f.purpose, "followup_type": f.followup_type, "follow_up_date": f.follow_up_date, "notes": f.notes, "done_by": user_names.get(f.assigned_to) or f.assigned_to or ""}
			for f in sorted((f for f in fups if f.status == "Closed" and f.reference_name in pnames), key=lambda f: str(f.follow_up_date or ""), reverse=True)],
		"status_counts": status_counts, "trend": sorted(trend.values(), key=lambda t: t["key"]), "trend_by_month": by_month,
		"by_batch": bucket("batch", lambda k: batch_names.get(k) or k or _("(no batch)")),
		"by_counsellor": bucket("counsellor", lambda k: user_names.get(k) or k or _("(no counsellor)")),
		"by_source": bucket("source", lambda k: k or _("(no source)")),
		"lost_reasons": sorted(({"reason": k, "count": v} for k, v in lost_reasons.items()), key=lambda x: -x["count"]),
		"enquiries": rows,
	}


def _enrolled_statuses(batch):
	"""Who counts as enrolled in a batch: Active / On Hold; in a Completed batch its Completed students too
	(Old Offline Batch, Dec 2026: they finished there, they did not go to another batch)."""
	if frappe.db.get_value("Student Batch", batch, "status") == "Completed":
		return ("Active", "On Hold", "Completed")
	return ("Active", "On Hold")


@frappe.whitelist()
def enrolment_gap(batch):
	"""Plain answer to "why is enrolled not equal to converted" for a batch, person by person.
	came_in: students in this batch whose enquiry named another batch, with how they got here.
	went_out: enquiries for this batch whose student is in another batch, with why."""
	frappe.has_permission("Student", "read", throw=True)
	run = f"e.docstatus = 1 and e.status in {_enrolled_statuses(batch)}"

	def how(e):
		r = e.remarks or ""
		if r.startswith("Shifted from"):
			return _("Shifted here from {0}").format(frappe.db.get_value("Student Batch Enrollment", e.previous_enrollment, "batch") or "")
		if e.also_in != "—":
			# in another batch as well: this one is an extra batch on top of it
			return _("Extra batch, free") if not flt(e.net_payable) else _("Extra batch, paid")
		return _("Admitted here, though the enquiry named another batch")

	came_in = []
	for e in frappe.db.sql(f"""select e.name, e.student, e.remarks, e.net_payable, e.previous_enrollment, s.student_name, s.mobile
		from `tabStudent Batch Enrollment` e join `tabStudent` s on s.name = e.student
		where e.batch = %s and {run}
		and not exists(select 1 from `tabStudent Enquiry` k where k.student = e.student and k.status = 'Converted' and k.batch_interested = %s)
		order by s.student_name""", (batch, batch), as_dict=True):
		e.enquiry_batch = ", ".join(frappe.get_all("Student Enquiry", filters={"student": e.student}, pluck="batch_interested", distinct=True)) or _("no enquiry")
		e.also_in = ", ".join(frappe.get_all("Student Batch Enrollment", filters={"student": e.student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]], "batch": ["!=", batch]}, pluck="batch")) or "—"
		e.how = how(e)

		came_in.append(e)
	# renewed: students who finished an earlier batch (Old Offline Batch) and joined this one; their enquiry may
	# name this batch, but they still came from the earlier one (TNC 29 Dec 2026)
	seen = {e.student for e in came_in}
	for e in frappe.db.sql(f"""select e.name, e.student, e.remarks, e.net_payable, e.previous_enrollment, s.student_name, s.mobile,
			group_concat(distinct o.batch) as old_batch
		from `tabStudent Batch Enrollment` e join `tabStudent` s on s.name = e.student
		join `tabStudent Batch Enrollment` o on o.student = e.student and o.docstatus = 1 and o.status = 'Completed' and o.batch != e.batch
		where e.batch = %s and {run} group by e.name order by s.student_name""", batch, as_dict=True):
		if e.student in seen:
			continue
		e.enquiry_batch = ", ".join(frappe.get_all("Student Enquiry", filters={"student": e.student}, pluck="batch_interested", distinct=True)) or _("no enquiry")
		e.also_in = e.old_batch + " (" + _("completed") + ")"
		e.how = _("Renewed from {0}").format(e.old_batch)
		came_in.append(e)

	went_out = []
	for k in frappe.db.sql(f"""select k.name enquiry, k.student, k.student_name, k.mobile from `tabStudent Enquiry` k
		where k.batch_interested = %s and k.status = 'Converted'
		and not exists(select 1 from `tabStudent Batch Enrollment` e where e.student = k.student and e.batch = %s and {run})
		order by k.student_name""", (batch, batch), as_dict=True):
		k.now_in = ", ".join(frappe.get_all("Student Batch Enrollment", filters={"student": k.student, "docstatus": 1, "status": ["in", ["Active", "On Hold"]]}, pluck="batch")) or _("no batch now")
		shifted = frappe.db.get_value("Student Batch Enrollment", {"student": k.student, "batch": batch, "docstatus": 1, "status": "Shifted"}, "name")
		left = frappe.db.get_value("Student Batch Enrollment", {"student": k.student, "batch": batch, "docstatus": 1}, "status")
		k.why = _("Shifted to the next batch") if shifted else _("Left / completed {0}").format(batch) if left else _("Admitted into a different batch")
		went_out.append(k)
	return {"came_in": came_in, "went_out": went_out}


@frappe.whitelist()
def log_call(enquiry, notes, followup_type="Call", next_date=None, planned=0):
	"""Record a follow-up on an open enquiry, straight from the Enquiry Overview.
	Default: a call made now: one Closed follow-up with what was said, and an Open one for the
	next date when given. `planned`: no call yet, only an Open follow-up for `next_date` with
	what to do; an already pending one is re-dated instead of closed."""
	enq = frappe.get_doc("Student Enquiry", enquiry)
	enq.check_permission("write")
	if not (notes or "").strip():
		frappe.throw(_("Write what to discuss.") if cint(planned) else _("Write what was said."))
	assignee = enq.counsellor or frappe.session.user
	# an open follow-up on this enquiry is the call being made: close it with the outcome
	pending = frappe.get_all("Student Follow-Up", filters={"reference_type": "Student Enquiry", "reference_name": enquiry, "status": "Open", "purpose": ["!=", "Fee"]},
		order_by="next_follow_up_date asc, creation asc", limit=1, pluck="name")
	if cint(planned):
		if not next_date:
			frappe.throw(_("Choose the follow-up date."))
		if pending:
			f = frappe.get_doc("Student Follow-Up", pending[0])
			f.update({"next_follow_up_date": getdate(next_date), "notes": notes.strip(), "followup_type": followup_type})
			f.save()
			return {"done": None, "next": f.name, "updated": True}
		nxt = frappe.get_doc({"doctype": "Student Follow-Up", "reference_type": "Student Enquiry", "reference_name": enquiry, "purpose": "Enquiry",
			"follow_up_date": nowdate(), "next_follow_up_date": next_date, "followup_type": followup_type, "notes": notes.strip(), "assigned_to": assignee, "status": "Open"}).insert()
		return {"done": None, "next": nxt.name}
	if pending:
		from tnc_v2_360ithub.admissions.followups import log_outcome
		r = log_outcome(pending[0], notes.strip(), next_follow_up_date=next_date or None, followup_type=followup_type, close=1)
		return {"done": r["closed"], "next": r["next"]}
	done = frappe.get_doc({"doctype": "Student Follow-Up", "reference_type": "Student Enquiry", "reference_name": enquiry, "purpose": "Enquiry",
		"follow_up_date": nowdate(), "followup_type": followup_type, "notes": notes.strip(), "done_by": frappe.session.user, "assigned_to": assignee, "status": "Closed"}).insert()
	nxt = None
	if next_date:
		nxt = frappe.get_doc({"doctype": "Student Follow-Up", "reference_type": "Student Enquiry", "reference_name": enquiry, "purpose": "Enquiry",
			"follow_up_date": nowdate(), "next_follow_up_date": next_date, "followup_type": followup_type, "notes": notes.strip(), "assigned_to": assignee, "status": "Open"}).insert()
	return {"done": done.name, "next": nxt.name if nxt else None}

