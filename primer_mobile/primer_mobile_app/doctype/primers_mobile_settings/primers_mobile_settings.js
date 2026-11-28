// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

frappe.ui.form.on("Primers Mobile Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Create default configuration"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.create_default_configuration",
				freeze: true,
				callback(r) {
					if (r.message && r.message.ok) {
						frappe.show_alert({
							message: __("Default features, notification categories, and 'All Employees' profile verified."),
							indicator: "green",
						});
						frm.reload_doc();
					}
				},
			});
		}, __("Actions"));

		frm.add_custom_button(__("Test Firebase"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.test_fcm_configuration",
				freeze: true,
				callback(r) {
					if (r.message) {
						frappe.msgprint({
							title: r.message.ok ? __("Success") : __("Configuration Error"),
							indicator: r.message.ok ? "green" : "red",
							message: r.message.message,
						});
					}
				},
			});
		}, __("Actions"));

		frm.add_custom_button(__("Force re-login for everyone"), function () {
			frappe.confirm(
				__("This will end every active mobile session immediately and require all employees to log in again. Continue?"),
				function () {
					frappe.call({
						method: "primer_mobile.api.v1.admin.force_relogin_all",
						freeze: true,
						callback(r) {
							if (r.message && r.message.ok) {
								frappe.show_alert({
									message: __("All sessions invalidated (Session Epoch: {0}).", [r.message.session_epoch]),
									indicator: "orange",
								});
								frm.reload_doc();
							}
						},
					});
				}
			);
		}, __("Actions"));
	},
});
