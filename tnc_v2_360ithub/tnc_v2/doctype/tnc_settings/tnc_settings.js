// Copyright (c) 2026, 360ITHub and contributors
frappe.ui.form.on("TNC Settings", {
	setup(frm) {
		frm.set_query("penalty_account", () => ({ filters: { is_group: 0, root_type: "Income", company: frappe.defaults.get_user_default("Company") } }));
	},
	refresh(frm) {
		// eSSL: try block / unblock on the real machines for one code (a staff member standing at the machine)
		frm.add_custom_button(__("Test block / unblock"), () => {
			const d = new frappe.ui.Dialog({ title: __("eSSL machines: test one Biometric ID"),
				fields: [
					{ fieldtype: "HTML", options: `<p class="text-muted small">${__("Use a staff member's code while they stand at the machine. The machines apply the command at their next sync (1–2 minutes). The code must be in 'Test: only these Biometric IDs' while that list is filled.")}</p>` },
					{ fieldname: "code", fieldtype: "Data", label: __("Biometric ID"), reqd: 1 },
					{ fieldname: "result", fieldtype: "HTML" },
				],
				primary_action_label: __("Block"),
				primary_action: (v) => go("Block", v),
				secondary_action_label: __("Unblock"),
				secondary_action: () => { const v = d.get_values(); if (v) go("Unblock", v); },
			});
			const go = (action, v) => frappe.call({ method: "tnc_v2_360ithub.essl.test_command", args: { code: v.code, action }, freeze: true, freeze_message: __("Sending to eSSL…") })
				.then((r) => { const l = r.message || {};
					d.fields_dict.result.$wrapper.html(`<div style="margin-top:8px;padding:10px 12px;border-radius:8px;background:${l.status === "Success" ? "var(--green-50,#ecfdf5)" : "var(--red-50,#fef2f2)"}">
						<b>${frappe.utils.escape_html(action)}: ${frappe.utils.escape_html(l.status || "")}</b><br><span class="small">${frappe.utils.escape_html(l.response || "").replace(/\n/g, "<br>")}</span><br>
						<a href="/app/essl-sync-log/${encodeURIComponent(l.name || "")}" target="_blank" class="small">${__("Open the log")}</a></div>`); });
			d.show();
		}, __("eSSL"));
		frm.add_custom_button(__("Block students already on Fee Hold"), () => frappe.confirm(
			__("Send a block to the attendance machine for every offline student who is on Fee Hold right now? Use this once, after Send to eSSL is switched on."),
			() => frappe.call({ method: "tnc_v2_360ithub.essl.block_existing_holds", freeze: true, freeze_message: __("Sending…") }).then((r) => {
				const x = r.message || {};
				frappe.msgprint({ title: __("eSSL"), indicator: "green", message: __("Block sent for {0} student(s). Skipped (not in the test list): {1}. Without a Biometric ID (cannot be blocked): {2}.", [x.queued, x.skipped, (x.no_id || []).length]) + ((x.no_id || []).length ? "<br><small>" + x.no_id.join(", ") + "</small>" : "") });
			})), __("eSSL"));
		// Google Meet: connect once (Allow page for the TNC account), then test / sync by hand
		const connected = !!frm.doc.meet_account;
		frm.add_custom_button(connected ? __("Reconnect Google") : __("Connect Google Meet"), () => {
			if (frm.is_dirty()) { frappe.msgprint(__("Save the settings first.")); return; }
			frappe.call({ method: "tnc_v2_360ithub.meet.connect_url" }).then((r) => { window.open(r.message, "_blank"); });
		}, __("Google Meet"));
		if (connected) {
			frm.add_custom_button(__("Test connection"), () => frappe.call({ method: "tnc_v2_360ithub.meet.test_connection", freeze: true }).then((r) => {
				const m = r.message || {};
				frappe.msgprint({ title: __("Google Meet"), indicator: "green", message: __("Connected as {0}. {1} meeting sessions in the last 7 days across {2} meetings.", [m.account, m.sessions, Object.keys(m.meetings || {}).length]) + (Object.keys(m.meetings || {}).length ? "<br><small>" + Object.entries(m.meetings).map(([c, n]) => `${c}: ${n}`).join(" · ") + "</small>" : "") });
			}), __("Google Meet"));
			frm.add_custom_button(__("Sync now"), () => frappe.call({ method: "tnc_v2_360ithub.meet.sync_now", freeze: true }).then((r) => {
				const m = r.message || {};
				frappe.msgprint({ title: __("Google Meet sync"), indicator: m.errors && m.errors.length ? "orange" : "green", message: m.skipped ? m.skipped : __("{0} class windows pulled.", [(m.synced || []).length]) + (m.errors && m.errors.length ? "<br>" + m.errors.join("<br>") : "") });
				frm.reload_doc();
			}), __("Google Meet"));
		}
		if (frm.doc.meet_last_error) frm.dashboard.set_headline(`<span class="indicator-pill red no-indicator-dot">${__("Google Meet")}</span> ${frappe.utils.escape_html(frm.doc.meet_last_error)}`);
	},
});
