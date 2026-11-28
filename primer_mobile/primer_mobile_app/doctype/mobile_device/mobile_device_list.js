frappe.listview_settings["Mobile Device"] = {
	onload(listview) {
		listview.page.add_action_item(__("Force re-login"), function () {
			const selected = listview.get_checked_items(true);
			if (!selected.length) {
				frappe.msgprint(__("Please select at least one device."));
				return;
			}
			frappe.confirm(
				__("Force re-login for {0} selected device(s)?", [selected.length]),
				function () {
					frappe.call({
						method: "primer_mobile.api.v1.admin.force_relogin",
						args: { device: JSON.stringify(selected) },
						freeze: true,
						callback(r) {
							if (r.message) {
								frappe.show_alert({
									message: __("Revoked {0} device session(s).", [r.message.revoked_count]),
									indicator: "orange",
								});
								listview.refresh();
							}
						},
					});
				}
			);
		});
	},
};
