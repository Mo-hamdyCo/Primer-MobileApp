// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

frappe.ui.form.on("Mobile Device", {
	refresh(frm) {
		if (frm.is_new()) return;

		frm.add_custom_button(__("Force Re-login"), function () {
			frappe.confirm(
				__("End active session on this device and force the employee to log in again?"),
				function () {
					frappe.call({
						method: "primer_mobile.api.v1.admin.force_relogin",
						args: { device: frm.doc.name },
						freeze: true,
						callback() {
							frappe.show_alert({ message: __("Session revoked."), indicator: "orange" });
							frm.reload_doc();
						},
					});
				}
			);
		}, __("Actions"));

		if (frm.doc.enabled) {
			frm.add_custom_button(__("Block Device"), function () {
				frappe.call({
					method: "primer_mobile.api.v1.admin.block_device",
					args: { device: frm.doc.name },
					freeze: true,
					callback() {
						frappe.show_alert({ message: __("Device blocked."), indicator: "red" });
						frm.reload_doc();
					},
				});
			}, __("Actions"));
		} else {
			frm.add_custom_button(__("Unblock Device"), function () {
				frappe.call({
					method: "primer_mobile.api.v1.admin.unblock_device",
					args: { device: frm.doc.name },
					freeze: true,
					callback() {
						frappe.show_alert({ message: __("Device unblocked."), indicator: "green" });
						frm.reload_doc();
					},
				});
			}, __("Actions"));
		}

		frm.add_custom_button(__("Send Test Push"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.send_test_push",
				args: { device_name: frm.doc.name },
				freeze: true,
				callback(r) {
					if (r.message) {
						frappe.msgprint(r.message.message);
					}
				},
			});
		}, __("Actions"));
	},
});
