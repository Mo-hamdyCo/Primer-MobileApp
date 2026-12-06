// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

const AUDIENCE_DOCTYPE_MAP = {
	Profile: "Mobile Access Profile",
	Branch: "Branch",
	Department: "Department",
	Employee: "Employee",
};

frappe.ui.form.on("Mobile Announcement", {
	refresh(frm) {
		const isSent = frm.doc.status === "Sent";
		if (isSent) {
			frm.disable_save();
			frm.set_intro(__("This announcement was already sent and is now read-only."), "blue");
		} else if (!frm.is_new()) {
			frm.add_custom_button(__("Preview Audience"), function () {
				frappe.call({
					method: "primer_mobile.primer_mobile_app.doctype.mobile_announcement.mobile_announcement.preview_audience",
					args: { name: frm.doc.name },
					freeze: true,
					callback(r) {
						if (!r.message) return;
						const sample = (r.message.sample || []).map((u) => `<li>${frappe.utils.escape_html(u)}</li>`).join("");
						frappe.msgprint({
							title: __("Audience Preview"),
							message: `<p><b>${__("Total recipients")}: ${r.message.count}</b></p>${sample ? `<ul>${sample}</ul>` : ""}`,
						});
					},
				});
			});

			frm.add_custom_button(__("Send Now"), function () {
				frappe.confirm(
					__("Send this announcement to the selected audience now? It will become read-only after sending."),
					function () {
						frappe.call({
							method: "primer_mobile.primer_mobile_app.doctype.mobile_announcement.mobile_announcement.send_now",
							args: { name: frm.doc.name },
							freeze: true,
							callback(r) {
								if (r.message && r.message.ok) {
									frappe.show_alert({
										message: __("Announcement queued for {0} recipient(s).", [r.message.recipients_count]),
										indicator: "green",
									});
									frm.reload_doc();
								}
							},
						});
					}
				);
			}).addClass("btn-primary");
		}
	},

	audience_type(frm) {
		const dt = AUDIENCE_DOCTYPE_MAP[frm.doc.audience_type];
		if (!dt) return;
		(frm.doc.audience_rows || []).forEach((row) => {
			frappe.model.set_value(row.doctype, row.name, "target_doctype", dt);
		});
	},
});

frappe.ui.form.on("Mobile Announcement Audience", {
	audience_rows_add(frm, cdt, cdn) {
		const dt = AUDIENCE_DOCTYPE_MAP[frm.doc.audience_type];
		if (dt) {
			frappe.model.set_value(cdt, cdn, "target_doctype", dt);
		}
	},
});
