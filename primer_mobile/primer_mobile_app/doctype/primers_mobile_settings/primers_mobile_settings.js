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
						const label = c.title || c.name || "";
						const note = c.fix || c.message || c.detail || "";
						return `<tr><td><b>${frappe.utils.escape_html(label)}</b></td><td><span class="indicator-pill ${color}">${c.status}</span></td><td>${frappe.utils.escape_html(note)}</td></tr>`;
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

		render_fcm_health(frm);

		frm.add_custom_button(__("Import Service Account JSON"), function () {
			import_service_account_json(frm);
		}, __("Notifications"));

		frm.add_custom_button(__("Validate configuration"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.fcm_test",
				args: { validate_only: 1 },
				freeze: true,
				callback(r) {
					if (r.message) {
						frappe.msgprint({
							title: r.message.ok ? __("FCM Configuration Valid") : __("Configuration Error"),
							indicator: r.message.ok ? "green" : "red",
							message: frappe.utils.escape_html(r.message.message || ""),
						});
						render_fcm_health(frm);
					}
				},
			});
		}, __("Notifications"));

		frm.add_custom_button(__("Send test to my devices"), function () {
			frappe.call({
				method: "primer_mobile.api.v1.admin.fcm_test",
				args: { user: frappe.session.user, validate_only: 0 },
				freeze: true,
				callback(r) {
					if (r.message) {
						frappe.msgprint({
							title: r.message.ok ? __("Test Push Dispatched") : __("Test Push Failed"),
							indicator: r.message.ok ? "green" : "orange",
							message: frappe.utils.escape_html(r.message.message || ""),
						});
						render_fcm_health(frm);
					}
				},
			});
		}, __("Notifications"));

		frm.add_custom_button(__("Send test push (select user)"), function () {
			frappe.prompt(
				[{ fieldname: "user", fieldtype: "Link", options: "User", label: __("User"), default: frappe.session.user }],
				function (values) {
					frappe.call({
						method: "primer_mobile.api.v1.admin.fcm_test",
						args: { user: values.user, validate_only: 0 },
						freeze: true,
						callback(r) {
							if (r.message) {
								frappe.msgprint(r.message.message);
								render_fcm_health(frm);
							}
						},
					});
				},
				__("Send Test Push")
			);
		}, __("Notifications"));
	},

	firebase_google_services_file(frm) {
		const file_url = (frm.doc.firebase_google_services_file || "").trim();
		if (!file_url) return;

		frappe.call({
			method: "primer_mobile.api.v1.admin.parse_google_services_file",
			args: { file_url },
			freeze: true,
			freeze_message: __("Reading google-services.json..."),
			callback(r) {
				const data = r.message;
				if (!data || !data.ok) return;

				frm.set_value("firebase_project_id", data.firebase_project_id || "");
				frm.set_value("firebase_app_id", data.firebase_app_id || "");
				frm.set_value("firebase_sender_id", data.firebase_sender_id || "");
				frm.set_value("firebase_api_key", data.firebase_api_key || "");

				const pkgLabel = data.package_name ? ` (${data.package_name})` : "";
				frappe.show_alert({
					message: __(
						"Firebase settings filled from google-services.json: Project {0}{1}. Click Save to apply.",
						[data.firebase_project_id, pkgLabel]
					),
					indicator: "green",
				});

				if (data.package_name && data.package_name !== "com.primers.hr") {
					frappe.msgprint({
						title: __("Package Name Notice"),
						indicator: "orange",
						message: __(
							"Auto-filled Firebase settings for Android package <b>{0}</b>. Make sure this matches the mobile app package (<b>com.primers.hr</b>).",
							[frappe.utils.escape_html(data.package_name)]
						),
					});
				}
			},
		});
	},
});

function import_service_account_json(frm) {
	const input = document.createElement("input");
	input.type = "file";
	input.accept = ".json,application/json";
	input.onchange = function () {
		const file = input.files && input.files[0];
		if (!file) return;
		if (file.size > 512 * 1024) {
			frappe.msgprint({
				title: __("File Too Large"),
				indicator: "red",
				message: __("Service Account JSON file exceeds 512 KB limit."),
			});
			return;
		}
		const reader = new FileReader();
		reader.onload = function (ev) {
			let parsed;
			try {
				const text = String(ev.target.result || "").replace(/^\uFEFF/, "");
				parsed = JSON.parse(text);
			} catch (e) {
				frappe.msgprint({
					title: __("Invalid JSON"),
					indicator: "red",
					message: __("Selected file is not valid JSON."),
				});
				return;
			}
			if (parsed && parsed.project_info && Array.isArray(parsed.client)) {
				frappe.msgprint({
					title: __("Wrong File"),
					indicator: "orange",
					message: __(
						"This is a google-services.json file. Please attach it in the 'Google Services JSON (google-services.json)' field instead."
					),
				});
				return;
			}
			const required = ["type", "project_id", "private_key", "client_email"];
			const missing = required.filter((k) => !parsed || !parsed[k]);
			if (missing.length || parsed.type !== "service_account") {
				frappe.msgprint({
					title: __("Invalid Service Account JSON"),
					indicator: "red",
					message: __(
						"File must be a Firebase Service Account JSON (type = service_account) containing: {0}.",
						[required.join(", ")]
					),
				});
				return;
			}
			frm.set_value("firebase_service_account", JSON.stringify(parsed));
			if (!frm.doc.firebase_project_id && parsed.project_id) {
				frm.set_value("firebase_project_id", String(parsed.project_id).trim());
			}
			frappe.show_alert({
				message: __(
					"Firebase Service Account loaded ({0}). Click Save to store it encrypted.",
					[parsed.client_email]
				),
				indicator: "green",
			});
			if (
				frm.doc.firebase_project_id &&
				parsed.project_id &&
				frm.doc.firebase_project_id.trim() !== String(parsed.project_id).trim()
			) {
				frappe.msgprint({
					title: __("Project ID Mismatch"),
					indicator: "orange",
					message: __(
						"Service Account project_id (<b>{0}</b>) does not match Firebase Project ID (<b>{1}</b>). Both must come from the same Firebase project.",
						[
							frappe.utils.escape_html(String(parsed.project_id)),
							frappe.utils.escape_html(frm.doc.firebase_project_id),
						]
					),
				});
			}
		};
		reader.readAsText(file);
	};
	input.click();
}

function render_fcm_health(frm) {
	const field = frm.fields_dict.fcm_health_html;
	if (!field) return;
	frappe.call({
		method: "primer_mobile.api.v1.admin.fcm_health",
		callback(r) {
			const h = r.message;
			if (!h) return;
			const pill = h.ok
				? `<span class="indicator-pill green">${__("Healthy")}</span>`
				: `<span class="indicator-pill orange">${__("Attention Needed")}</span>`;
			const blockedHtml = h.config_blocked
				? `<div class="text-danger" style="margin-top:4px;"><b>Blocked:</b> ${frappe.utils.escape_html(h.config_blocked.code || "")} — ${frappe.utils.escape_html(h.config_blocked.message || "")}</div>`
				: "";
			const html = `
				<div class="well well-sm" style="margin:4px 0;padding:10px 14px;">
					<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
						<strong>${__("FCM Health Status")}</strong> ${pill}
					</div>
					<div class="row text-muted" style="font-size:12px;">
						<div class="col-sm-4"><b>${__("24h Sent")}:</b> ${h.sent_24h || 0} &nbsp;|&nbsp; <b>${__("Failed")}:</b> ${h.failed_24h || 0}</div>
						<div class="col-sm-4"><b>${__("Last Success")}:</b> ${frappe.utils.escape_html(h.last_success_at || "—")}</div>
						<div class="col-sm-4"><b>${__("Last Error")}:</b> ${frappe.utils.escape_html(h.last_error_code ? `${h.last_error_code} (${h.last_error_at || ""})` : "—")}</div>
					</div>
					${blockedHtml}
				</div>`;
			field.$wrapper.html(html);
		},
	});
}
