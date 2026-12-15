// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

frappe.ui.form.on("Mobile Device", {
	refresh(frm) {
		if (frm.is_new()) return;

		frm.add_custom_button(__("Revoke"), function () {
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

		if (frm.doc.user) {
			frm.add_custom_button(__("Revoke All User Devices"), function () {
				frappe.confirm(
					__("Force re-login on ALL devices of user {0}?", [frm.doc.user]),
					function () {
						frappe.call({
							method: "primer_mobile.api.v1.admin.force_relogin",
							args: { user: frm.doc.user },
							freeze: true,
							callback(r) {
								const cnt = (r.message && r.message.revoked_count) || 0;
								frappe.show_alert({ message: __("Revoked {0} device(s).", [cnt]), indicator: "orange" });
								frm.reload_doc();
							},
						});
					}
				);
			}, __("Actions"));
		}

		frm.add_custom_button(__("Mark Stale"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.mark_device_stale",
				args: { device: frm.doc.name },
				freeze: true,
				callback() {
					frappe.show_alert({ message: __("Device marked STALE and push token cleared."), indicator: "yellow" });
					frm.reload_doc();
				},
			});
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
