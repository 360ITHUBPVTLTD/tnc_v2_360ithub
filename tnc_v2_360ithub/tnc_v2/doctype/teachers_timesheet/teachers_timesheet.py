# Copyright (c) 2024, pankaj@360ithub.com and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import getdate, today
from frappe import _

class TeachersTimesheet(Document):

    import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate, today

class TeachersTimesheet(Document):
    def before_insert(self):
        # Validate that the date is not in the future
        if getdate(self.date) > getdate(today()):
            frappe.throw(_("You cannot create a timesheet for a future date."))

    def validate(self):
        # Perform all calculations and checks
        self.validate_date()
        self.minutes_from_times()
        self.check_lock()  # after the times are cleaned, so the class end is the real To Time
        self.calculate_totals()
        self.validate_single_activity()
        self.validate_unique_activities()
        self.validate_enabled_activities()
        self.block_duplicate_class()
        self.resolve_chapters()

    def on_trash(self):
        self.check_lock()

    def check_lock(self):
        """TNC Settings > Teachers: a timesheet can be filed or changed only for N hours after the class
        ended, i.e. the latest To Time on the timesheet (TNC, 3 and 7 Dec 2026). A timesheet with no class
        times counts from the end of its date. The office lifts the lock for everyone for a while (Lock
        paused until) or for one teacher (Teachers allowed late timesheets). Managers, Super Admins and the
        timesheet approvers are never locked, so approvals go through."""
        from datetime import timedelta
        from frappe.utils import format_datetime, format_time, get_datetime, now_datetime
        s = frappe.get_cached_doc("TNC Settings")
        hours = cint(s.get("timesheet_lock_hours"))
        if not hours or not self.date or frappe.flags.in_migrate or frappe.flags.in_patch:
            return
        now = now_datetime()
        class_end = self.class_end()
        deadline = (class_end or get_datetime(getdate(self.date)) + timedelta(days=1)) + timedelta(hours=hours)
        if now <= deadline:
            return
        if s.get("timesheet_lock_paused_until") and get_datetime(s.timesheet_lock_paused_until) > now:
            return
        if {"System Manager", "TNC Super Admin", "TNC Manager"} & set(frappe.get_roles()):
            return
        if frappe.session.user in {r.user for r in (s.get("teacher_timesheet_approval") or [])}:
            return
        for x in s.get("timesheet_lock_exceptions") or []:
            if x.teacher == self.teacher_id and x.until and get_datetime(x.until) > now:
                return
        # a deadline at midnight is shown as the last open minute (06-12-2026, 11:59 PM)
        last = deadline - timedelta(minutes=1) if deadline.time() == deadline.min.time() else deadline
        lines = [_("Class date: <b>{0}</b>").format(frappe.format_value(getdate(self.date), {"fieldtype": "Date"}))]
        if class_end:
            lines.append(_("Class ended: <b>{0}</b>").format(format_time(class_end.time(), "hh:mm a")))
        lines.append(_("Last time to fill: <b>{0}</b>").format(format_datetime(last, "dd-MM-yyyy, hh:mm a")))
        frappe.throw(_("A timesheet can be filled or changed only within {0} hours after the class ends.").format(hours) + "<br><br>" + "<br>".join(lines),
            title=_("Timesheet locked"))

    def class_end(self):
        """When the last class on this timesheet ended: its date at the latest To Time, or None when no
        row has class times. For a saved timesheet the stored times count, so moving a To Time later
        cannot reopen a locked timesheet."""
        from frappe.utils import get_datetime
        before = None if self.is_new() else (self.get_doc_before_save() or frappe.get_doc(self.doctype, self.name))
        rows = (before or self).get("activity_type") or []
        ends = [_clean_time(r.to_time) for r in rows if _clean_time(r.from_time) and _clean_time(r.to_time)]
        return get_datetime(f"{getdate(self.date)} {max(ends)}") if ends else None

    def validate_date(self):
        """The date is the day the classes were taught, never a day that has not come yet."""
        from frappe.utils import getdate, nowdate
        if self.date and getdate(self.date) > getdate(nowdate()):
            frappe.throw(_("The timesheet date cannot be in the future. Enter the day the class was taught."))

    def minutes_from_times(self):
        """A class row may carry From and To time (student attendance is matched against them);
        then its minutes are worked out from the two, never typed. Rows without times keep the
        quantity as entered (older app versions, non-class activities)."""
        from frappe.utils import time_diff_in_seconds
        for row in self.activity_type:
            # Frappe fills an empty Time with the clock at insert (seconds and microseconds set);
            # a picked time is always HH:MM:00. Anything else means "not given".
            row.from_time, row.to_time = _clean_time(row.from_time), _clean_time(row.to_time)
            is_class = bool(row.batch) or bool(frappe.db.get_value("Activity", row.activity_name, "is_class")) if row.activity_name else bool(row.batch)
            if is_class and not (row.from_time and row.to_time) and frappe.db.get_single_value("TNC Settings", "timesheet_class_time_required"):
                frappe.throw(_("Row {0}: a class needs From Time and To Time; the minutes come from them and student attendance is marked from them.").format(row.idx))
            if not (row.from_time or row.to_time):
                continue
            if not (row.from_time and row.to_time):
                frappe.throw(_("Row {0}: enter both From Time and To Time, or neither.").format(row.idx))
            secs = time_diff_in_seconds(str(row.to_time), str(row.from_time))
            if secs <= 0 and int(str(row.to_time).split(":")[0]) < 12:
                # "2:00" after a 10:00 start means 2:00 PM (12-hour pickers in the app)
                h, rest = str(row.to_time).split(":", 1)
                row.to_time = f"{int(h) + 12:02d}:{rest}"
                secs = time_diff_in_seconds(str(row.to_time), str(row.from_time))
            if secs <= 0:
                frappe.throw(_("Row {0}: To Time must be after From Time.").format(row.idx))
            if (row.uom or "Minute") == "Minute":
                row.qty = round(secs / 60)
            elif row.uom == "Hour":
                row.qty = round(secs / 3600, 2)

    def resolve_chapters(self):
        """Syllabus tracking: a row that names a subject and chapter must use a chapter of that
        subject; its number is stored so the Syllabus Progress report can count and order it."""
        for row in self.activity_type:
            row.chapter = (row.chapter or "").strip()
            if not row.subject and row.chapter:
                frappe.throw(_("Row {0}: choose the Subject before the Chapter.").format(row.idx))
            if not row.subject or not row.chapter:
                row.chapter_seq = None
                row.chapter_completed = 0
                row.chapter_status = None
                continue
            # Chapter Status (In progress / Completed) is what people pick; chapter_completed is
            # the flag the report reads. An older app sends only the flag, so either one counts.
            done = row.chapter_status == "Completed" or cint(row.chapter_completed)
            row.chapter_status = "Completed" if done else "In progress"
            row.chapter_completed = 1 if done else 0
            seq = frappe.db.get_value("Subject Chapter", {"parent": row.subject, "chapter_name": row.chapter}, "seq")
            if not seq:
                frappe.throw(_("Row {0}: '{1}' is not a chapter of {2}. Pick one from the list or add it to the subject first.").format(row.idx, row.chapter, row.subject))
            row.chapter_seq = seq

    def calculate_totals(self):
        """Calculates row amount based on Hourly rate and total sum"""
        self.grand_total = 0
        for activity in self.activity_type:
            # Ensure the rate (activity_fee) is present
            if not activity.activity_fee:
                # Assuming get_rate_for_activity is an imported helper 
                # or defined within the same controller
                activity.activity_fee = self.get_rate_helper(self.teacher_id, activity.activity_name)

            qty = flt(activity.qty)
            fee = flt(activity.activity_fee)

            # UPDATED: Direct calculation (Amount = Quantity * Rate)
            # We removed (qty / 60) because we are now treating the Qty as decimal hours.
            activity.amount = qty * fee

            self.grand_total += activity.amount

    def on_update(self):
        # an empty Time is stamped with the clock on save; keep a real blank for rows without a class time
        for row in self.activity_type:
            blank = {k: None for k in ("from_time", "to_time") if not _clean_time(row.get(k))}
            if blank:
                frappe.db.set_value("Activities", row.name, blank, update_modified=False)
                for k in blank:
                    row.set(k, None)

    def validate_single_activity(self):
        """Throws an error if the user tries to add more than one row"""
        if len(self.activity_type) > 1:
            frappe.throw(_("Only one activity entry is allowed per Timesheet."))

    def validate_unique_activities(self):
        """Redundant if only 1 row is allowed, but kept for logical safety"""
        activity_names = [activity.activity_name for activity in self.activity_type]
        if len(activity_names) != len(set(activity_names)):
            frappe.throw(_("Duplicate Activity Names are not allowed in the Timesheet."))

    def block_duplicate_class(self):
        """The same class filed twice: a teacher's class for this batch on this date that overlaps a class
        already on another timesheet of the same teacher (a double Save, or the same class typed again).
        A class counts for attendance and pay once, so the second timesheet is refused."""
        if not (self.teacher_id and self.date):
            return
        for row in self.activity_type:
            if not (row.batch and row.from_time and row.to_time):
                continue
            clash = frappe.db.sql("""select ts.name, a.from_time, a.to_time, a.subject from `tabActivities` a
                join `tabTeachers Timesheet` ts on ts.name = a.parent
                where ts.teacher_id = %(t)s and ts.date = %(d)s and ts.docstatus < 2 and ts.name != %(me)s
                and a.batch = %(b)s and a.from_time < %(to)s and a.to_time > %(fr)s limit 1""",
                {"t": self.teacher_id, "d": self.date, "me": self.name or "", "b": row.batch, "fr": row.from_time, "to": row.to_time}, as_dict=True)
            if clash:
                c = clash[0]
                frappe.throw(_("This class is already filed on timesheet {0} ({1}, {2} – {3}) for {4} on this date. A class can be filed only once; open that timesheet to change it.").format(
                    frappe.utils.get_link_to_form("Teachers Timesheet", c.name), c.subject or "", frappe.utils.format_time(c.from_time, "HH:mm"), frappe.utils.format_time(c.to_time, "HH:mm"), row.batch),
                    title=_("Class already filed"))

    def validate_enabled_activities(self):
        """A switched-off activity cannot be picked on a new line (the app may still offer it until
        it refreshes); timesheets saved before it was switched off keep it."""
        for row in self.activity_type:
            if not row.activity_name or not row.is_new() and frappe.db.get_value("Activities", row.name, "activity_name") == row.activity_name:
                continue
            if not frappe.db.get_value("Activity", row.activity_name, "enable"):
                frappe.throw(_("'{0}' is no longer used. Please pick another activity.").format(row.activity_name))

    def get_rate_helper(self, teacher_id, activity_name):
        """Helper to get rate if not set by client script"""
        from tnc_v2_360ithub.tnc_v2.doctype.teachers_timesheet.teachers_timesheet import get_rate_for_activity
        rate = get_rate_for_activity(teacher_id, activity_name)
        return flt(rate)


def _clean_time(value):
    """A class time as given (HH:MM:00) or None; the clock stamp Frappe puts on an empty Time field
    (seconds / microseconds present) is not a time anyone chose."""
    if not value:
        return None
    s = str(value)
    if "." in s:
        return None
    parts = s.split(":")
    if len(parts) < 2 or (len(parts) > 2 and parts[2] not in ("00", "0")):
        return None
    return f"{int(parts[0]):02d}:{parts[1]}:00"


@frappe.whitelist()
def get_rate_for_activity(teacher_id, activity_name):
    """
    Return the 'rate' for a specific activity in a given Teacher doc.
    If the activity or rate is missing, throw a custom message.
    """
    if not teacher_id:
        frappe.throw(_("Teacher ID is required."))
    if not activity_name:
        frappe.throw(_("Activity Name is required."))

    # Fetch the teacher doc
    teacher_doc = frappe.get_doc("Teacher", teacher_id)
    teacher_name = teacher_doc.full_name

    # Search for the matching activity
    for row in teacher_doc.teachers_activity_type:
        if row.activity_name == activity_name:
            if row.rate:
                return row.rate
            else:
                frappe.throw(_(
                    "Please set the Rate for activity '{0}' in Teacher '{1}'."
                ).format(activity_name, teacher_name))

    # frappe.throw(_(
    #     "Teacher '{0}' is not authorized to perform the activity '{1}'."
    # ).format(teacher_name, activity_name))




# teachers_timesheet.py

# import frappe
# from frappe import _
# from frappe.model.document import Document
# from frappe.utils import flt, getdate, today

# class TeachersTimesheet(Document):
#     def before_insert(self):
#         if getdate(self.date) > getdate(today()):
#             frappe.throw(_("You cannot create a timesheet for a future date."))

#     def validate(self):
#         self.calculate_totals()
#         self.validate_single_activity()
#         self.validate_unique_activities()

#     def calculate_totals(self):
#         """Calculates row amount based on Hourly rate and UOM"""
#         self.grand_total = 0
        
#         # Note: Using 'activity_type' as per your provided class loop
#         for activity in self.activity_type:
#             if not activity.activity_fee:
#                 activity.activity_fee = self.get_rate_helper(self.teacher_id, activity.activity_name)

#             # Fetch UOM from Activity Master if not present in row
#             if not activity.uom:
#                 activity.uom = frappe.db.get_value("Activity", activity.activity_name, "uom")

#             qty = flt(activity.qty)
#             fee = flt(activity.activity_fee)

#             # Logic based on UOM
#             if activity.uom == "Hour":
#                 # If Qty is entered in hours (e.g., 1.5 hours)
#                 activity.amount = qty * fee
#             elif activity.uom == "Minute":
#                 # If Qty is entered in minutes (e.g., 90 minutes)
#                 activity.amount = (qty / 60) * fee
#             else:
#                 # Default calculation for other units
#                 activity.amount = qty * fee

#             self.grand_total += activity.amount

#     def validate_single_activity(self):
#         if len(self.activity_type) > 1:
#             frappe.throw(_("Only one activity entry is allowed per Timesheet."))

#     def validate_unique_activities(self):
#         activity_names = [activity.activity_name for activity in self.activity_type]
#         if len(activity_names) != len(set(activity_names)):
#             frappe.throw(_("Duplicate Activity Names are not allowed."))

#     def get_rate_helper(self, teacher_id, activity_name):
#         from tnc_v2_360ithub.tnc_v2.doctype.teachers_timesheet.teachers_timesheet import get_rate_for_activity
#         rate = get_rate_for_activity(teacher_id, activity_name)
#         return flt(rate)

# @frappe.whitelist()
# def get_rate_for_activity(teacher_id, activity_name):
#     if not teacher_id or not activity_name:
#         return 0

#     # Fetch the teacher child table row to get the rate AND the current UOM
#     data = frappe.db.get_value("Teachers Activity Type", 
#         {"parent": teacher_id, "activity_name": activity_name}, 
#         ["rate", "uom"], as_dict=1)

#     if data:
#         return data
#     return {"rate": 0, "uom": ""}






import frappe

def update_uom_in_related_docs(doc, method):
    # Check if UOM was actually changed to avoid unnecessary database hits
    # _doc_before_save is available in on_update
    old_doc = doc.get_doc_before_save()
    if not old_doc or old_doc.uom == doc.uom:
        return

    # 1. Update Teacher Doctype (Child Table: teachers_activity_type)
    # We find all Teachers that have this activity in their child table
    teachers_to_update = frappe.get_all("Teachers Activity Type", 
        filters={"activity_name": doc.name}, 
        fields=["parent"]
    )
    
    teacher_parents = list(set([d.parent for d in teachers_to_update]))
    
    for parent in teacher_parents:
        frappe.db.sql("""
            UPDATE `tabTeachers Activity Type` 
            SET uom = %s 
            WHERE parent = %s AND activity_name = %s
        """, (doc.uom, parent, doc.name))

    # 2. Update Teachers Timesheet (Child Table: Activities, Status: Pending)
    # We find all Pending Timesheets that have this activity
    timesheets_to_update = frappe.get_all("Teachers Timesheet",
        filters={
            "status": "Pending",
            # "docstatus": 0 # Draft
        },
        fields=["name"]
    )
    
    ts_names = [ts.name for ts in timesheets_to_update]
    
    if ts_names:
        # Note: Ensure the child table name is correct. 
        # In your code it is 'activity_type', in your description you said 'Activities'
        frappe.db.sql("""
            UPDATE `tabActivities` 
            SET uom = %s 
            WHERE parent IN %s AND activity_name = %s
        """, (doc.uom, tuple(ts_names), doc.name))
        
    frappe.msgprint(f"Updated UOM to {doc.uom} in related Teachers and Pending Timesheets.")


@frappe.whitelist()
def get_chapters(subject):
    """Chapter names of a subject, in teaching order, for the timesheet picker (web and app)."""
    return [r.chapter_name for r in frappe.get_all("Subject Chapter", filters={"parent": subject}, fields=["chapter_name"], order_by="seq asc")]


def my_teacher(user=None):
    """The Teacher record behind the logged-in user, tried in order: the User Permission on Teacher
    (how v1 ties a login to a teacher), Teacher.email, then the Employee's Teacher field."""
    user = user or frappe.session.user
    return (frappe.db.get_value("User Permission", {"user": user, "allow": "Teacher"}, "for_value")
        or frappe.db.get_value("Teacher", {"email": user}, "name")
        or frappe.db.get_value("Employee", {"user_id": user, "custom_teacher": ["is", "set"]}, "custom_teacher"))


@frappe.whitelist()
def my_teacher_id():
    """App: which Teacher is the logged-in user. Works for teachers with or without an Employee record."""
    t = my_teacher()
    return {"teacher": t, "teacher_name": frappe.db.get_value("Teacher", t, "full_name") if t else None}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def subject_query(doctype, txt, searchfield, start, page_len, filters):
    """Subject picker: the logged-in teacher's own subjects first, then every other active subject.
    Works for the desk link field and for the app (same ordering)."""
    teacher = my_teacher()
    return frappe.db.sql("""
        select name, teacher_name from `tabSubject`
        where disabled = 0 and (name like %(txt)s or ifnull(teacher_name, '') like %(txt)s)
        order by if(teacher = %(teacher)s, 0, 1), sort_order, name
        limit %(start)s, %(page_len)s""", {"txt": f"%{txt}%", "teacher": teacher or "", "start": start, "page_len": page_len})


@frappe.whitelist()
def subjects_for_me():
    """App: active subjects with the logged-in teacher's own first; `mine` marks them."""
    teacher = my_teacher()
    rows = frappe.get_all("Subject", filters={"disabled": 0}, fields=["name", "teacher", "teacher_name"], order_by="sort_order asc, name asc")
    return sorted(({"name": r.name, "teacher_name": r.teacher_name, "mine": int(r.teacher == teacher)} for r in rows), key=lambda x: -x["mine"])
