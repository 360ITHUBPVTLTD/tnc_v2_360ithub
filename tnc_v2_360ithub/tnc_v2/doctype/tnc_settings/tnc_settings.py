import frappe
# Copyright (c) 2026, 360ITHub and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class TNCSettings(Document):
	def on_update(self):
		# "Online class entry" changed: apply it to every batch meeting the system made, so no new link is needed
		if self.has_value_changed("meet_entry") and not self.flags.in_install:
			frappe.enqueue("tnc_v2_360ithub.meet.apply_entry_rule_all", queue="short", enqueue_after_commit=True, job_id="meet-entry-rule", deduplicate=True)
		# "Admission valid for (months)" changed: it is the rule for every admission, old and new, so each
		# admission's Valid Till is worked out again from the date the student was first admitted
		if self.has_value_changed("admission_validity_months") and not self.flags.in_install:
			from tnc_v2_360ithub.admissions.shift import recompute_valid_till
			n = recompute_valid_till()
			frappe.msgprint(frappe._("Valid Till recalculated for {0} admission(s) at {1} month(s) from the admission date.").format(n, self.admission_validity_months or 12), alert=True)

	def validate(self):
		# the penalty recovery account must be a real (non-group) income account
		if self.get("penalty_account"):
			acc = frappe.db.get_value("Account", self.penalty_account, ["is_group", "root_type"], as_dict=True)
			if not acc or acc.is_group:
				frappe.throw(frappe._("Penalty recovery account: '{0}' is a group heading. Pick an actual account under it (for example an Indirect Income account for recovered penalties).").format(self.penalty_account))
			if acc.root_type != "Income":
				frappe.throw(frappe._("Penalty recovery account must be an Income account; '{0}' is {1}.").format(self.penalty_account, acc.root_type))
