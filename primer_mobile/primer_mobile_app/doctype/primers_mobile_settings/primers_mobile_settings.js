// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

frappe.ui.form.on("Primers Mobile Settings", {
	refresh(frm) {
		const origin = window.location.origin;
		if (!frm.doc.server_url_display) {
			frm.set_value("server_url_display", origin);
			frm.set_value("deep_link_display", "primersmobile://connect?server=" + origin);
		}

		frm.add_custom_button(__("Copy Server URL"), function () {
			const url = frm.doc.server_url_display || window.location.origin;
			frappe.utils.copy_to_clipboard(url);
			frappe.show_alert({ message: __("Server URL copied: {0}", [url]), indicator: "green" });
		}, __("Connection"));

		frm.add_custom_button(__("Health Check"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.get_health",
				freeze: true,
				callback(r) {
					if (!r.message) return;
					const rows = (r.message.checks || []).map((c) => {
						const color = c.status === "OK" ? "green" : c.status === "WARNING" ? "orange" : "red";
						return `<tr><td><b>${frappe.utils.escape_html(c.name)}</b></td><td><span class="indicator-pill ${color}">${c.status}</span></td><td>${frappe.utils.escape_html(c.fix || c.detail || "")}</td></tr>`;
					}).join("");
					frappe.msgprint({
						title: __("Mobile Health Check"),
						message: `<table class="table table-bordered table-sm"><thead><tr><th>Check</th><th>Status</th><th>Note / Fix</th></tr></thead><tbody>${rows}</tbody></table>`,
						wide: true,
					});
				},
			});
		}, __("Connection"));

		frm.add_custom_button(__("Force re-login (all devices)"), function () {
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
		}, __("Connection"));

		frm.add_custom_button(__("Preview bootstrap for a user"), function () {
			frappe.prompt(
				[{ fieldname: "user", fieldtype: "Link", options: "User", label: __("User"), reqd: 1 }],
				function (values) {
					frappe.call({
						method: "primer_mobile.api.v1.admin.preview_bootstrap",
						args: { user: values.user },
						freeze: true,
						callback(r) {
							frappe.msgprint({
								title: __("Bootstrap Preview: {0}", [values.user]),
								message: `<pre style="max-height:380px;overflow:auto;">${frappe.utils.escape_html(JSON.stringify(r.message, null, 2))}</pre>`,
								wide: true,
							});
						},
					});
				},
				__("Preview Bootstrap")
			);
		}, __("Actions"));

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

		frm.add_custom_button(__("Validate FCM"), function () {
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
		}, __("Notifications"));

		frm.add_custom_button(__("Send test push"), function () {
			frappe.prompt(
				[{ fieldname: "user", fieldtype: "Link", options: "User", label: __("User"), default: frappe.session.user }],
				function (values) {
					frappe.call({
						method: "primer_mobile.api.v1.admin.send_test_push",
						args: { user: values.user },
						freeze: true,
						callback(r) {
							if (r.message) {
								frappe.msgprint(r.message.message);
							}
						},
					});
				},
				__("Send Test Push")
			);
		}, __("Notifications"));
	},
});
