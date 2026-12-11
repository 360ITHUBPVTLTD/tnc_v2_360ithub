// Copyright (c) 2026, 360ITHub and contributors
frappe.ui.form.on("Student Batch", {
	// the fee is copied from the course but a batch can have its own: on a new batch, or when the fee
	// is changed, the save asks to confirm the amount every admission into this batch will charge
	validate(frm) {
		// marking the batch Completed completes every admission in it: say what that does before saving
		if (!frm.is_new() && frm.doc.status === "Completed" && frm.__saved_status !== "Completed" && !frm.__complete_ok) {
			frappe.validated = false;
			frappe.xcall("tnc_v2_360ithub.tnc_v2.doctype.student_batch.student_batch.completion_preview", { batch: frm.doc.name }).then((p) => {
				const money = (v) => format_currency(v, "INR", 0);
				frappe.confirm(`<p>${__("Mark {0} as Completed?", [`<b>${frappe.utils.escape_html(frm.doc.batch_name || frm.doc.name)}</b>`])}</p>
					<ul style="margin:6px 0 10px 18px;padding:0">
					<li>${__("{0} student(s) in this batch become Completed. Attendance for this batch stops.", [`<b>${p.students}</b>`])}</li>
					<li>${__("They no longer show in the running lists. They stay findable under this batch on the Student list and in reports.")}</li>
					<li>${p.with_pending ? __("{0} of them still owe {1} in total: that stays in Fee Overview until paid.", [`<b>${p.with_pending}</b>`, `<b>${money(p.pending)}</b>`]) : __("Nobody has a pending fee.")}</li>
					<li>${__("A student who moved on to a next batch should be shifted before this (Student > Shift to next batch).")}</li></ul>`,
					() => { frm.__complete_ok = true; frm.save().finally(() => { frm.__complete_ok = false; }); });
			});
			return;
		}
		const fee = flt(frm.doc.standard_fee), saved = frm.is_new() ? null : flt(frm.__saved_fee);
		if (frm.__fee_ok || (!frm.is_new() && fee === saved)) return;
		frappe.validated = false;
		const money = (v) => format_currency(v, frappe.defaults.get_default("currency") || "INR", 0);
		frappe.db.get_value("Course", frm.doc.course, "default_fee").then((r) => {
			const course_fee = flt((r.message || {}).default_fee), esc = frappe.utils.escape_html;
			const batch = esc(frm.doc.batch_name || frm.doc.name || ""), course = esc(frm.doc.course || "");
			const same = course_fee === fee;
			const why = frm.is_new()
				? (same ? __("This fee was copied from the course {0}. If this batch has a different fee, change it before saving.", [`<b>${course}</b>`])
					: __("The course {0} fee is {1}; this batch is set to a different fee.", [`<b>${course}</b>`, money(course_fee)]))
				: __("The fee was {0} and is being changed to {1}. Students already admitted keep their old fee.", [`<b>${money(saved)}</b>`, `<b>${money(fee)}</b>`]);
			const d = new frappe.ui.Dialog({
				title: __("Is this the correct fee for batch {0}?", [batch]),
				fields: [{ fieldtype: "HTML", options: `
					<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin:0 0 10px;padding:8px 14px;border-radius:8px;border:1px solid var(--blue-300,#93c5fd);background:var(--blue-50,#eff6ff);color:var(--blue-700,#1d4ed8)">
						<div><div class="small">${__("Batch")}</div><div style="font-size:15px;font-weight:700">${batch}</div></div>
						<div style="text-align:right"><div class="small">${__("Fee")}</div><div style="font-size:22px;font-weight:800">${money(fee)}</div></div></div>
					<div class="small" style="margin:0 0 10px;padding:8px 12px;border-radius:8px;${frm.doc.previous_batch ? "background:var(--green-50,#ecfdf5);color:var(--green-700,#15803d)" : "background:var(--yellow-50,#fefce8);color:var(--yellow-800,#854d0e)"}">${frm.doc.previous_batch
						? __("Next batch of {0}: its students can be shifted here without a new fee.", [`<b>${esc(frm.doc.previous_batch)}</b>`])
						: __("'Next batch of' is empty: students of an earlier batch cannot be shifted here. Fine for a new kind of batch; if this continues an earlier batch, press No and fill it.")}</div>
					<p class="text-muted">${why} ${__("Every student admitted to this batch is charged this fee, before any discount.")}</p>` }],
				primary_action_label: __("Yes, fee is {0}", [money(fee)]),
				primary_action() { d.hide(); frm.__fee_ok = true; frm.save().finally(() => { frm.__fee_ok = false; }); },
				secondary_action_label: __("No, let me correct it"),
				secondary_action() { d.hide(); frm.scroll_to_field(frm.is_new() && !frm.doc.previous_batch ? "previous_batch" : "standard_fee"); },
			});
			d.show();
		});
	},
	refresh(frm) {
		frm.__saved_fee = frm.doc.standard_fee;
		frm.__saved_status = frm.doc.status;
		// class-day ticks, start/end time and the per-batch late allowance belong to the "Batch class days"
		// attendance mode; TNC marks attendance from teacher timesheets, so hide them unless that mode is on
		const FIELDS = ["day_mon", "day_tue", "day_wed", "day_thu", "day_fri", "day_sat", "day_sun", "start_time", "end_time", "late_after_minutes"];
		const apply = (src) => FIELDS.forEach((f) => frm.toggle_display(f, src === "Batch class days"));
		if (frm._att_source === undefined) {
			apply(null);
			frappe.db.get_single_value("TNC Settings", "attendance_class_source").then((src) => { frm._att_source = src || ""; apply(frm._att_source); });
		} else {
			apply(frm._att_source);
		}
		if (frm.is_new()) return;
		frm.add_custom_button(__("Attendance"), () => { frappe.route_options = { batch: frm.doc.name }; frappe.set_route("attendance-overview"); });
		if (frm.doc.mode !== "Offline") frm.trigger("meet_buttons");
	},
	meet_buttons(frm) {
		const G = __("Google Meet"), M = "tnc_v2_360ithub.meet.";
		const done = (r, planned) => { frm.reload_doc(); frappe.msgprint({ title: G, indicator: "green", message: __("Link {0}<br>{1} guests on the meeting. {2}<br>Paste this link in the batch group.", [`<b>${frappe.utils.escape_html(r.link)}</b>`, r.guests, frappe.utils.escape_html(r.entry || "")]) }); };
		frm.add_custom_button(__("Create Meet link"), () => frappe.confirm(
			__("Create one Google Meet for {0}, from {1} to {2}, with the enrolled students as guests? It becomes the batch's current link.", [frm.doc.name, frappe.datetime.str_to_user(frm.doc.starting_date), frappe.datetime.str_to_user(frm.doc.actual_ending_date)]),
			() => frappe.call({ method: M + "create_batch_link", args: { batch: frm.doc.name }, freeze: true, freeze_message: __("Asking Google…") }).then((r) => done(r.message))), G);
		frappe.call({ method: M + "batch_links", args: { batch: frm.doc.name } }).then((r) => {
			const rows = r.message || [];
			if (!rows.length) return;
			const cur = rows.find((x) => x.current) || rows[0];
			frm.dashboard.set_headline(`<span class="indicator-pill ${cur.error ? "red" : "green"} no-indicator-dot">${G}</span> ${__("Current link")} <a href="${cur.meet_link}" target="_blank">${cur.meet_link}</a> · ${cur.guests} ${__("guests")}${cur.guests_synced_on ? " · " + __("updated") + " " + frappe.datetime.str_to_user(cur.guests_synced_on.split(" ")[0]) : ""}${cur.error ? `<br><span class="text-danger">${frappe.utils.escape_html(cur.error)}</span>` : ""} · <a href="/app/batch-meet-link?batch=${encodeURIComponent(frm.doc.name)}">${__("all links")}</a>`);
		});
	},
});
