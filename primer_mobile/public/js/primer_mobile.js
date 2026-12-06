/* Primers Mobile Desk Enhancements: safe route redirects & friendly Arabic List View guides */
(function () {
	const PLURAL_ROUTE_REDIRECTS = {
		"mobile-logs": "mobile-log",
		"mobile-missions": "mobile-mission",
		"mobile-mission-types": "mobile-mission-type",
		"mobile-locations": "mobile-location",
		"mobile-devices": "mobile-device",
		"mobile-doc-configs": "mobile-doc-config",
		"mobile-access-profiles": "mobile-access-profile",
		"mobile-features": "mobile-feature",
		"mobile-notifications": "mobile-notification",
		"mobile-notification-categories": "mobile-notification-category",
		"mobile-approval-sources": "mobile-approval-source",
		"mobile-checkin-attempts": "mobile-checkin-attempt",
		"mobile-push-logs": "mobile-push-log",
		"mobile-user-settings": "mobile-user-settings",
	};

	frappe.provide("frappe.re_route");
	Object.keys(PLURAL_ROUTE_REDIRECTS).forEach((src) => {
		if (!frappe.re_route[src]) {
			frappe.re_route[src] = PLURAL_ROUTE_REDIRECTS[src];
		}
	});

	const LIST_GUIDES_AR = {
		"Mobile Access Profile": "ملفات الصلاحيات التي تحدد من يدخل تطبيق الهاتف، والميزات المتاحة له، وقواعد تسجيل الحضور.",
		"Mobile Location": "مواقع العمل الجغرافية ونطاقات الحضور (Geofence) المسموح للموظفين البصمة بداخلها.",
		"Mobile Doc Config": "تعريف المستندات والتقارير وبطاقات الأرقام التي تظهر داخل تطبيق الهاتف للقراءة فقط.",
		"Mobile Mission": "إدارة المأموريات الميدانية (المعينة من الإدارة أو المطلوبة من الموظف) ومتابعة نقاط الزيارة والمصاريف والاعتماد.",
		"Mobile Mission Type": "أنواع المأموريات المتكررة وإعدادات البصمة الخارجية واشتراط الصور.",
		"Mobile Device": "سجل الأجهزة المرتبطة بحسابات الموظفين لمتابعة الجلسات النشطة أو إيقاف/حظر أي جهاز.",
		"Mobile Log": "السجل الموحد لمحاولات تسجيل الحضور وإرسال الإشعارات وأحداث الربط لتتبع أي مشكلة بسهولة.",
		"Mobile Notification": "سجل الإشعارات المرسلة إلى هواتف الموظفين وحالة قراءتها.",
		"Mobile Notification Category": "فئات الإشعارات المفعلة في التطبيق وأولوياتها وساعات الهدوء.",
		"Mobile Approval Source": "المستندات المفعلة في شاشة الموافقات للمديرين على الهاتف.",
		"Mobile User Settings": "تفضيلات الإشعارات وساعات الهدوء المخصصة لكل مستخدم.",
		"Mobile Feature": "دليل الميزات الرئيسية لتطبيق الهاتف وحالة إطلاق كل ميزة.",
		"Mobile Checkin Attempt": "سجل تاريخي قديم لمحاولات البصمة (للقراءة فقط — السجلات الجديدة تُحفظ في Mobile Log).",
		"Mobile Push Log": "سجل تاريخي قديم لإرسال الإشعارات (للقراءة فقط — السجلات الجديدة تُحفظ في Mobile Log).",
	};

	Object.keys(LIST_GUIDES_AR).forEach((doctype) => {
		const existing = frappe.listview_settings[doctype] || {};
		const prevOnload = existing.onload;
		existing.onload = function (listview) {
			if (typeof prevOnload === "function") {
				prevOnload.call(this, listview);
			}
			if (listview && listview.$frappe_list && !listview.$pm_guide_added) {
				listview.$pm_guide_added = true;
				const banner = $(`
					<div class="alert alert-info pm-doctype-guide" dir="rtl"
						style="margin:10px 15px 4px;padding:10px 14px;border-radius:8px;text-align:right;font-size:13px;">
						<b>دور المستند:</b> ${frappe.utils.escape_html(LIST_GUIDES_AR[doctype])}
					</div>
				`);
				banner.insertBefore(listview.$frappe_list);
			}
		};
		frappe.listview_settings[doctype] = existing;
	});
})();
