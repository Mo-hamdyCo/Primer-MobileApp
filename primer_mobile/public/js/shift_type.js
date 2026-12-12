// Client script extension for Shift Type: "Copy Rules From..."

frappe.ui.form.on("Shift Type", {
	refresh(frm) {
		if (!frm.doc.__islocal) {
			frm.add_custom_button(__("Copy Rules From..."), function () {
				frappe.prompt(
					[
						{
							fieldname: "source_shift",
							fieldtype: "Link",
							options: "Shift Type",
							label: __("Source Shift Type"),
							reqd: 1,
							get_query() {
								return { filters: { name: ["!=", frm.doc.name] } };
							},
						},
					],
					function (values) {
						if (!values.source_shift) return;
						frappe.confirm(
							__("Replace current deduction rules with rules from {0}?", [values.source_shift]),
							function () {
								frappe.call({
									method: "frappe.client.get",
									args: { doctype: "Shift Type", name: values.source_shift },
									freeze: true,
									callback(r) {
										const src = r.message;
										if (!src) return;
										frm.set_value("enable_deduction_rules", src.enable_deduction_rules ? 1 : 0);
										frm.set_value("reset_period", src.reset_period || "Monthly");
										frm.clear_table("deduction_rules");
										(src.deduction_rules || []).forEach((row) => {
											const child = frm.add_child("deduction_rules");
											child.rule_type = row.rule_type;
											child.from_min = row.from_min;
											child.to_min = row.to_min;
											child.deduct_percent = row.deduct_percent;
											child.frequency = row.frequency;
											child.free_times = row.free_times;
										});
										frm.refresh_field("deduction_rules");
										frappe.show_alert({
											message: __("Copied {0} rule(s) from {1}. Save to apply.", [(src.deduction_rules || []).length, values.source_shift]),
											indicator: "green",
										});
									},
								});
							}
						);
					},
					__("Copy Deduction Rules")
				);
			}, __("Attendance Deduction"));
		}
	},
});
