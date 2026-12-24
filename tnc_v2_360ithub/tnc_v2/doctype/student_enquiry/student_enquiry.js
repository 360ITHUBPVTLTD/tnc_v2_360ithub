// Copyright (c) 2026, 360ITHub and contributors
const P = "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.";

// "10:00 AM" from a date and a time, or "" when no time
function tnc_hhmm(date, time) {
	if (!time) return "";
	const dt = frappe.datetime.str_to_obj(date + " " + time);
	return " " + dt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}
// tnc_style and tnc_link_button live in public/js/tnc_admissions.js (shared with the Student form)

// the name on the enquiry, unless it is just the mobile number standing in for it (then empty, so the dialog asks)
function real_name(frm) {
	const n = (frm.doc.student_name || "").trim();
	return /[A-Za-z\u0900-\u097F]/.test(n) && n.replace(/\D/g, "") !== (frm.doc.mobile || "").replace(/\D/g, "") ? n : "";
}

frappe.ui.form.on("Student Enquiry", {
	onload(frm) {
		// only an admin can set or change the counsellor; for everyone else it is whoever created the record
		frappe.xcall("tnc_v2_360ithub.tnc_v2.doctype.student.student.can_change_counsellor").then((ok) => {
			frm.__counsellor_admin = !!ok;
			frm.set_df_property("counsellor", "read_only", ok ? 0 : 1);
		});
	},
	setup(frm) {
		// only batches a student can still join; completed batches are never offered
		frm.set_query("batch_interested", () => ({ filters: Object.assign({ status: ["in", ["Upcoming", "Ongoing"]] }, frm.doc.course_interested ? { course: frm.doc.course_interested } : {}) }));
	},
	refresh(frm) {
		if (frm.__demo_fee_amount === undefined) frappe.db.get_single_value("TNC Settings", "demo_fee_amount").then((v) => { frm.__demo_fee_amount = flt(v) || 500; });
		frm.trigger("render_overview");
		if (frm.is_new()) return;
		// converted into an offline batch: the student's Biometric ID (the number the face / finger is enrolled under), in big
		if (frm.doc.student) frappe.xcall("tnc_v2_360ithub.essl.student_status", { student: frm.doc.student }).then((b) => {
			if (!b || !b.offline) return;
			const esc = frappe.utils.escape_html;
			frm.dashboard.set_headline_alert(b.biometric_id
				? `<div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap"><span>${__("Student")} <a href="/app/student/${encodeURIComponent(frm.doc.student)}">${esc(frm.doc.student)}</a> · ${__("Biometric ID")}</span>
					<b style="font-size:22px;letter-spacing:.04em">${esc(b.biometric_id)}</b><span class="small">${__("enrol the face / finger at the machine under this number")}</span></div>`
				: `<b>${__("No Biometric ID yet")}</b> · <span class="small">${__("open the student and use View > Add to eSSL machines")}</span>`, b.biometric_id ? "green" : "orange");
		});
		// toolbar: Schedule Demo (green when attended, amber when scheduled) and Admit (blue). Everything else under More.
		const more = __("More");
		if (frm.doc.status === "Lost") {
			frm.add_custom_button(__("Reopen"), () => {
				frappe.confirm(
					`<p>${__("This enquiry was marked Lost on {0} ({1}).", [`<b>${frappe.datetime.str_to_user(frm.doc.lost_on)}</b>`, frm.doc.lost_reason || ""])}</p><p><b>${__("Are you sure you want to reopen it?")}</b></p>`,
					() => frappe.call({ method: P + "reopen", args: { enquiry: frm.doc.name },
						callback: () => { frm.reload_doc(); frappe.show_alert({ message: __("Enquiry reopened"), indicator: "green" }); } })
				);
			});
		} else if (frm.doc.status === "Converted") {
			if (frm.doc.student) frm.add_custom_button(__("Open Student"), () => frappe.set_route("Form", "Student", frm.doc.student)).addClass("btn-primary");
		} else {
			frappe.call({ method: P + "admission_form_status", args: { enquiry: frm.doc.name } }).then((r) => {
				const m = r.message || {};
				// next free day for "Schedule another day": the day after the last scheduled one
				frm.__demo_fee_paid = m.demo_fee_paid || null;
				const last = (m.scheduled_demos || []).map((d) => d.demo_date).sort().pop();
				frm.__next_demo_date = last ? frappe.datetime.add_days(last, 1) : null;
				// headline: where the two personal forms stand. Links are sent automatically (enquiry form on
				// save, admission form from Admit); the buttons under More only resend them.
				const pill = (c, t) => `<span class="indicator-pill ${c} no-indicator-dot">${t}</span>`;
				const when = (d) => d ? " " + frappe.datetime.str_to_user(d) : "";
				const parts = [];
				if (frm.doc.enquiry_form_filled_on) parts.push(pill("green", "✓ " + __("Enquiry form filled")) + when(frm.doc.enquiry_form_filled_on));
				else if (frm.doc.enquiry_link_status === "Sent") parts.push(pill("orange", __("Enquiry form link sent, waiting")) + when(frm.doc.enquiry_link_sent_on));
				else if (frm.doc.enquiry_link_status) parts.push(pill("red", __("Enquiry form link not sent")) + " " + frappe.utils.escape_html(frm.doc.enquiry_link_status) + " · " + __("More › Resend enquiry form"));
				if (m.pending) parts.push(pill("green", "✓ " + __("Admission form received")) + ` <a href="/app/admission-form/${m.pending.name}"><b>${m.pending.name}</b></a> · ${__("Admit will use it.")}`);
				else if (m.applied) parts.push(pill("green", "✓ " + __("Admission form applied")));
				else if (m.admission_sent_on) parts.push(pill("orange", __("Admission form link sent, waiting")) + when(m.admission_sent_on));
				frm.dashboard.clear_headline();
				if (parts.length) frm.dashboard.set_headline(parts.join(" &nbsp; "));
				// toolbar: the two actions a counsellor takes. While a demo is scheduled the button is that demo
				// (opens it to mark Attended / Not Attended); afterwards Schedule Demo comes back for another one.
				if (m.scheduled_demo) {
					// one button per scheduled day (an offline demo runs over two days), nearest first, then Schedule Demo for the next day
					(m.scheduled_demos || [m.scheduled_demo]).forEach((d) => {
						tnc_style(frm.add_custom_button(__("Demo {0}{1} · mark result", [frappe.datetime.str_to_user(d.demo_date), tnc_hhmm(d.demo_date, d.from_time)]), () => frappe.set_route("Form", "Demo Class", d.name)), "partial",
							__("Demo is scheduled. Open it to mark Attended or Not Attended."));
					});
					frm.add_custom_button(__("Schedule another day"), () => frm.trigger("schedule_demo")).attr("title", __("A two-day demo: add the next day. The student gets a message for each day and a reminder on each morning."));
				} else if (m.attended_demo) {
					const d = m.attended_demo, when = frappe.datetime.str_to_user(d.demo_date) + tnc_hhmm(d.demo_date, d.from_time);
					tnc_style(frm.add_custom_button(__("✓ Demo attended {0}", [frappe.datetime.str_to_user(d.demo_date)]), () => {
						frappe.confirm(
							`<p>${__("Demo attended on {0}{1}.", [`<b>${when}</b>`, d.batch ? ` · ${frappe.utils.escape_html(d.batch)}` : ""])} ${d.rated_on ? __("Rated by the student.") : __("Not rated yet.")}
							 <a href="/app/demo-class/${d.name}" style="color:#2563eb;text-decoration:underline">${__("Open the demo")}</a></p><p><b>${__("Schedule another demo?")}</b></p>`,
							() => frm.trigger("schedule_demo"));
					}), "done", __("Demo attended on {0}. Click to see it or schedule another.", [when]));
				} else {
					tnc_style(frm.add_custom_button(__("Schedule Demo"), () => frm.trigger("schedule_demo")), "todo", __("Schedule a demo class"));
				}
				frm.add_custom_button(__("Add Follow-up"), () => frappe.new_doc("Student Follow-Up", { reference_type: "Student Enquiry", reference_name: frm.doc.name })).attr("title", __("Record or schedule a follow-up with this enquiry"));
				// Admit only for the counsellors listed in TNC Settings > Admissions (managers always); others keep every other action
				if (m.can_admit) frm.add_custom_button(__("Admit"), () => frm.trigger("admit")).attr("title", __("Batch, fee, instalments, payment: makes the student. Sends the admission form link."));
				if (!frm.doc.enquiry_form_filled_on) tnc_link_button(frm, { label: __("Resend enquiry form"), group: more, preview: P + "enquiry_link_preview", send: P + "send_enquiry_link", hint: __("The enquiry form link is added automatically at the end of the message.") });
				if (!(m.pending || m.applied)) tnc_link_button(frm, { label: __("Resend admission form"), group: more, preview: P + "admission_link_preview", send: P + "send_admission_link", hint: __("The admission form link is added automatically at the end of the message.") });
				frm.add_custom_button(__("Mark Lost"), () => frm.trigger("mark_lost"), more);
				frm.add_custom_button(__("Follow-ups page"), () => { frappe.route_options = { reference_type: "Student Enquiry", reference_name: frm.doc.name }; frappe.set_route("follow-ups"); }, more);
			});
			return;
		}
		frm.add_custom_button(__("Add Follow-up"), () => frappe.new_doc("Student Follow-Up", { reference_type: "Student Enquiry", reference_name: frm.doc.name }), more);
		frm.add_custom_button(__("Follow-ups page"), () => { frappe.route_options = { reference_type: "Student Enquiry", reference_name: frm.doc.name }; frappe.set_route("follow-ups"); }, more);
	},
	mark_lost(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Mark Enquiry as Lost"),
			fields: [
				{ fieldname: "reason", fieldtype: "Select", label: __("Reason"), reqd: 1,
				  options: "\nFee too high\nJoined another institute\nNot interested now\nNo response\nTiming or location\nCourse not suitable\nOther" },
				{ fieldname: "note", fieldtype: "Small Text", label: __("Note") },
				{ fieldtype: "HTML", options: `<div class="text-muted small">${__("Open follow-ups will be closed and scheduled demos cancelled. You can reopen later.")}</div>` },
			],
			primary_action_label: __("Mark Lost"),
			primary_action(values) {
				frappe.call({
					method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.mark_lost",
					args: { enquiry: frm.doc.name, ...values },
					callback: (r) => {
						d.hide(); frm.reload_doc();
						const m = r.message || {};
						frappe.show_alert({ indicator: "red", message: __("Marked Lost. {0} follow-up(s) closed, {1} demo(s) cancelled.", [m.closed_follow_ups || 0, m.cancelled_demos || 0]) }, 6);
					},
				});
			},
		});
		d.show();
	},
	validate(frm) {
		// a person is entered once (TNC, 9 Dec 2026): a new enquiry is refused when this mobile already has an
		// open enquiry, a Lost enquiry (reopen it) or a student (add the batch from the student). The server refuses too.
		if (!frm.is_new() || !frm.doc.mobile || frm.doc.mobile.replace(/\D/g, "").length < 10) return;
		return frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.check_duplicates",
			args: { mobile: frm.doc.mobile } }).then((r) => {
			const m = r.message || {};
			const open = (m.enquiries || [])[0];
			const lost = (m.lost || [])[0];
			const student = (m.students || []).find((x) => x.own_number);
			if (open) {
				frappe.validated = false;
				frappe.msgprint({ title: __("Duplicate enquiry"), indicator: "red", message: __("An open enquiry with this mobile already exists: {0} ({1}, {2}). Open that enquiry and continue there.",
					[`<a href="/app/student-enquiry/${open.name}"><b>${open.name}</b></a>`, open.student_name || "", open.status]) });
				return;
			}
			if (student) {
				frappe.validated = false;
				const run = (student.running || []).map((x) => `<b>${x.batch}</b> (${x.status})`).join(", ");
				frappe.msgprint({ title: __("Already a student"), indicator: "red", message:
					`<p>${__("{0} with this mobile is already a student ({1}).", [`<a href="/app/student/${student.name}"><b>${frappe.utils.escape_html(student.student_name)}</b></a>`, run || student.status])}</p>
					<p>${__("A new enquiry is not saved. For another batch, open the student and use {0}.", [`<b>${run ? __("Add to another batch") : __("Enrol in Batch")}</b>`])}</p>` });
				return;
			}
			if (lost) {
				frappe.validated = false;
				frappe.msgprint({ title: __("Duplicate enquiry"), indicator: "red", message: __("An enquiry with this mobile already exists and is marked Lost: {0} ({1}). Open it and press Reopen; a second enquiry for the same number is not saved.",
					[`<a href="/app/student-enquiry/${lost.name}"><b>${lost.name}</b></a>`, frappe.utils.escape_html(lost.student_name || "")]) });
			}
		});
	},
	mobile(frm) {
		if (!frm.doc.mobile || frm.doc.mobile.replace(/\D/g, "").length < 10) return;
		frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.check_duplicates",
			args: { mobile: frm.doc.mobile, exclude_enquiry: frm.doc.name } }).then((r) => {
			const m = r.message || {}; const parts = [];
			(m.students || []).forEach((s) => parts.push(`${__("Student")} <a href="/app/student/${s.name}"><b>${s.student_name}</b></a> (${s.status})`));
			(m.enquiries || []).forEach((e) => parts.push(`${__("Open enquiry")} <a href="/app/student-enquiry/${e.name}"><b>${e.student_name}</b></a> (${e.status})`));
			if (parts.length) frm.set_intro(`⚠ ${__("This mobile is already on file:")} ${parts.join(" · ")}`, "orange");
			else frm.set_intro("", "blue");
		});
	},
	schedule_demo(frm) {
		const to_sec = (t) => { if (!t) return null; const p = t.split(":").map(Number); return p[0] * 3600 + (p[1] || 0) * 60 + (p[2] || 0); };
		const show_duration = () => {
			const a = to_sec(d.get_value("from_time")), b = to_sec(d.get_value("to_time"));
			const $w = d.get_field("duration_html").$wrapper;
			if (a === null || b === null) { $w.empty(); return; }
			if (b <= a) { $w.html(`<div class="text-danger small">${__("To Time must be after From Time")}</div>`); return; }
			const m = Math.round((b - a) / 60), h = Math.floor(m / 60), mm = m % 60;
			$w.html(`<div class="small" style="padding:6px 10px;border-radius:6px;background:#dbeafe;color:#1e40af;display:inline-block"><b>${__("Duration")}:</b> ${h ? h + " h " : ""}${mm} min</div>`);
		};
		const paid = frm.__demo_fee_paid;
		const d = new frappe.ui.Dialog({
			title: __("Schedule Demo Class"),
			fields: [
				{ fieldname: "batch", fieldtype: "Link", label: __("Batch"), options: "Student Batch", reqd: 1, default: frm.doc.batch_interested || undefined,
				  description: frm.doc.course_interested ? __("Batches of {0}", [frm.doc.course_interested]) : __("Open batches"),
				  get_query: () => ({ filters: Object.assign({ status: ["in", ["Upcoming", "Ongoing"]] }, frm.doc.course_interested ? { course: frm.doc.course_interested } : {}) }) },
				{ fieldname: "demo_date", fieldtype: "Date", label: __("Date"), reqd: 1, default: frm.__next_demo_date || frappe.datetime.get_today() },
				{ fieldname: "from_time", fieldtype: "Time", label: __("From Time"), reqd: 1, onchange: () => show_duration() },
				{ fieldname: "to_time", fieldtype: "Time", label: __("To Time"), reqd: 1, onchange: () => show_duration() },
				{ fieldname: "duration_html", fieldtype: "HTML" },
				{ fieldname: "sb_fee", fieldtype: "Section Break", label: __("Demo fee") },
				// the demo fee is taken once per enquiry: a second demo day never asks for it again
				...(paid ? [{ fieldname: "fee_paid_html", fieldtype: "HTML", options: `<div class="small" style="padding:8px 12px;border-radius:6px;background:#dcfce7;color:#166534;display:inline-block">✓ ${__("Demo fee {0} already received on {1} ({2}). Not asked again.", [`<b>${format_currency(paid.demo_fee_amount, "INR")}</b>`, frappe.datetime.str_to_user(paid.demo_fee_paid_on), paid.name])}</div>` }] : [
				{ fieldname: "collect_fee", fieldtype: "Check", label: __("Collect demo fee now"), default: (frm.__demo_fee_amount || 500) > 0 ? 1 : 0 },
				{ fieldname: "fee_amount", fieldtype: "Currency", label: __("Amount"), depends_on: "collect_fee", default: frm.__demo_fee_amount || 500 },
				{ fieldname: "cb_fee", fieldtype: "Column Break" },
				{ fieldname: "mode_of_payment", fieldtype: "Link", label: __("Mode"), options: "Mode of Payment", default: "Cash", depends_on: "collect_fee", get_query: () => ({ filters: { enabled: 1 } }) },
				{ fieldname: "reference_no", fieldtype: "Data", label: __("Reference No"), depends_on: "eval:doc.collect_fee && doc.mode_of_payment && doc.mode_of_payment !== 'Cash'" }]),
			],
			primary_action_label: __("Schedule"),
			primary_action(values) {
				if (values.collect_fee && values.mode_of_payment !== "Cash" && !values.reference_no) { frappe.msgprint(__("Reference number is required for {0}", [values.mode_of_payment])); return; }
				if (d.__busy) return;
				if (values.collect_fee && !d.__fee_confirmed) {
					frappe.confirm(__("Have you received the demo fee of {0} by {1}?", [`<b>${format_currency(values.fee_amount, "INR")}</b>`, values.mode_of_payment || "Cash"]),
						() => { d.__fee_confirmed = true; d.get_primary_btn().click(); },
						() => { d.set_value("collect_fee", 0); frappe.show_alert({ message: __("Demo fee not collected. You can collect it later from the Demo Class."), indicator: "orange" }); });
					return;
				}
				d.__busy = true; d.get_primary_btn().prop("disabled", true);
				frappe.call({
					method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.schedule_demo",
					args: { enquiry: frm.doc.name, ...values },
					freeze: true, freeze_message: __("Scheduling..."),
					error: () => { d.__busy = false; d.get_primary_btn().prop("disabled", false); },
					callback: () => { d.hide(); frm.reload_doc(); frappe.show_alert({ message: __("Demo scheduled"), indicator: "green" }); },
				});
			},
		});
		d.show();
	},
	convert(frm) {
		frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.check_duplicates",
			args: { mobile: frm.doc.mobile, exclude_enquiry: frm.doc.name } }).then((r) => {
			const st = (r.message && r.message.students) || [];
			if (!st.length) return frm.trigger("convert_new");
			const s = st[0];
			const d2 = new frappe.ui.Dialog({
				title: __("Student already exists"),
				fields: [{ fieldtype: "HTML", options: `<p>${__("A student with mobile {0} already exists:", [`<b>${frm.doc.mobile}</b>`])}</p>
					<p style="padding:8px 12px;border-radius:6px;background:#dbeafe"><b>${s.student_name}</b> · ${s.name} · ${s.status}</p>
					<p class="text-muted">${__("One mobile number can have only one student. Link this student; for another batch open the student and use Add to another batch.")}</p>` }],
				primary_action_label: __("Yes, link this student"),
				primary_action() {
					frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.convert_to_student",
						args: { enquiry: frm.doc.name, link_student: s.name }, freeze: true,
						callback: (rr) => { d2.hide(); frappe.show_alert({ message: __("Linked to {0}", [rr.message]), indicator: "green" }); frappe.set_route("Form", "Student", rr.message); } });
				},
			});
			d2.show();
		});
	},
	convert_new(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Convert to Student"),
			fields: [
				{ fieldtype: "HTML", options: `<p class="text-muted">${__("Mobile, email, gender and city are copied from this enquiry. Add only what is new.")}</p>` },
				{ fieldname: "student_name", fieldtype: "Data", label: __("Student Name"), reqd: 1, default: real_name(frm), description: __("Required: a student cannot be created with only a mobile number.") },
				{ fieldname: "date_of_birth", fieldtype: "Date", label: __("Date of Birth") },
				{ fieldname: "gender", fieldtype: "Select", label: __("Gender"), options: "\nMale\nFemale\nOther", default: frm.doc.gender },
				{ fieldname: "aadhar_number", fieldtype: "Data", label: __("Aadhaar Number") },
				{ fieldname: "fathers_name", fieldtype: "Data", label: __("Father's Name") },
				{ fieldname: "guardian_mobile", fieldtype: "Data", label: __("Guardian Mobile") },
			],
			primary_action_label: __("Create Student"),
			primary_action(values) {
				frappe.call({
					method: "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.convert_to_student",
					args: { enquiry: frm.doc.name, extra: values },
					freeze: true,
					callback: (r) => { d.hide(); frappe.show_alert({ message: __("Student {0} created", [r.message]), indicator: "green" }); frappe.set_route("Form", "Student", r.message); },
				});
			},
		});
		d.show();
	},
	render_overview(frm) {
		const $w = frm.get_field("overview").$wrapper;
		if (frm.is_new()) { $w.empty(); return; }
		frappe.call({
			method: "tnc_v2_360ithub.admissions.api.get_enquiry_overview",
			args: { enquiry: frm.doc.name },
			callback: (r) => r.message && $w.html(r.message.html),
		});
	},
	admit(frm) {
		if (frm.is_dirty()) { frappe.msgprint(__("Please save the enquiry first.")); return; }
		const A = "tnc_v2_360ithub.admissions.admit.";
		const money = (n) => format_currency(flt(n), "INR");
		const dt = (x) => (x ? frappe.datetime.str_to_user(x) : "");
		const st = { plan: null, link_student: null, busy: false, generated: false };
		const CSS = `<style>
		.adm-sum{box-sizing:border-box;width:100%;padding:14px 16px;border:1px solid #dbeafe;border-radius:10px;background:#f8fbff;font-size:13.5px;overflow:hidden}
		.adm-sum .row{display:flex;justify-content:space-between;align-items:baseline;gap:12px;padding:7px 2px;border-bottom:1px solid #e8eef7;margin:0}.adm-sum .row:last-of-type{border-bottom:0}
		.adm-sum .l{color:#64748b;white-space:nowrap}.adm-sum .v{font-weight:600;text-align:right;white-space:nowrap}.adm-sum .big{background:#dbeafe;border-radius:6px;padding:8px 10px;margin:4px -2px}.adm-sum .big .v{font-size:18px;color:#1e3a8a}.adm-sum .minus .v{color:#b91c1c}
		.adm-dlg .modal-dialog{max-width:min(1400px,96vw)!important;width:96vw}.adm-dlg .modal-body{padding:14px 22px 6px}
		.adm-dlg .form-section .section-head{font-weight:700;color:#1e3a8a;background:#dbeafe;display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;letter-spacing:.06em;text-transform:uppercase}
		.adm-dlg .frappe-control[data-fieldname="regenerate"] .btn{margin-top:24px;background:#1e3a8a;color:#fff;border:0;font-weight:600}
		.adm-dlg .form-grid .grid-heading-row{background:#dbeafe!important;border-bottom:1px solid #bfdbfe}
		.adm-dlg .form-grid .grid-heading-row .grid-static-col,.adm-dlg .form-grid .grid-heading-row .row-index{color:#1e3a8a!important;font-weight:700}

		.adm-top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:4px}
		.adm-send{display:inline-flex;align-items:center;gap:7px;font-size:12.5px;font-weight:600;color:#15803d;background:#dcfce7;border:1px solid #86efac;border-radius:999px;padding:3px 12px 3px 8px;cursor:pointer;margin-bottom:8px}
		.adm-send input{accent-color:#15803d;width:15px;height:15px;margin:0}
		.adm-chip{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:600;background:#dbeafe;color:#1e3a8a;margin:0 6px 8px 0}.adm-chip.g{background:#dcfce7;color:#15803d}.adm-chip.o{background:#ffedd5;color:#9a3412}
		</style>`;
		const rows_from_table = () => (d.get_value("installments") || []).filter((r) => r.due_date || flt(r.amount)).map((r) => ({ due_date: r.due_date, amount: flt(r.amount), description: r.description }));
		const recalc = frappe.utils.debounce(() => {
			const v = d.get_values(true) || {};
			if (!v.batch) { d.fields_dict.summary.$wrapper.html(CSS + `<div class="adm-sum text-muted">${__("Choose a batch to see the fee plan.")}</div>`); return; }
			const rows = st.generated ? rows_from_table() : null;
			frappe.call({ method: A + "plan", args: { enquiry: frm.doc.name, batch: v.batch, number_of_installments: v.number_of_installments, installment_gap_days: v.installment_gap_days,
				first_due_date: v.first_due_date, discount_type: v.discount_type, discount_value: v.discount_value, discount_reason: v.discount_reason, gst_applicable: v.gst_applicable,
				installments: rows && rows.length ? JSON.stringify(rows) : null } }).then((r) => {
				st.plan = r.message; d.set_value("standard_fee", st.plan.fee);
				// an online batch: email is mandatory, like the name
				d.set_df_property("email", "reqd", st.plan.email_required ? 1 : 0);
				d.fields_dict.batch_dates.$wrapper.html(st.plan.batch_start ? `<div class="small" style="margin:-4px 0 10px;padding:6px 10px;border-radius:6px;background:#dbeafe;color:#1e3a8a;display:inline-block"><b>${__("Batch")}:</b> ${dt(st.plan.batch_start)} → ${dt(st.plan.batch_end)}</div>` : "");
				if (!st.generated) { fill_table(st.plan.rows); st.generated = true; }
				render_check(st.plan); render_summary(st.plan);
			});
		}, 250);
		const regenerate = () => { st.generated = false; recalc(); };
		// a batch other than the enquiry's: asked the moment it is picked, with both batches and fees.
		// Yes keeps it (the enquiry follows on admission); No puts the enquiry's batch back.
		const ask_batch = () => {
			let nb;
			try { nb = d.get_value("batch"); } catch (e) { return; }  // dialog still being built (its default batch)
			const enq_batch = frm.doc.batch_interested;
			if (!enq_batch || !nb || nb === enq_batch || st.batch_ok === nb || st.asking) return;
			st.asking = true;
			const esc = frappe.utils.escape_html, m = (x) => format_currency(x, "INR", 0);
			frappe.db.get_value("Student Batch", enq_batch, "standard_fee").then((r1) => frappe.db.get_value("Student Batch", nb, "standard_fee").then((r2) => {
				const ef = flt((r1.message || {}).standard_fee), nf = flt((r2.message || {}).standard_fee);
				const cd = new frappe.ui.Dialog({ title: __("Different batch from the enquiry"),
					fields: [{ fieldtype: "HTML", options: `
						<table class="table table-bordered" style="margin-bottom:12px"><tbody>
						<tr><td class="text-muted">${__("Enquiry is for")}</td><td><b>${esc(enq_batch)}</b></td><td>${__("fee")} ${m(ef)}</td></tr>
						<tr style="background:var(--yellow-50,#fefce8)"><td class="text-muted">${__("You picked")}</td><td><b>${esc(nb)}</b></td><td>${__("fee")} <b>${m(nf)}</b></td></tr>
						</tbody></table>
						<p style="font-size:15px;font-weight:600">${__("Is the student really joining {0}?", [esc(nb)])}</p>
						<p class="text-muted small">${__("On admission the enquiry is changed to {0} as well, and the change is noted on its timeline with your name.", [esc(nb)])}</p>` }],
					primary_action_label: __("Yes, {0}", [nb]),
					primary_action() { st.batch_ok = nb; st.asking = false; cd.hide(); },
					secondary_action_label: __("No, keep {0}", [enq_batch]),
					secondary_action() { cd.hide(); },
				});
				// closing the box any other way than Yes puts the enquiry's batch back
				cd.onhide = () => { st.asking = false; if (st.batch_ok !== nb) d.set_value("batch", enq_batch); };
				cd.show();
			}));
		};
		function fill_table(rows) {
			const grid = d.fields_dict.installments;
			grid.df.data = rows.map((r) => ({ installment_no: r.installment_no, due_date: r.due_date, amount: r.amount, description: r.description }));
			grid.grid.refresh();
		}
		function render_check(p) {
			const $w = d.fields_dict.instalment_check_html.$wrapper;
			const late = p.rows.filter((r) => r.beyond_batch);
			d.fields_dict.confirm_beyond_batch.toggle(late.length > 0);
			if (!p.batch_end) { $w.empty(); return; }
			const end_user = dt(p.batch_end);
			const errors = p.warnings.filter((w) => w.kind === "error").map((w) => `<div style="padding:8px 12px;border-radius:6px;background:#fee2e2;color:#7f1d1d;border:1px solid #fca5a5;font-weight:600;margin-top:6px">${w.text}</div>`).join("");
			if (!late.length) { $w.html(`<div class="small" style="color:#166534">✓ ${__("Batch runs {0} to {1}", [`<b>${dt(p.batch_start)}</b>`, `<b>${end_user}</b>`])} · ${__("all instalments fall within the batch")}</div>${errors}`); return; }
			const last = late.map((r) => r.due_date).sort().pop();
			$w.html(`<div style="padding:8px 12px;border-radius:6px;background:#fee2e2;color:#991b1b;border:1px solid #fecaca"><b>⚠ ${__("Batch ends on {0}", [end_user])}.</b> ${__("{0} instalment(s) are due after that, the last on {1}.", [late.length, dt(last)])} ${__("Collect the fee within the batch unless this was agreed.")}</div>${errors}`);
		}
		function render_summary(p) {
			const row = (l, v, cls = "") => `<div class="row ${cls}"><span class="l">${l}</span><span class="v">${v}</span></div>`;
			const first = p.rows[0], last = p.rows[p.rows.length - 1];
			d.fields_dict.summary.$wrapper.html(CSS + `<div class="adm-sum">
				${row(__("Standard fee"), money(p.fee))}${p.discount ? row(__("Discount"), "− " + money(p.discount), "minus") : ""}${p.demo_fee ? row(__("Demo fee already paid"), "− " + money(p.demo_fee), "minus") : ""}
				${row(__("Net payable"), money(p.net))}${p.gst ? row(__("GST"), "+ " + money(p.gst)) : ""}${row(__("Total payable"), money(p.grand_total), "big")}
				${row(__("Instalments"), `${p.rows.length} · ${dt(first && first.due_date)} → ${dt(last && last.due_date)}`)}
				<div class="small text-muted" style="margin-top:8px">${__("Fees are received afterwards from the student's Payments tab.")}</div></div>`);
			d.get_primary_btn().prop("disabled", !p.can_admit);
		}
		const d = new frappe.ui.Dialog({
			title: __("Admit {0}", [frm.doc.student_name || frm.doc.mobile]),
			size: "extra-large",
			fields: [
				{ fieldname: "chips", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Student") },
				{ fieldname: "student_name", fieldtype: "Data", label: __("Student Name"), reqd: 1, default: real_name(frm), description: __("Required: a student cannot be admitted with only a mobile number.") },
				{ fieldtype: "Column Break" },
				{ fieldname: "email", fieldtype: "Data", options: "Email", label: __("Email"), default: frm.doc.email || undefined, description: __("The Google account the student joins online classes with. Required for an online batch.") },
				{ fieldtype: "Column Break" },
				{ fieldname: "mobile_html", fieldtype: "HTML", options: `<div style="padding-top:26px"><span class="text-muted">${__("Mobile")}</span> <b>${frappe.utils.escape_html(frm.doc.mobile || "")}</b></div>` },
				{ fieldtype: "Section Break", label: __("Batch and fee") },
				{ fieldname: "batch", fieldtype: "Link", label: __("Batch"), options: "Student Batch", reqd: 1, default: frm.doc.batch_interested || undefined, get_query: () => ({ filters: { status: ["in", ["Upcoming", "Ongoing"]] } }), onchange: () => { ask_batch(); regenerate(); } },
				{ fieldname: "standard_fee", fieldtype: "Currency", label: __("Standard fee"), read_only: 1 },
				{ fieldname: "batch_dates", fieldtype: "HTML" },
				{ fieldname: "discount_type", fieldtype: "Select", label: __("Discount"), options: "\nAmount\nPercentage", onchange: regenerate },
				{ fieldname: "discount_value", fieldtype: "Float", label: __("Discount value"), depends_on: "discount_type", onchange: regenerate },
				{ fieldname: "discount_reason", fieldtype: "Data", label: __("Discount reason"), depends_on: "discount_type", mandatory_depends_on: "discount_type" },
				{ fieldname: "gst_applicable", fieldtype: "Check", label: __("GST applicable"), onchange: recalc },
				{ fieldtype: "Column Break" },
				{ fieldname: "summary", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Instalments") },
				{ fieldname: "number_of_installments", fieldtype: "Int", label: __("Number of instalments"), default: 1 },
				{ fieldtype: "Column Break" },
				{ fieldname: "installment_gap_days", fieldtype: "Int", label: __("Days between instalments"), default: 30 },
				{ fieldtype: "Column Break" },
				{ fieldname: "first_due_date", fieldtype: "Date", label: __("First due date"), default: frappe.datetime.get_today() },
				{ fieldtype: "Column Break" },
				{ fieldname: "regenerate", fieldtype: "Button", label: __("Generate Instalments"), click: regenerate },
				{ fieldtype: "Section Break" },
				{ fieldname: "grid_note", fieldtype: "HTML", options: `<div class="text-muted small" style="margin-bottom:4px">${__("Edit any amount or date. Change one amount and the other instalments re-split so the total stays equal to Net Payable.")}</div>` },
				{ fieldname: "installments", fieldtype: "Table", label: "", cannot_add_rows: false, in_place_edit: true, data: [], get_data: () => d.fields_dict.installments.df.data,
				  fields: [
					{ fieldname: "installment_no", fieldtype: "Int", label: __("No"), read_only: 1 },
					{ fieldname: "due_date", fieldtype: "Date", label: __("Due Date"), in_list_view: 1, reqd: 1, columns: 3 },
					{ fieldname: "amount", fieldtype: "Currency", label: __("Amount"), in_list_view: 1, reqd: 1, columns: 3 },
					{ fieldname: "description", fieldtype: "Data", label: __("Description"), in_list_view: 1, columns: 4 },
				  ] },
				{ fieldname: "instalment_check_html", fieldtype: "HTML" },
				{ fieldname: "confirm_beyond_batch", fieldtype: "Check", label: __("Some instalments fall after the batch ends. I know, continue."), hidden: 1 },
			],
			primary_action_label: __("Admit now"),
			primary_action(v) {
				if (st.busy || !st.plan) return;
				if (!real_name({ doc: { student_name: v.student_name, mobile: frm.doc.mobile } })) { frappe.msgprint(__("Please enter the student's name. A student cannot be admitted with only a mobile number.")); return; }
				if (v.discount_type && !(v.discount_reason || "").trim()) { frappe.msgprint(__("Please give the reason for the discount.")); return; }
				if (st.plan.email_required && !(v.email || "").trim()) { frappe.msgprint(__("This is an online batch. Please enter the student's email (the Google account used to join the class).")); return; }
				if ((v.email || "").trim() && !frappe.utils.validate_type(v.email.trim(), "email")) { frappe.msgprint(__("Please enter a correct email address.")); return; }
				if (st.plan.rows.some((r) => r.beyond_batch) && !v.confirm_beyond_batch) { frappe.msgprint(__("Some instalments fall after the batch ends. Tick 'I know, continue' or change the dates.")); return; }
				const rows = rows_from_table();
				if (!rows.length) { frappe.msgprint(__("Press Generate Instalments first.")); return; }
				// safety net: a different batch must have been confirmed when it was picked
				if (frm.doc.batch_interested && v.batch !== frm.doc.batch_interested && st.batch_ok !== v.batch) { ask_batch(); return; }
				st.busy = true;
				frappe.call({ method: A + "admit", args: { enquiry: frm.doc.name, link_student: st.link_student, batch: v.batch, extra: JSON.stringify({ student_name: v.student_name, email: (v.email || "").trim() }), discount_type: v.discount_type, discount_value: v.discount_value, discount_reason: v.discount_reason,
					gst_applicable: v.gst_applicable, number_of_installments: rows.length, installment_gap_days: v.installment_gap_days, first_due_date: v.first_due_date, send_form: d.fields_dict.chips.$wrapper.find(".send-form").is(":checked") ? 1 : 0,
					confirm_beyond_batch: v.confirm_beyond_batch, installments: JSON.stringify(rows), batch_change_confirmed: st.batch_ok === v.batch ? 1 : 0 }, freeze: true, freeze_message: __("Admitting...") }).then((res) => {
					st.busy = false; d.hide(); const x = res.message;
					const line = (l, val) => `<tr><td class="text-muted" style="padding:4px 12px 4px 0">${l}</td><td style="padding:4px 0"><b>${val}</b></td></tr>`;
					const bio = x.offline ? (x.biometric_id
						? `<div style="margin:0 0 14px;padding:14px 18px;border-radius:10px;border:2px solid var(--green-600,#16a34a);background:var(--green-50,#ecfdf5);color:var(--green-800,#166534)">
							<div style="font-size:13px;font-weight:600">${__("Biometric ID for the attendance machine")}</div>
							<div style="font-size:34px;font-weight:800;line-height:1.2">${frappe.utils.escape_html(x.biometric_id)}</div>
							<div class="small">${__("Take the student to the machine and enrol their face / finger under this number.")}</div></div>`
						: `<div style="margin:0 0 14px;padding:10px 14px;border-radius:8px;background:var(--yellow-50,#fefce8);color:var(--yellow-800,#854d0e)">${__("Biometric ID not given yet. It will show on the student page once the attendance machine connection gives it.")}</div>`) : "";
					frappe.msgprint({ title: __("Admitted"), indicator: "green", message: bio + `<table>
						${line(__("Student"), `<a href="/app/student/${x.student}">${x.student}</a>`)}${line(__("Enrolment"), `<a href="/app/student-batch-enrollment/${x.enrollment}">${x.enrollment}</a>`)}
						${line(__("Fee order"), `<a href="/app/sales-order/${x.sales_order}">${x.sales_order}</a> · ${money(x.grand_total)}`)}${x.demo_fee_adjusted ? line(__("Demo fee adjusted"), money(x.demo_fee_adjusted)) : ""}
						${line(__("To collect"), money(x.pending) + ` · <span class="text-muted">${__("Receive Payment from the student's Payments tab")}</span>`)}
						${x.form_sent ? line(__("Admission form"), x.form_sent.status === "Sent" ? __("link sent on WhatsApp") : __("link not sent: {0}", [frappe.utils.escape_html(x.form_sent.reason || x.form_sent.status)])) : ""}</table>`,
						primary_action: { label: __("Open Student"), action: () => frappe.set_route("Form", "Student", x.student) } });
					frm.reload_doc();
				}).catch(() => { st.busy = false; });
			},
		});
		d.$wrapper.addClass("adm-dlg"); d.$wrapper.find(".modal-dialog").css({ "max-width": "min(1400px, 96vw)", width: "96vw" });
		$(document.head).find("#adm-dlg-css").remove(); $(CSS).attr("id", "adm-dlg-css").appendTo(document.head);
		// an amount typed into one instalment stays as typed and the others re-split so the total
		// always equals Net Payable without the counsellor doing the arithmetic (27 Oct meeting):
		// the rows after the edited one when there are any, else the rows before it
		const rebalance = (idx) => {
			const grid = d.fields_dict.installments.grid, rows = grid.df.data || [];
			if (!st.plan || idx < 1 || idx > rows.length || rows.length < 2) return;
			const after = rows.slice(idx), before = rows.slice(0, idx - 1);
			const others = after.length ? after : before, kept = after.length ? before : [];
			const fixed = flt(rows[idx - 1].amount) + kept.reduce((t, r) => t + flt(r.amount), 0);
			const remain = Math.round(flt(st.plan.net) - fixed);
			if (remain < 0) return;
			const each = Math.floor(remain / others.length);
			others.forEach((r, i) => { r.amount = i === others.length - 1 ? remain - each * (others.length - 1) : each; });
			grid.refresh();
		};
		d.fields_dict.installments.grid.wrapper.on("change", "input[data-fieldname='amount']", (e) => {
			if (st.generated) rebalance(cint($(e.target).closest(".grid-row").attr("data-idx")));
		});
		// the table's rows drive the summary and the batch check
		d.fields_dict.installments.grid.wrapper.on("change", () => { if (st.generated) recalc(); });
		frappe.call({ method: A + "preview", args: { enquiry: frm.doc.name } }).then((r) => {
			const p = r.message || {};
			d.fields_dict.chips.$wrapper.html(CSS + `<div class="adm-top"><div>${p.demo_fee_paid ? `<span class="adm-chip g">${__("Demo fee paid {0}", [money(p.demo_fee_paid)])}</span>` : ""}${p.form_received ? `<span class="adm-chip g">${__("Admission form received")}</span>` : `<span class="adm-chip o">${__("Form not submitted by student")}</span>`}<span class="adm-chip">${__("Counsellor")}: ${p.counsellor || "—"}</span></div>
				${p.form_received ? "" : `<label class="adm-send"><input type="checkbox" class="send-form" checked> 💬 ${__("Send admission form on WhatsApp to get the student's details")}</label>`}</div>`);
			const dup = p.duplicate_students || [];
			const show = () => { d.show(); recalc(); };
			const running = p.running || [];
			if (!dup.length && !running.length) return show();
			// one mobile = one student: the admission goes on the existing student. If that student is
			// already running in a batch, admitting into another batch needs a deliberate Yes.
			const s = dup[0];
			if (s) st.link_student = s.name;
			const who = s ? `<p style="padding:8px 12px;border-radius:6px;background:#dbeafe"><b>${s.student_name}</b> · ${s.name} · ${s.status}</p>` : "";
			if (!running.length) {
				frappe.msgprint(`${__("A student with mobile {0} already exists:", [`<b>${p.mobile}</b>`])}${who}${__("This admission will be added to that student. One mobile number can have only one student.")}`, __("Existing student"));
				return show();
			}
			// already running in a batch: no admission from an enquiry; another batch is done from the student
			const list = running.map((r) => `<li><b>${r.batch}</b> · ${r.name} · ${r.status}</li>`).join("");
			st.link_student = null;
			frappe.msgprint({ title: __("Already enrolled"), indicator: "red", message:
				`<p>${__("Mobile {0} is already a student and is enrolled in:", [`<b>${p.mobile}</b>`])}</p>${who}<ul>${list}</ul>
				<p>${__("A new admission from an enquiry is not allowed while a batch is running.")}</p>
				<p>${s ? __("For another batch, open the student {0} and use Add to another batch.", [`<a href="/app/student/${s.name}"><b>${s.name}</b></a>`]) : __("For another batch, open the student and use Add to another batch.")}</p>` });
		});
	},
});
