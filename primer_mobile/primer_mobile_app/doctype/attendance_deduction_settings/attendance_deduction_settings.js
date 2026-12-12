// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

frappe.ui.form.on("Attendance Deduction Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Run Setup Check"), function () {
			frappe.call({
				method: "primer_mobile.hr.deductions.run_setup_check",
				freeze: true,
				callback(r) {
					if (!r.message) return;
					const rows = (r.message.checks || [])
						.map((c) => {
							const color = c.status === "OK" ? "green" : c.status === "WARNING" ? "orange" : "red";
							const note = [c.message_en, c.message_ar, c.recommended ? `Recommended: ${c.recommended}` : ""].filter(Boolean).join("<br>");
							return `<tr>
								<td><b>${frappe.utils.escape_html(c.category || "")}</b><br><small>${frappe.utils.escape_html(c.item || "")}</small></td>
								<td><span class="indicator-pill ${color}">${frappe.utils.escape_html(c.status)}</span></td>
								<td>${note}</td>
							</tr>`;
						})
						.join("");
					frappe.msgprint({
						title: __("Attendance Deduction Setup Check"),
						message: `<table class="table table-bordered table-sm"><thead><tr><th>Item</th><th>Status</th><th>Details / Recommended</th></tr></thead><tbody>${rows}</tbody></table>`,
						wide: true,
					});
				},
			});
		}).addClass("btn-primary");
	},
});
