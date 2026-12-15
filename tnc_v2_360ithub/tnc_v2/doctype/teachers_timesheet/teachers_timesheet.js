
// frappe.ui.form.on("Teachers Timesheet", {
//     refresh: function (frm) {
//         if (!frm.is_new()) {
//             // Approval logic (unchanged)
//             frappe.call({
//                 method: "frappe.client.get",
//                 args: {
//                     doctype: "TNC Settings",
//                     name: "TNC Settings",
//                 },
//                 callback: function (r) {
//                     if (r.message && r.message.teacher_timesheet_approval) {
//                         const allowed_users = r.message.teacher_timesheet_approval.map(row => row.user);
//                         if ((allowed_users.includes(frappe.session.user) || frappe.session.user === "Administrator") && frm.doc.status === "Draft") {
//                             frm.add_custom_button(__("Approve"), function () {
//                                 frappe.confirm(__("Are you sure you want to approve?"), function () {
//                                     frm.set_value("status", "Submitted");
//                                     frm.save();
//                                 });
//                             }).addClass("btn-primary");
//                         }
//                     }
//                 },
//             });
//         }

//         // Updated Note: Removing mention of minutes
//         frm.set_intro(__("Note: Please enter the duration in <b>Hours</b> (e.g., 1.5 for 1 hour 30 mins)."), "blue");

//         if (frm.doc.status === "Submitted") {
//             frm.disable_form();
//         }
//         toggle_activity_add_row(frm);
//     },

//     onload: function (frm) {
//         if (!frm.doc.teacher_id) {
//             frappe.call({
//                 method: "frappe.client.get_list",
//                 args: {
//                     doctype: "Teacher",
//                     filters: { email: frappe.session.user },
//                     fields: ["name"],
//                 },
//                 callback: function (r) {
//                     if (r.message && r.message.length > 0) {
//                         frm.set_value("teacher_id", r.message[0].name);
//                         frm.set_df_property("teacher_id", "read_only", 1);
//                     }
//                 },
//             });
//         }
//     },
// });

// frappe.ui.form.on("Activities", {
//     activity_name: function (frm, cdt, cdn) {
//         let row = locals[cdt][cdn];
//         if (row.activity_name && frm.doc.teacher_id) {
//             frappe.call({
//                 method: "tnc_v2_360ithub.tnc_v2.doctype.teachers_timesheet.teachers_timesheet.get_rate_for_activity",
//                 args: {
//                     teacher_id: frm.doc.teacher_id,
//                     activity_name: row.activity_name,
//                 },
//                 callback: function (r) {
//                     if (r.message) {
//                         let rate = typeof r.message === 'object' ? r.message.rate : r.message;
//                         let uom = typeof r.message === 'object' ? r.message.uom : row.uom;
//                         frappe.model.set_value(cdt, cdn, "activity_fee", rate);
//                         frappe.model.set_value(cdt, cdn, "uom", uom);
//                         calculate_row_amount(frm, cdt, cdn);
//                     }
//                 },
//             });
//         }
//     },
//     qty: function (frm, cdt, cdn) {
//         calculate_row_amount(frm, cdt, cdn);
//     },
//     activity_fee: function (frm, cdt, cdn) {
//         calculate_row_amount(frm, cdt, cdn);
//     },
//     activity_type_remove: function (frm) {
//         calculate_grand_total(frm);
//     }
// });

// /** 
//  * UPDATED: Pure Hourly Calculation
//  */
// function calculate_row_amount(frm, cdt, cdn) {
//     let child = locals[cdt][cdn];
//     let qty = flt(child.qty) || 0;
//     let rate = flt(child.activity_fee) || 0;

//     // Direct multiplication (Amount = Quantity * Rate)
//     let amount = qty * rate;

//     frappe.model.set_value(cdt, cdn, "amount", amount);
//     calculate_grand_total(frm);
// }

// function calculate_grand_total(frm) {
//     let grand_total = 0;
//     (frm.doc.activity_type || []).forEach((row) => {
//         grand_total += flt(row.amount);
//     });
//     frm.set_value("grand_total", grand_total);
// }

// function toggle_activity_add_row(frm) {
//     if (frm.doc.activity_type && frm.doc.activity_type.length >= 1) {
//         frm.get_field("activity_type").grid.cannot_add_rows = true;
//     } else {
//         frm.get_field("activity_type").grid.cannot_add_rows = false;
//     }
//     frm.refresh_field("activity_type");
// }



frappe.ui.form.on("Teachers Timesheet", {
    refresh: function (frm) {
        // 1. Clear buttons to prevent duplicates
         frm.clear_custom_buttons();

        if (!frm.is_new()) {
            frappe.call({
                method: "frappe.client.get",
                args: {
                    doctype: "TNC Settings",
                    name: "TNC Settings",
                },
                callback: function (r) {
                    if (r.message && r.message.teacher_timesheet_approval) {
                        const allowed_users = r.message.teacher_timesheet_approval.map(row => row.user);
                        const is_approver = allowed_users.includes(frappe.session.user) || frappe.session.user === "Administrator";

                        if (is_approver && frm.doc.status === "Pending") {
                            
                            // APPROVE ACTION
                            frm.add_custom_button(__("Approve"), function () {
                                frappe.confirm(__("Are you sure you want to <b>APPROVE</b> this timesheet? <br><small>This will validate rates in Teacher Master before approval.</small>"), function () {
                                    handle_status_update(frm, "Approved");
                                });
                            }, __("Actions")).addClass("btn-primary");

                            // REJECT ACTION
                            frm.add_custom_button(__("Reject"), function () {
                                frappe.prompt([
                                    {
                                        label: 'Reason for Rejection',
                                        fieldname: 'reason',
                                        fieldtype: 'Small Text',
                                        reqd: 1
                                    }
                                ], (values) => {
                                    handle_status_update(frm, "Rejected", values.reason);
                                }, __('Provide Rejection Reason'), __('Submit'));
                            }, __("Actions")).addClass("btn-danger");
                        }
                    }
                },
            });
        }

        if (frm.doc.status === "Approved" || frm.doc.status === "Rejected") {
            frm.disable_form();
        }
        toggle_activity_add_row(frm);
    
    },

    onload: function (frm) {
        if (!frm.doc.teacher_id) {
            frappe.call({
                method: "frappe.client.get_list",
                args: {
                    doctype: "Teacher",
                    filters: { email: frappe.session.user },
                    fields: ["name"],
                },
                callback: function (r) {
                    if (r.message && r.message.length > 0) {
                        frm.set_value("teacher_id", r.message[0].name);
                        frm.set_df_property("teacher_id", "read_only", 1);
                    }
                },
            });
        }
    },
});

// --- Calculations Logic ---

// --- Syllabus pickers on the class row ---
// Chapter is an Autocomplete whose choices are the chosen subject's chapters. The choices are
// pushed onto the table definition (for rows rendered later) and onto any Chapter editor that is
// already open in the row or in the row's expanded form.
function apply_chapter_options(frm, cdn, options) {
    const grid = frm.fields_dict.activity_type.grid;
    grid.update_docfield_property("chapter", "options", options);
    const row = grid.grid_rows_by_docname && grid.grid_rows_by_docname[cdn];
    if (!row) return;
    const inline = row.on_grid_fields_dict && row.on_grid_fields_dict.chapter;
    const expanded = row.grid_form && row.grid_form.fields_dict && row.grid_form.fields_dict.chapter;
    [inline, expanded].forEach((ctrl) => { if (ctrl && ctrl.set_data) ctrl.set_data(options); });
}

function load_chapter_options(frm, cdn, subject) {
    if (!subject) { apply_chapter_options(frm, cdn, []); return; }
    frm.__chapters = frm.__chapters || {};
    if (frm.__chapters[subject]) { apply_chapter_options(frm, cdn, frm.__chapters[subject]); return; }
    frappe.call({ method: "tnc_v2_360ithub.tnc_v2.doctype.teachers_timesheet.teachers_timesheet.get_chapters", args: { subject } }).then((r) => {
        frm.__chapters[subject] = r.message || [];
        apply_chapter_options(frm, cdn, frm.__chapters[subject]);
    });
}

frappe.ui.form.on("Teachers Timesheet", {
    setup(frm) {
        // only the activities switched on in the Activity list can be picked
        frm.set_query("activity_name", "activity_type", () => ({ filters: { enable: 1 } }));
        frm.set_query("batch", "activity_type", () => ({ filters: { status: ["in", ["Upcoming", "Ongoing"]] } }));
        frm.set_query("subject", "activity_type", () => ({ query: "tnc_v2_360ithub.tnc_v2.doctype.teachers_timesheet.teachers_timesheet.subject_query" }));
    },
    onload_post_render(frm) {
        (frm.doc.activity_type || []).forEach((row) => { if (row.subject) load_chapter_options(frm, row.name, row.subject); });
    },
});

frappe.ui.form.on("Activities", {
    form_render(frm, cdt, cdn) { tnc_lock_qty(frm, locals[cdt][cdn]); },
    // From / To on a class row: minutes are worked out, not typed
    batch: function (frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (row.batch && !(row.from_time && row.to_time)) frappe.show_alert({ message: __("Set the class From and To time: student attendance is marked from it."), indicator: "orange" }, 6);
        tnc_lock_qty(frm, row);
    },
    uom: function (frm, cdt, cdn) { tnc_lock_qty(frm, locals[cdt][cdn]); },
    // Frappe stamps the clock (with seconds) into every empty Time box of a new row; the server
    // reads a time with seconds as "not given", so a new row starts with both boxes empty
    activity_type_add: function (frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        row.from_time = null; row.to_time = null;
        frm.refresh_field("activity_type");
    },
    // the time picker starts from the clock and keeps its seconds: a picked time is HH:MM:00
    from_time: function (frm, cdt, cdn) { if (!tnc_drop_seconds(cdt, cdn, "from_time")) tnc_minutes_from_times(frm, cdt, cdn); },
    to_time: function (frm, cdt, cdn) { if (!tnc_drop_seconds(cdt, cdn, "to_time")) tnc_minutes_from_times(frm, cdt, cdn); },
    subject: function (frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        frappe.model.set_value(cdt, cdn, "chapter", "");
        load_chapter_options(frm, cdn, row.subject);
    },
    chapter_status: function (frm, cdt, cdn) {
        // keep the flag the report reads in step with what was picked
        const row = locals[cdt][cdn];
        frappe.model.set_value(cdt, cdn, "chapter_completed", row.chapter_status === "Completed" ? 1 : 0);
    },
    form_render: function (frm, cdt, cdn) {
        // the row was opened in its own form: give its Chapter box the list too
        const row = locals[cdt][cdn];
        if (row.subject) load_chapter_options(frm, cdn, row.subject);
    },
    activity_name: function (frm, cdt, cdn) {
        let row = locals[cdt][cdn];
        // a class (ticked on the Activity) gets its minutes from From / To; the quantity box is locked
        if (!row.activity_name) { row.__is_class = 0; tnc_lock_qty(frm, row); }
        else frappe.db.get_value("Activity", row.activity_name, "is_class").then((r) => {
            row.__is_class = r.message && r.message.is_class ? 1 : 0;
            if (row.__is_class && !(row.from_time && row.to_time)) frappe.show_alert({ message: __("This is a class: set From and To time. The minutes come from them."), indicator: "orange" }, 6);
            tnc_lock_qty(frm, row);
        });
        if (row.activity_name && frm.doc.teacher_id) {
            frappe.call({
                method: "tnc_v2_360ithub.tnc_v2.doctype.teachers_timesheet.teachers_timesheet.get_rate_for_activity",
                args: {
                    teacher_id: frm.doc.teacher_id,
                    activity_name: row.activity_name,
                },
                callback: function (r) {
                    if (r.message) {
                        let rate = typeof r.message === 'object' ? r.message.rate : r.message;
                        let uom = typeof r.message === 'object' ? r.message.uom : row.uom;
                        frappe.model.set_value(cdt, cdn, "activity_fee", rate);
                        frappe.model.set_value(cdt, cdn, "uom", uom);
                        calculate_row_amount(frm, cdt, cdn);
                    }
                },
            });
        }
    },
    qty: function (frm, cdt, cdn) {
        calculate_row_amount(frm, cdt, cdn);
    },
    activity_fee: function (frm, cdt, cdn) {
        calculate_row_amount(frm, cdt, cdn);
    }
});

function calculate_row_amount(frm, cdt, cdn) {
    let child = locals[cdt][cdn];
    let qty = flt(child.qty) || 0;
    let rate = flt(child.activity_fee) || 0;
    let amount = qty * rate;
    frappe.model.set_value(cdt, cdn, "amount", amount);
    calculate_grand_total(frm);
}

function calculate_grand_total(frm) {
    let grand_total = 0;
    (frm.doc.activity_type || []).forEach((row) => {
        grand_total += flt(row.amount);
    });
    frm.set_value("grand_total", grand_total);
}

function toggle_activity_add_row(frm) {
    // Prevent adding rows if status is not Pending or if a row already exists
    if (frm.doc.status !== "Pending" || (frm.doc.activity_type && frm.doc.activity_type.length >= 1)) {
        frm.get_field("activity_type").grid.cannot_add_rows = true;
    } else {
        frm.get_field("activity_type").grid.cannot_add_rows = false;
    }
    frm.refresh_field("activity_type");
}


function handle_status_update(frm, status, reason = null) {
    frappe.call({
        method: "tnc_v2_360ithub.tnc_v2.doctype.teacher.teacher.update_timesheet_status",
        args: {
            name: frm.doc.name,
            target_status: status,
            reason: reason
        },
        freeze: true,
        callback: function(r) {
            if (!r.exc) {
                frm.reload_doc();
                frappe.show_alert({
                    message: __(`Timesheet has been ${status}`), 
                    indicator: status === 'Approved' ? 'green' : 'red'
                });
            }
        }
    });
}

// Sets the time back to HH:MM:00 when it carries seconds; returns true when it changed it (the
// change fires the handler again, which then works out the minutes)
function tnc_drop_seconds(cdt, cdn, field) {
    const v = locals[cdt][cdn][field];
    if (!v) return false;
    const [h, m, sec] = String(v).split(":");
    if (sec === undefined || /^0+(\.0+)?$/.test(sec)) return false;
    frappe.model.set_value(cdt, cdn, field, `${String(Number(h)).padStart(2, "0")}:${String(Number(m)).padStart(2, "0")}:00`);
    return true;
}

function tnc_minutes_from_times(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    tnc_lock_qty(frm, row);
    if (!row.from_time || !row.to_time) return;
    const [fh, fm] = row.from_time.split(":").map(Number);
    let [th, tm] = row.to_time.split(":").map(Number);
    let mins = (th * 60 + tm) - (fh * 60 + fm);
    if (mins <= 0 && th < 12) {
        // "2:00" after a 10:00 start means 2:00 PM
        th += 12; mins += 12 * 60;
        frappe.model.set_value(cdt, cdn, "to_time", `${String(th).padStart(2, "0")}:${String(tm).padStart(2, "0")}:00`);
    }
    if (mins <= 0) { frappe.show_alert({ message: __("To Time must be after From Time"), indicator: "red" }); return; }
    const uom = row.uom || "Minute";
    frappe.model.set_value(cdt, cdn, "qty", uom === "Hour" ? Math.round(mins / 60 * 100) / 100 : mins);
}

// Quantity is typed only when the row has no class time; with From and To it is worked out
function tnc_lock_qty(frm, row) {
    // a class row (activity ticked "Class with students", or a batch chosen) gets its minutes from the class time
    const locked = !!row.__is_class || !!row.batch || !!(row.from_time && row.to_time);
    const grid_row = frm.fields_dict.activity_type.grid.grid_rows_by_docname[row.name];
    if (grid_row && grid_row.docfields) {
        const df = grid_row.docfields.find((d) => d.fieldname === "qty");
        if (df) { df.read_only = locked ? 1 : 0; grid_row.refresh_field && grid_row.refresh_field("qty"); }
    }
}
