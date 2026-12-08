frappe.ui.form.on("Student", {
	refresh(frm) {
		if (!frm.is_new() && !frm.doc.terms_accepted && frm.doc.status === "Active") {
			frm.dashboard.clear_headline();
			frm.dashboard.set_headline(`<span class="indicator-pill orange no-indicator-dot">${__("Form not submitted by student")}</span> ${__("Student has not filled the admission form yet, details are missing.")} ${frm.doc.enquiry ? `<a href="/app/student-enquiry/${frm.doc.enquiry}">${__("Send the form again from the enquiry")}</a>` : ""}`);
		}
		// the admission form was sent at Admit; while the student has not filled it, the counsellor can send the link again from here
		if (!frm.is_new() && !frm.doc.terms_accepted && frm.doc.status === "Active" && frm.doc.enquiry) {
			const P = "tnc_v2_360ithub.tnc_v2.doctype.student_enquiry.student_enquiry.";
			tnc_link_button(frm, { label: __("Resend admission form"), enquiry: frm.doc.enquiry, preview: P + "admission_link_preview", send: P + "send_admission_link",
				hint: __("The admission form link is added automatically at the end of the message."), state: "partial", title: __("Student has not filled the admission form. Send the link again on WhatsApp.") });
		}
		frm.trigger("render_overview");
		frm.trigger("render_payments");
		frm.trigger("render_followups");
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
			frm.add_custom_button(__("Enrol in Batch"), () => {
				// one running admission per person: while any batch is running, no new admission (TNC, 8 Dec 2026)
				frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.student_batch_enrollment.student_batch_enrollment.running_for_student",
					args: { student: frm.doc.name } }).then((r) => {
					const rows = r.message || [];
					if (!rows.length) return frappe.new_doc("Student Batch Enrollment", { student: frm.doc.name });
					const list = rows.map((x) => `<li><b>${x.batch}</b> · ${x.name} · ${x.status}</li>`).join("");
					frappe.msgprint({ title: __("Already enrolled"), indicator: "red",
						message: `<p>${__("{0} is already enrolled in:", [`<b>${frm.doc.student_name}</b>`])}</p><ul>${list}</ul><p>${__("A new admission is not allowed while a batch is running. To move the student, first set that admission to Left or Completed.")}</p>` });
				});
			}).addClass("btn-primary");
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
				frm.dashboard.clear_headline();
				if (r.message.pending > 0) {
					frm.dashboard.set_headline_alert(
						`${__("Pending fee")}: <b>${format_currency(r.message.pending, "INR")}</b>` +
						(r.message.missing_docs ? ` · ${r.message.missing_docs} ${__("document(s) missing")}` : ""),
						r.message.missing_docs ? "orange" : "blue"
					);
				}
			},
		});
	},
});
