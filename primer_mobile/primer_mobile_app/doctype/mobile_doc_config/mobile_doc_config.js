// Copyright (c) 2026, Mohamed Hamdy and contributors
// For license information, please see license.txt

frappe.ui.form.on("Mobile Doc Config", {
	target_doctype(frm) {
		const dt = frm.doc.target_doctype;
		if (!dt) return;

		if (frm.is_new() && !frm.doc.config_key) {
			frm.set_value("config_key", dt.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, ""));
		}
		if (!frm.doc.label_en) {
			frm.set_value("label_en", dt);
		}
		if (!frm.doc.label_ar) {
			frm.set_value("label_ar", __(dt) || dt);
		}

		frappe.model.with_doctype(dt, () => {
			const meta = frappe.get_meta(dt);
			if (!meta) return;
			const fields = (meta.fields || []).map((f) => f.fieldname);

			if (!frm.doc.title_field || frm.doc.title_field === "name") {
				frm.set_value("title_field", meta.title_field || "name");
			}
			if (!frm.doc.status_field && fields.includes("status")) {
				frm.set_value("status_field", "status");
			}
			if (!frm.doc.subtitle_field) {
				const preferredSub = ["customer_name", "supplier_name", "employee_name", "party_name", "posting_date", "transaction_date"];
				const found = preferredSub.find((f) => fields.includes(f));
				if (found) frm.set_value("subtitle_field", found);
			}
			if (!frm.doc.amount_field) {
				const preferredAmt = ["grand_total", "rounded_total", "total_amount", "total", "paid_amount"];
				const foundAmt = preferredAmt.find((f) => fields.includes(f));
				if (foundAmt) frm.set_value("amount_field", foundAmt);
			}
		});
	},

	target_report(frm) {
		const rep = frm.doc.target_report;
		if (!rep) return;

		if (frm.is_new() && !frm.doc.config_key) {
			frm.set_value("config_key", rep.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, ""));
		}
		if (!frm.doc.label_en) {
			frm.set_value("label_en", rep);
		}
		if (!frm.doc.label_ar) {
			frm.set_value("label_ar", __(rep) || rep);
		}
		if (frm.doc.icon === "description") {
			frm.set_value("icon", "bar_chart");
		}
		if (frm.is_new() && frm.doc.module_key === "sales") {
			frm.set_value("module_key", "reports");
		}
	},
});
