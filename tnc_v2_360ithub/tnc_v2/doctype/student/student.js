frappe.ui.form.on("Student", {
	onload(frm) {
		// only an admin can set or change the counsellor; for everyone else it is whoever created the record
		frappe.xcall("tnc_v2_360ithub.tnc_v2.doctype.student.student.can_change_counsellor").then((ok) => {
			frm.__counsellor_admin = !!ok;
			frm.set_df_property("counsellor", "read_only", ok ? 0 : 1);
		});
	},
	refresh(frm) {
		frm.__bio_html = ""; frm.__fee_html = "";
		frm.__form_html = "";  // the title already says "form not submitted"; Resend admission form is the button above
		if (frm.__form_html) {
			frm.events.paint_headline(frm);
		}
		// the admission form was sent at Admit; while the student has not filled it, the counsellor can send the link again from here
		if (!frm.is_new() && !frm.doc.terms_accepted && frm.doc.status === "Active" && frm.doc.enquiry) {
			const P = "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.";
			tnc_link_button(frm, { label: __("Resend admission form"), enquiry: frm.doc.enquiry, preview: P + "admission_link_preview", send: P + "send_admission_link",
				hint: __("The admission form link is added automatically at the end of the message."), state: "partial", title: __("Student has not filled the admission form. Send the link again on WhatsApp.") });
		}
		frm.events.show_biometric(frm);
		frm.trigger("render_overview");
		frm.trigger("render_payments");
		frm.trigger("render_followups");
		frm.events.render_attendance(frm);
		if (!frm.is_new()) {
			// Fee Hold is its own flag on the enrolment (separate from Attendance Hold): it lifts by itself when the overdue fee is received
			frappe.call({ method: "tnc_v2_360ithub.admissions.fee_overview.fee_holds", args: { student: frm.doc.name } }).then((r) => {
				(r.message || []).forEach((h) => frm.dashboard.add_comment(
					`<b>${__("Fee Hold")}</b> · ${frappe.utils.escape_html(h.batch)} · ${__("since {0}", [frappe.datetime.str_to_user(h.since)])} · ${__("overdue {0}", [format_currency(h.overdue, "INR", 0)])} · ${__("pending {0}", [format_currency(h.pending, "INR", 0)])}. ${__("Punches are not counted. It lifts by itself when the overdue fee is received (Receive Payment below).")} <a href="/app/fee-overview">${__("Fee Overview")}</a>`, "red", true));
			});
		}
		if (!frm.is_new() && frm.doc.status === "Attendance Hold") {
			// the hold sits on the enrolment; release it from here with a reason
			const $b = frm.add_custom_button(__("Release Hold"), () => {
				frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student.student.holds", args: { student: frm.doc.name } }).then((r) => {
					const holds = r.message || [];
					if (!holds.length) { frappe.msgprint(__("No enrolment of this student is on hold.")); return; }
					const d = new frappe.ui.Dialog({
						title: __("Release hold"),
						fields: [
							{ fieldtype: "Select", fieldname: "enrollment", label: __("Enrolment"), reqd: 1, default: holds[0].name,
							  options: holds.map(h => ({ value: h.name, label: `${h.batch} · ${h.hold_type || ""} ${h.hold_on ? __("since {0}", [frappe.datetime.str_to_user(h.hold_on)]) : ""}` })) },
							{ fieldtype: "HTML", fieldname: "why", options: `<div class="text-muted small" style="margin-bottom:8px">${frappe.utils.escape_html(holds[0].hold_reason || "")}</div>` },
							{ fieldtype: "Small Text", fieldname: "remarks", label: __("Why is the hold released?"), reqd: 1 },
						],
						primary_action_label: __("Release"),
						primary_action(v) {
							frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student.student.release_hold", args: { student: frm.doc.name, enrollment: v.enrollment, remarks: v.remarks }, freeze: true })
								.then(() => { d.hide(); frappe.show_alert({ message: __("Hold released"), indicator: "green" }); frm.reload_doc(); });
						},
					});
					d.show();
				});
			});
			$b.removeClass("btn-default").css({ background: "#fee2e2", color: "#991b1b", "border-color": "#fca5a5", "font-weight": "600" });
		}
		if (!frm.is_new()) {
			// a student with no running batch: the admission form. Already running in a batch: one more batch is
			// added from here only, after "Extra fee? Yes / No" and a confirmation (TNC, 9 Dec 2026)
			frappe.call({ method: "tnc_v2_360ithub.admissions.add_batch.options", args: { student: frm.doc.name } }).then((r) => {
				const o = r.message || {};
				const running = o.running || [];
				// the answer comes after the other buttons are drawn: put this one back in its place, before Add Follow-up
				const place = ($b) => { const $f = frm.page.inner_toolbar.find(`button[data-label="${encodeURIComponent(__("Add Follow-up"))}"]`); if ($f.length) $b.insertBefore($f); };
				if (!running.length) {
					place(frm.add_custom_button(__("Enrol in Batch"), () => frappe.new_doc("Student Batch Enrollment", { student: frm.doc.name })).addClass("btn-primary"));
					return;
				}
				// one button: the counsellor first chooses what they mean (an extra batch, or moving on to the
				// next batch), each choice explained, so the two are not mixed up (TNC, 11 Dec 2026)
				place(frm.add_custom_button(__("Change batch"), () => {
					frappe.call({ method: "tnc_v2_360ithub.admissions.shift.options", args: { student: frm.doc.name } }).then((rs) => tnc_batch_choice(frm, o, rs.message || {}));
				}).addClass("btn-primary"));
			});
			// only for a student in a running offline batch: online students never use the attendance machine
			if (frappe.user.has_role(["System Manager", "TNC Super Admin", "TNC Manager"])) frappe.xcall("tnc_v2_360ithub.essl.student_status", { student: frm.doc.name }).then((st) => {
				if (!st || !st.offline) return;
				frm.add_custom_button(__("Add to eSSL machines"), () => frappe.confirm(
					__("Send {0} to the eSSL machines now? If there is no Biometric ID yet, the next number is given.", [frappe.utils.escape_html(frm.doc.student_name)]),
					() => frappe.call({ method: "tnc_v2_360ithub.essl.add_student", args: { student: frm.doc.name }, freeze: true, freeze_message: __("Sending to eSSL…") }).then((r) => {
						const l = r.message || {};
						frappe.msgprint({ title: __("eSSL"), indicator: l.status === "Success" ? "green" : "orange",
							message: `${__("Status")}: <b>${frappe.utils.escape_html(l.status || "")}</b><br>${__("Biometric ID")}: <b>${frappe.utils.escape_html(l.employee_code || "")}</b><br><span class="small">${frappe.utils.escape_html(l.response || "")}</span><br>${l.status === "Success" ? __("Now enrol the fingerprint at the machine under this number.") : ""}` });
						frm.reload_doc();
					})), __("View"));
			});
			
			frm.add_custom_button(__("Add Follow-up"), () => {
				frappe.new_doc("Student Follow-Up", { reference_type: "Student", reference_name: frm.doc.name });
			});
			frm.add_custom_button(__("Follow-ups"), () => { frappe.route_options = { reference_type: "Student", reference_name: frm.doc.name }; frappe.set_route("follow-ups"); }, __("View"));
			if (frm.doc.customer) {
				frm.add_custom_button(__("Customer"), () => frappe.set_route("Form", "Customer", frm.doc.customer), __("View"));
				frm.add_custom_button(__("Sales Orders"), () => frappe.set_route("List", "Sales Order", { student: frm.doc.name }), __("View"));
			}
		}
	},
	show_biometric(frm) {
		// offline student: the Biometric ID (the number the face / finger is enrolled under at the machine), in big
		if (frm.is_new()) return;
		frappe.xcall("tnc_v2_360ithub.essl.student_status", { student: frm.doc.name }).then((b) => {
			if (!b || !b.offline) return;
			const esc = frappe.utils.escape_html;
			// the bar says what the machine itself says: on the machine (and under which name), and whether punches come
			let state, note;
			const mname = b.machine_name ? ` (${esc(b.machine_name.replace(/0/g, " "))})` : "";
			if (!b.biometric_id) { state = "warn"; note = __("an offline student needs one to punch at the machine"); }
			else if (b.last_punch && b.on_machine !== false) { state = "ok"; note = __("on the machine{0} · last punch {1}", [mname, frappe.datetime.str_to_user(b.last_punch)]); }
			else if (b.last_punch) { state = "warn"; note = __("punches came from this number (last {0}), but the machine server does not list it now · check with the machine", [frappe.datetime.str_to_user(b.last_punch)]); }
			else if (b.on_machine === false) { state = "bad"; note = __("NOT on the attendance machine · use View > Add to eSSL machines, or check the number"); }
			else if (b.on_machine) { state = "warn"; note = __("on the machine{0} · no punch yet · enrol the face / finger under this number", [mname]); }
			else { state = "warn"; note = __("no punch yet · enrol the face / finger at the machine under this number"); }
			const html = `<div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap"><span>${b.biometric_id ? __("Biometric ID") : `<b>${__("No Biometric ID yet")}</b>`}</span>
				${b.biometric_id ? `<b style="font-size:22px;letter-spacing:.04em">${esc(b.biometric_id)}</b>` : ""}${frm.doc.old_registration_no ? `<span class="small">(${__("old number {0}", [esc(frm.doc.old_registration_no)])})</span>` : ""}<span class="small">${note}</span></div>`;
			const C = { ok: ["green-50", "#ecfdf5", "green-800", "#166534"], warn: ["yellow-50", "#fefce8", "yellow-800", "#854d0e"], bad: ["red-50", "#fef2f2", "red-700", "#b91c1c"] }[state];
			frm.__bio_html = `<div style="padding:10px 14px;margin:-4px 0 8px;border-radius:8px;background:var(--${C[0]},${C[1]});color:var(--${C[2]},${C[3]})">${html}</div>`;
			frm.events.paint_headline(frm);
		});
	},
	paint_headline(frm) {
		// one headline holds both: the Biometric ID (offline students) and the pending fee / missing documents
		const parts = [frm.__bio_html || "", frm.__form_html || "", frm.__fee_html || ""].filter(Boolean);
		frm.dashboard.clear_headline();
		if (parts.length) frm.dashboard.set_headline(parts.join(""));
	},
	render_attendance(frm, period) {
		const $w = frm.get_field("attendance_html").$wrapper;
		if (frm.is_new()) { $w.empty(); return; }
		period = period || frm.__att_period || "month"; frm.__att_period = period;
		frappe.call({ method: "tnc_v2_360ithub.attendance.overview.student_tab", args: { student: frm.doc.name, period } }).then((r) => {
			const d = r.message || {}, esc = frappe.utils.escape_html, dt = (v) => frappe.datetime.str_to_user(v);
			const COL = { Present: "green", Late: "orange", Partial: "yellow", Absent: "red", Leave: "blue" };
			const btn = (k, l) => `<button class="btn btn-xs ${k === period ? "btn-primary" : "btn-default"}" data-period="${k}">${l}</button>`;
			const sum = (d.summary || []).map((b) => `<div style="padding:6px 0;border-bottom:1px solid var(--border-color)">
				<b>${esc(b.batch)}</b>${b.fee_hold ? ` <span class="indicator-pill red">${__("Fee Hold")}</span>` : ""} :
				${b.days ? `${b.days} ${__("class days")} · <span style="color:var(--green-600)">${b.present} ${__("present")}</span> · <span style="color:var(--red-600)">${b.absent} ${__("absent")}</span> · <b>${b.pct}%</b>${b.classes ? ` · ${__("classes attended")} <b>${b.classes_present}/${b.classes}</b>` : ""}` : `<span class="text-muted">${__("no classes in this period")}</span>`}
				<a class="small" style="float:right" data-open="${esc(b.batch)}">${__("Open in Attendance Overview")} →</a></div>`).join("");
			const CCOL = { Present: "var(--green-600)", Late: "var(--orange-600)", Partial: "var(--yellow-700,#a16207)", Absent: "var(--red-600)", Leave: "var(--blue-600)" };
			// one line per class of the day: subject, time, and whether the student was in for it
			const cls = (x) => (x.classes || []).length
				? `<b>${x.classes.filter((c) => ["Present", "Late"].includes(c.status)).length}/${x.classes.length}</b>` + x.classes.map((c) =>
					`<div class="small" style="white-space:nowrap"><span style="color:${CCOL[c.status] || "inherit"}">●</span> ${esc(c.subject || __("Class"))} <span class="text-muted">${esc(c.from || "")}–${esc(c.to || "")}</span></div>`).join("")
				: `<span class="text-muted">–</span>`;
			const rows = (d.rows || []).map((x) => `<tr><td style="white-space:nowrap">${dt(x.date)}</td><td>${esc(x.batch)}</td><td><span class="indicator-pill ${COL[x.status] || "gray"}">${esc(x.status)}</span></td><td>${esc(x.in || "–")}</td><td>${esc(x.out || "–")}</td><td>${cls(x)}</td></tr>`).join("");
			$w.html(`<div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:10px">
				<div class="text-muted small">${dt(d.from_date)} → ${dt(d.to_date)}</div>
				<div style="display:flex;gap:6px">${btn("month", __("This month"))}${btn("last", __("Last month"))}${btn("all", __("All time"))}</div></div>
				${sum || `<div class="text-muted">${__("The student is not enrolled in any batch yet.")}</div>`}
				${rows ? `<div style="max-height:420px;overflow:auto;margin-top:12px;border:1px solid var(--border-color);border-radius:8px">
					<table class="table table-sm" style="margin:0"><thead style="position:sticky;top:0;background:var(--card-bg)"><tr><th>${__("Date")}</th><th>${__("Batch")}</th><th>${__("Status")}</th><th>${__("In")}</th><th>${__("Out")}</th><th>${__("Classes attended")}</th></tr></thead>
					<tbody>${rows}</tbody></table></div>`
				: (sum ? `<div class="text-muted" style="margin-top:12px">${__("No attendance in this period.")}</div>` : "")}`);
			$w.find("[data-period]").on("click", (e) => frm.events.render_attendance(frm, $(e.currentTarget).attr("data-period")));
			$w.find("[data-open]").on("click", (e) => { frappe.route_options = { student: frm.doc.name, batch: $(e.currentTarget).attr("data-open"), period: "All Time" }; frappe.set_route("attendance-overview"); });
		});
	},
	render_followups(frm) {
		const $w = frm.get_field("followups_html").$wrapper;
		if (frm.is_new()) { $w.empty(); return; }
		frappe.call({ method: "tnc_v2_360ithub.admissions.followups.get_reference_followups", args: { reference_type: "Student", reference_name: frm.doc.name },
			callback: (r) => {
				if (!r.message) return;
				$w.html(r.message.html);
				$w.find("[data-action=followups-page]").on("click", () => { frappe.route_options = { reference_type: "Student", reference_name: frm.doc.name }; frappe.set_route("follow-ups"); });
			} });
	},
	render_payments(frm) {
		const $w = frm.get_field("payments_html").$wrapper;
		if (frm.is_new()) { $w.empty(); return; }
		frappe.call({ method: "tnc_v2_360ithub.admissions.fees.get_student_payments", args: { student: frm.doc.name },
			callback: (r) => r.message && $w.html(r.message.html) });
	},
	render_overview(frm) {
		const $w = frm.get_field("overview").$wrapper;
		if (frm.is_new()) {
			$w.html(`<div class="text-muted">${__("Save the student to see the overview.")}</div>`);
			return;
		}
		frappe.call({
			method: "tnc_v2_360ithub.admissions.api.get_student_overview",
			args: { student: frm.doc.name },
			callback: (r) => {
				if (!r.message) return;
				$w.html(r.message.html);
				$w.find("[data-action=receive]").on("click", (ev) => {
					const $b = $(ev.currentTarget);
					tnc.admissions.receive_payment({
						sales_order: $b.data("so"), amount: $b.data("amount") || null, label: $b.data("label") || "",
						on_done: (m) => {
							frm.trigger("render_overview"); frm.trigger("render_payments");
						},
					});
				});
				frm.__fee_html = r.message.pending > 0
					? `<div style="padding:10px 14px;border-radius:8px;background:${r.message.missing_docs ? "var(--orange-50,#fff7ed)" : "var(--blue-50,#eff6ff)"};color:${r.message.missing_docs ? "var(--orange-800,#9a3412)" : "var(--blue-800,#1e40af)"}">` +
						`${__("Pending fee")}: <b>${format_currency(r.message.pending, "INR")}</b>` +
						(r.message.missing_docs ? ` · ${r.message.missing_docs} ${__("document(s) missing")}` : "") + `</div>`
					: "";
				frm.events.paint_headline(frm);
			},
		});
	},
});

// Student > Add to another batch: batch, "Extra fee? Yes / No", then a confirmation with the exact result
function tnc_add_to_batch(frm, o, rejoin) {
	if (!o.can_admit) {
		frappe.msgprint({ title: __("Not allowed"), indicator: "red", message: __("You are not allowed to admit students. Ask a manager to add you under TNC Settings > Admissions > Counsellors who can admit.") });
		return;
	}
	// rejoin: validity over, the student leaves the old batch and joins its next batch as a new admission
	if (rejoin) o = Object.assign({}, o, { batches: (o.batches || []).filter((b) => rejoin.batches.includes(b.name)) });
	if (!(o.batches || []).length) { frappe.msgprint(__("There is no other open batch to add this student to.")); return; }
	const esc = frappe.utils.escape_html, money = (v) => format_currency(v, "INR", 0);
	const by_name = {}; o.batches.forEach((b) => { by_name[b.name] = b; });
	const now = o.running.map((x) => `<li><b>${esc(x.batch)}</b> · ${esc(x.status)} · ${x.net_payable ? __("fee {0}", [money(x.net_payable)]) : __("no fee")}</li>`).join("");
	// the amount the student will pay, in big, kept up to date while the counsellor fills the dialog
	const show_fee = () => {
		if (!d || !d.fields_dict.fee_box) return;
		const v = d.get_values(true) || {}, b = by_name[v.batch], $w = d.fields_dict.fee_box.$wrapper;
		if (!b || !v.extra_fee) { $w.empty(); return; }
		const box = (bg, fg, inner) => `<div style="margin:4px 0 12px;padding:14px 18px;border-radius:10px;background:${bg};color:${fg};border:2px solid ${fg}">${inner}</div>`;
		if (v.extra_fee === "No") {
			$w.html(box("var(--green-50, #ecfdf5)", "var(--green-700, #15803d)", `<div style="font-size:13px;font-weight:600">${__("Student pays for {0}", [esc(b.name)])}</div>
				<div style="font-size:30px;font-weight:800;line-height:1.2">${money(0)} · ${__("FREE")}</div>
				<div class="small">${__("Batch fee {0} is fully waived. No fee order, no reminders.", [money(b.standard_fee)])}</div>`));
			return;
		}
		const fee = flt(b.standard_fee);
		let disc = v.discount_type === "Percentage" ? fee * flt(v.discount_value) / 100 : v.discount_type ? flt(v.discount_value) : 0;
		const bad = disc > fee; disc = Math.min(disc, fee);
		const net = Math.round(fee - disc), n = Math.max(cint(v.number_of_installments) || 1, 1), each = Math.floor(net / n);
		const plan = n > 1 ? __("{0} instalments: {1} each, last {2}, every {3} days from {4}", [n, money(each), money(net - each * (n - 1)), cint(v.installment_gap_days) || 30, frappe.datetime.str_to_user(v.first_due_date || frappe.datetime.get_today())])
			: __("One payment, due {0}", [frappe.datetime.str_to_user(v.first_due_date || frappe.datetime.get_today())]);
		$w.html(box("var(--blue-50, #eff6ff)", "var(--blue-700, #1d4ed8)", `<div style="font-size:13px;font-weight:600">${__("Student pays for {0}", [esc(b.name)])}</div>
			<div style="font-size:30px;font-weight:800;line-height:1.2">${money(net)}</div>
			<div class="small">${__("Batch fee {0}", [money(fee)])}${disc ? ` − ${__("discount")} ${money(disc)}` : ""} · ${plan}</div>
			${bad ? `<div class="small" style="color:var(--red-600,#dc2626);font-weight:600;margin-top:4px">${__("Discount is more than the fee.")}</div>` : ""}`));
	};
	let d;
	d = new frappe.ui.Dialog({
		title: rejoin ? __("Rejoin {0} in the next batch, new admission", [frm.doc.student_name]) : __("Add {0} to another batch", [frm.doc.student_name]),
		fields: [
			{ fieldtype: "HTML", options: `<div style="padding:8px 12px;border-radius:6px;background:#dbeafe;color:#1e3a8a;margin-bottom:10px">
				<b>${esc(frm.doc.student_name)}</b> · ${esc(frm.doc.mobile || "")}<div class="small" style="margin-top:4px">${__("Already in:")}<ul style="margin:2px 0 0 18px;padding:0">${now}</ul></div></div>` },
			{ fieldname: "batch", fieldtype: "Select", label: rejoin ? __("New batch") : __("Batch to add"), reqd: 1, options: [""].concat(o.batches.map((b) => b.name)), default: rejoin && o.batches.length === 1 ? o.batches[0].name : undefined,
			  onchange() {
				const b = by_name[d.get_value("batch")];
				d.fields_dict.batch_info.$wrapper.html(b ? `<div class="small text-muted" style="margin:-6px 0 8px">${esc(b.course_name || "")} · ${esc(b.mode || "")} · ${__("batch fee {0}", [`<b>${money(b.standard_fee)}</b>`])}</div>` : "");
				d.set_df_property("email", "hidden", b && b.email_required && !o.email ? 0 : 1);
				d.set_df_property("email", "reqd", b && b.email_required && !o.email ? 1 : 0);
				show_fee();
			  } },
			{ fieldname: "batch_info", fieldtype: "HTML" },
			{ fieldname: "email", fieldtype: "Data", options: "Email", label: __("Email"), hidden: 1, description: __("This is an online batch: the Google account the student joins the class with.") },
			{ fieldname: "extra_fee", fieldtype: "Select", label: __("Extra fee for this batch?"), reqd: 1, options: ["", "Yes", "No"], onchange: () => show_fee(),
			  description: __("Yes: the student pays the batch fee. No: this batch is free for the student.") },
			{ fieldname: "fee_box", fieldtype: "HTML" },
			{ fieldname: "free_reason", fieldtype: "Small Text", label: __("Why is it free?"), depends_on: "eval:doc.extra_fee=='No'", mandatory_depends_on: "eval:doc.extra_fee=='No'" },
			{ fieldtype: "Section Break", label: __("Fee"), depends_on: "eval:doc.extra_fee=='Yes'" },
			{ fieldname: "discount_type", fieldtype: "Select", label: __("Discount"), options: "\nAmount\nPercentage", onchange: () => show_fee() },
			{ fieldname: "discount_value", fieldtype: "Float", label: __("Discount value"), depends_on: "discount_type", onchange: () => show_fee() },
			{ fieldname: "discount_reason", fieldtype: "Data", label: __("Discount reason"), depends_on: "discount_type", mandatory_depends_on: "discount_type" },
			{ fieldtype: "Column Break" },
			{ fieldname: "number_of_installments", fieldtype: "Int", label: __("Number of instalments"), default: 1, onchange: () => show_fee() },
			{ fieldname: "installment_gap_days", fieldtype: "Int", label: __("Days between instalments"), default: 30, onchange: () => show_fee() },
			{ fieldname: "first_due_date", fieldtype: "Date", label: __("First due date"), default: frappe.datetime.get_today(), onchange: () => show_fee() },
		],
		primary_action_label: __("Continue"),
		primary_action(v) {
			const b = by_name[v.batch];
			if (!b) return;
			const free = v.extra_fee === "No";
			let disc = 0;
			if (!free && v.discount_type) disc = v.discount_type === "Percentage" ? flt(b.standard_fee) * flt(v.discount_value) / 100 : flt(v.discount_value);
			if (!free && disc > flt(b.standard_fee)) { frappe.msgprint(__("Discount cannot exceed the fee.")); return; }
			const fee_line = free
				? `<b style="color:#15803d">${__("FREE (no fee)")}</b> · ${esc(v.free_reason || "")}`
				: `<b>${money(flt(b.standard_fee) - disc)}</b>${disc ? " (" + __("fee {0} less discount {1}", [money(b.standard_fee), money(disc)]) + ")" : ""} · ${__("{0} instalment(s)", [cint(v.number_of_installments) || 1])}`;
			frappe.confirm(
				`<p>${__("Please confirm:")}</p>
				<table style="margin:6px 0 10px"><tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Student")}</td><td><b>${esc(frm.doc.student_name)}</b> · ${esc(frm.doc.mobile || "")}</td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Add to batch")}</td><td><b>${esc(b.name)}</b></td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Fee")}</td><td>${fee_line}</td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0;vertical-align:middle">${__("Student pays")}</td><td><span style="font-size:26px;font-weight:800;color:${free ? "var(--green-700,#15803d)" : "var(--blue-700,#1d4ed8)"}">${money(free ? 0 : flt(b.standard_fee) - disc)}</span></td></tr>
				${rejoin
					? `<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Leaves")}</td><td><b>${esc(rejoin.from_batch)}</b> ${__("(closed as Completed; any fee pending there stays to collect)")}</td></tr>
					   <tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("New validity")}</td><td>${__("a fresh period from today (TNC Settings)")}</td></tr></table>
					   <p class="text-muted small">${__("Same student and enquiry; this is a new admission (Rejoining) with its own fee.")}</p>`
					: `<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Stays in")}</td><td>${o.running.map((x) => esc(x.batch)).join(", ")}</td></tr></table>
					   <p class="text-muted small">${__("The student stays one record; this adds one more batch to it.")}</p>`}`,
				() => {
					frappe.call({ method: "tnc_v2_360ithub.admissions.add_batch.add", freeze: true, freeze_message: __("Adding to batch..."),
						args: { student: frm.doc.name, batch: v.batch, extra_fee: v.extra_fee, free_reason: v.free_reason, discount_type: v.discount_type, discount_value: v.discount_value,
							discount_reason: v.discount_reason, number_of_installments: v.number_of_installments, installment_gap_days: v.installment_gap_days, first_due_date: v.first_due_date, email: v.email, rejoin_from: rejoin ? rejoin.enrollment : null } })
						.then((res) => {
							const x = res.message; d.hide();
							frappe.show_alert({ message: x.free ? __("Added to {0}, free", [x.batch]) : __("Added to {0}, fee {1}. Receive the payment below.", [x.batch, money(x.net_payable)]), indicator: "green" }, 7);
							frm.reload_doc();
						});
				});
		},
	});
	d.show();
}

// Student > Shift to next batch: same course, no new fee, within Valid Till; a free batch can move with it
function tnc_shift_batch(frm, so) {
	if (!so.can_admit) {
		frappe.msgprint({ title: __("Not allowed"), indicator: "red", message: __("You are not allowed to admit students. Ask a manager to add you under TNC Settings > Admissions > Counsellors who can admit.") });
		return;
	}
	const esc = frappe.utils.escape_html, dt = (v) => frappe.datetime.str_to_user(v);
	const main = so.admissions.filter((a) => !a.free && a.next_batches.length);
	const free = so.admissions.filter((a) => a.free);
	if (!main.length) { frappe.msgprint(__("No next batch is set up for this student's batches yet. On the new batch, set 'Next batch of' to the current batch.")); return; }
	const by = {}; main.forEach((a) => { by[a.name] = a; });
	const label = (a) => `${a.batch} (${a.name})`;
	const fields = [
		{ fieldname: "enrollment", fieldtype: "Select", label: __("Shift this admission"), reqd: 1, options: main.map((a) => ({ value: a.name, label: label(a) })), default: main[0].name, onchange: () => refresh() },
		{ fieldname: "info", fieldtype: "HTML" },
		{ fieldname: "batch", fieldtype: "Select", label: __("To batch"), reqd: 1, onchange: () => refresh() },
	];
	free.forEach((f, i) => {
		fields.push({ fieldtype: "Section Break", label: __("Free batch: {0}", [f.batch]) });
		if (f.next_batches.length) {
			fields.push({ fieldname: `also_${i}`, fieldtype: "Check", label: __("Also shift the free {0} to a new batch (stays free)", [f.batch]), default: 1, onchange: () => refresh() });
			fields.push({ fieldname: `also_batch_${i}`, fieldtype: "Select", label: __("New batch for {0}", [f.batch]), options: f.next_batches.map((b) => b.name), default: f.next_batches[0].name, depends_on: `eval:doc.also_${i}` });
		} else {
			fields.push({ fieldtype: "HTML", options: `<div class="small" style="padding:8px 12px;border-radius:6px;background:var(--yellow-50,#fefce8);color:var(--yellow-800,#854d0e)">${__("No next batch of {0} is created yet, so it stays as it is and the student keeps attending it. When the new batch is created (with 'Next batch of' = {0}), use Shift to next batch again for it.", [`<b>${esc(f.batch)}</b>`])}</div>` });
		}
	});
	const d = new frappe.ui.Dialog({ title: __("Shift {0} to the next batch", [frm.doc.student_name]), fields,
		primary_action_label: __("Continue"),
		primary_action(v) {
			const a = by[v.enrollment];
			if (!a || a.expired) return;
			const nb = a.next_batches.find((x) => x.name === v.batch);
			const also = [];
			free.forEach((f, i) => { if (f.next_batches.length && v[`also_${i}`] && v[`also_batch_${i}`]) also.push({ enrollment: f.name, batch: v[`also_batch_${i}`], from: f.batch }); });
			frappe.confirm(`<p>${__("Shift {0} to {1}?", [`<b>${esc(frm.doc.student_name)}</b>`, `<b>${esc(v.batch)}</b>`])}</p>
				<table style="margin:6px 0 10px">
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Student")}</td><td><b>${esc(frm.doc.student_name)}</b> · ${esc(frm.doc.mobile || "")}</td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Shift")}</td><td><b>${esc(a.batch)}</b> → <b>${esc(v.batch)}</b></td></tr>
				${also.map((x) => `<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Also (free)")}</td><td><b>${esc(x.from)}</b> → <b>${esc(x.batch)}</b></td></tr>`).join("")}
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("New batch runs")}</td><td>${nb ? `${dt(nb.starting_date)} → ${dt(nb.actual_ending_date)}` : ""}</td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("New fee")}</td><td><b style="color:var(--green-700,#15803d)">${__("None")}</b></td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Pending fee")}</td><td>${a.fees_outside_system ? __("fees outside system") : a.pending > 0.5 ? `<b style="color:var(--red-600,#dc2626)">${format_currency(a.pending, "INR", 0)}</b> ${__("moves to {0}, still to collect", [esc(v.batch)])}` : __("nothing pending")}</td></tr>
				<tr><td class="text-muted" style="padding:3px 14px 3px 0">${__("Valid till")}</td><td>${a.valid_till ? dt(a.valid_till) : ""} ${__("(not extended)")}</td></tr></table>
				<p class="text-muted small">${__("{0} closes as Shifted; attendance up to today stays there. From now on attendance and the Meet guest list are for {1}.", [esc(a.batch), esc(v.batch)])}</p>`,
				() => frappe.call({ method: "tnc_v2_360ithub.admissions.shift.shift", freeze: true, freeze_message: __("Shifting..."),
					args: { enrollment: a.name, batch: v.batch, also: JSON.stringify(also) } }).then((r) => {
						d.hide();
						frappe.show_alert({ message: (r.message || []).map((x) => __("{0} → {1}", [x.from_batch, x.batch])).join(", "), indicator: "green" }, 7);
						frm.reload_doc();
					}));
		} });
	const refresh = () => {
		const a = by[d.get_value("enrollment")];
		if (!a) return;
		const opts = a.next_batches.map((b) => b.name);
		if (JSON.stringify(d.fields_dict.batch.df.options) !== JSON.stringify(opts)) { d.set_df_property("batch", "options", opts); d.set_value("batch", opts[0]); }
		const nb = a.next_batches.find((b) => b.name === d.get_value("batch"));
		const valid = a.valid_till ? dt(a.valid_till) : __("not set");
		d.fields_dict.info.$wrapper.html(a.expired
			? `<div style="padding:10px 14px;border-radius:8px;background:var(--red-50,#fef2f2);color:var(--red-700,#b91c1c);font-weight:600">${__("Validity ended on {0}. The student can finish {1}. To join the next batch, press Rejoin with a new fee: same student and enquiry, a new admission with its own fee.", [valid, esc(a.batch)])}</div>`
			: `<div class="small" style="padding:8px 12px;border-radius:8px;background:var(--blue-50,#eff6ff);color:var(--blue-700,#1d4ed8)">${__("Now in {0} · valid till {1} · no new fee", [`<b>${esc(a.batch)}</b>`, `<b>${valid}</b>`])}${nb ? `<br>${__("{0} runs {1} to {2}", [esc(nb.name), dt(nb.starting_date), dt(nb.actual_ending_date)])}` : ""}</div>`);
		d.get_primary_btn().prop("disabled", !!a.expired);
		// validity over: the way on is a new admission in the next batch, with a fee (same student and enquiry)
		const $rj = d.$wrapper.find(".tnc-rejoin");
		if (a.expired) {
			if (!$rj.length) $(`<button class="btn btn-default btn-sm tnc-rejoin" style="margin-right:8px">${__("Rejoin with a new fee")}</button>`).insertBefore(d.get_primary_btn())
				.on("click", () => {
					const cur = by[d.get_value("enrollment")];
					d.hide();
					frappe.call({ method: "tnc_v2_360ithub.admissions.add_batch.options", args: { student: frm.doc.name, include_next: 1 } }).then((r) =>
						tnc_add_to_batch(frm, r.message || {}, { enrollment: cur.name, from_batch: cur.batch, batches: cur.next_batches.map((b) => b.name) }));
				});
		} else $rj.remove();
	};
	d.show();
	refresh();
}

// Student > Change batch: two clearly different actions, explained before either dialog opens
function tnc_batch_choice(frm, o, so) {
	const esc = frappe.utils.escape_html;
	const now = (o.running || []).map((x) => `<b>${esc(x.batch)}</b>`).join(", ");
	const shift_ok = !!so.any_next;
	const next = shift_ok ? so.admissions.filter((a) => !a.free && a.next_batches.length).map((a) => `${esc(a.batch)} → ${a.next_batches.map((b) => esc(b.name)).join(" / ")}`).join("; ") : "";
	const card = (key, title, lines, ok, why) => `
		<div data-choice="${key}" style="border:2px solid ${ok ? "var(--gray-300,#d1d5db)" : "var(--gray-200,#e5e7eb)"};border-radius:10px;padding:14px 16px;margin-bottom:12px;${ok ? "cursor:pointer" : "cursor:not-allowed"}">
			<div style="${ok ? "" : "opacity:.5"}"><div style="font-size:16px;font-weight:700;margin-bottom:6px">${title}</div>
			<ul style="margin:0 0 0 18px;padding:0;line-height:1.7">${lines.map((l) => `<li>${l}</li>`).join("")}</ul></div>
			${ok ? "" : `<div style="margin-top:10px;padding:8px 12px;border-radius:8px;background:var(--yellow-50,#fefce8);color:var(--yellow-800,#854d0e)">ⓘ ${why}</div>`}
		</div>`;
	const d = new frappe.ui.Dialog({ title: __("Change batch for {0}", [frm.doc.student_name]), fields: [{ fieldtype: "HTML", fieldname: "cards" }] });
	d.fields_dict.cards.$wrapper.html(`
		<p>${__("Now in")}: ${now}. ${__("What do you want to do?")}</p>
		${card("add", __("Add one more batch"), [
			__("The student <b>stays</b> in the current batch and <b>also</b> joins another one (e.g. Advance Live student also gets High Yield)."),
			__("You choose: extra fee Yes, or free with a reason."),
			__("Both batches run together; attendance in each."),
		], true)}
		${card("shift", __("Move to the next batch"), [
			__("The student <b>leaves</b> the current batch and <b>continues</b> in its next batch{0}.", [next ? ` (${next})` : ""]),
			__("<b>No new fee.</b> Any pending fee moves along. Only within the admission's validity."),
			__("The old batch closes as Shifted for this student; attendance only in the new one."),
		], shift_ok, (o.running || []).map((x) => __("The next batch of {0} is not created yet. When TNC creates it, with \"Next batch of\" = {0}, this option opens here.", [`<b>${esc(x.batch)}</b>`])).join("<br>"))}`);
	d.fields_dict.cards.$wrapper.on("click", "[data-choice]", (e) => {
		const k = $(e.currentTarget).attr("data-choice");
		if (k === "shift" && !shift_ok) return;
		d.hide();
		if (k === "add") tnc_add_to_batch(frm, o); else tnc_shift_batch(frm, so);
	});
	d.show();
}
