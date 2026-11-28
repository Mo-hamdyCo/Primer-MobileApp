# مرجع DocTypes لتطبيق Primers Mobile (`primer_mobile`)

يضم النظام بعد التبسيط (المرحلة 4) **13 DocType رئيسياً** + **4 جداول فرعية** (بالإضافة إلى `Mobile Doc Config` و`Mobile KPI` المؤجلين لشاشات الأعمال المستقبلية).

---

## 1. `Primers Mobile Settings` (Single) — إعدادات تطبيق الموبايل
المرجع العام لتشغيل التطبيق، الأمان، الجلسات، Firebase، والهوية.

| Field | Type | Purpose / الغرض | Filled By | Default | Example |
|---|---|---|---|---|---|
| `enabled` | Check | تفعيل أو إيقاف التطبيق بالكامل | Admin | `1` | `1` |
| `maintenance_mode` | Check | وضع الصيانة وإيقاف الطلبات مؤقتاً | Admin | `0` | `0` |
| `min_version_code` | Int | أقل إصدار مسموح لتشغيل التطبيق | Admin | `1` | `1` |
| `access_token_ttl_minutes` | Int | مدة صلاحية رمز الدخول المؤقت (دقائق) | Admin | `60` | `60` |
| `refresh_token_ttl_days` | Int | انتهاء الجلسة بالأيام (`0` = تبقى نشطة دائماً) | Admin | `0` | `0` |
| `max_active_devices_per_user` | Int | أقصى عدد أجهزة نشطة لكل موظف | Admin | `2` | `2` |
| `session_epoch` | Int | رقم دورة الجلسات (زيادته تنهي كل الجلسات) | System/Action | `1` | `1` |
| `firebase_project_id` / `app_id` / `api_key` / `sender_id` / `firebase_service_account` | Data / Password | بيانات ربط إشعارات Firebase FCM | Admin | — | — |
| `app_display_name` / `accent_color` | Data / Color | اسم التطبيق الظاهر ولونه الأساسي | Admin | `Primers Mobile` / `#00BFFF` | `#00BFFF` |
| `log_retention_days` | Int | أيام الاحتفاظ بسجلات المحاولات والإشعارات | Admin | `90` | `90` |

**أزرار الإدارة:** `Create default configuration` · `Test Firebase` · `Force re-login for everyone`.

---

## 2. `Mobile Access Profile` — ملف صلاحيات الموبايل
يجمع قواعد التعيين، الميزات المتاحة، صلاحيات الموارد البشرية، وإعدادات تسجيل الحضور في مكان واحد.

| Field | Type | Purpose / الغرض | Filled By | Default | Example |
|---|---|---|---|---|---|
| `profile_name` | Data | اسم الملف | Admin | — | `All Employees` |
| `enabled` | Check | تفعيل الملف | Admin | `1` | `1` |
| `priority` | Int | الأولوية عند تساوي وزن المطابقة (الأصغر يفوز) | Admin | `10` | `100` |
| `assignments` | Table (`Mobile Profile Assignment`) | من يحصل على هذا الملف (`Everyone`, `Employee`, `User`, `Branch`, `Department`, `Company`, `Designation`) | Admin | — | `Everyone` |
| `features` | Table MultiSelect (`Mobile Profile Feature`) | الميزات المفعّلة لأصحاب الملف | Admin | — | `checkin`, `leave` |
| `show_salary_amounts` / `allow_payslip_pdf` / `allow_leave_cancellation` | Check | صلاحيات عرض الراتب وPDF وإلغاء الإجازة | Admin | `1` | `1` |
| `checkin_mode` | Select | `GEOFENCE` / `ANYWHERE_WITH_GPS` / `ANYWHERE_WITH_REASON` | Admin | `GEOFENCE` | `GEOFENCE` |
| `locations` | Table MultiSelect (`Mobile Profile Location`) | المواقع المسموحة (فارغ = كل المواقع المفعّلة) | Admin | — | `HQ` |
| `require_selfie` / `require_reason` / `block_mock_location` / `allow_manual_log_type` | Check | ضوابط تسجيل الحضور | Admin | `0/0/1/0` | `0` |
| `max_gps_accuracy_meters` | Int | أقصى خطأ مسموح في دقة GPS بالمتر | Admin | `50` | `50` |
| `minimum_interval_minutes` | Int | الحد الأدنى بين محاولتين بالدقائق | Admin | `1` | `1` |

---

## 3. `Mobile Location` — موقع تسجيل الحضور
تحديد المواقع الجغرافية المسموحة بالخريطة التفاعلية.

| Field | Type | Purpose / الغرض | Filled By | Default | Example |
|---|---|---|---|---|---|
| `location_name` | Data | اسم الموقع | Admin | — | `المقر الرئيسي` |
| `enabled` | Check | تفعيل الموقع | Admin | `1` | `1` |
| `radius_meters` | Int | نصف قطر النطاق الجغرافي بالمتر | Admin | `100` | `150` |
| `location` | Geolocation | خريطة لوضع دبوس أو دائرة | Admin | — | GeoJSON Point |
| `latitude` / `longitude` | Float | خط العرض والطول (يُستخرجان تلقائياً من الخريطة) | Auto/Admin | — | `30.0444, 31.2357` |
| `coordinates_text` / `google_maps_url` | Data / URL | نص الإحداثيات ورابط فتح خرائط جوجل | System | — | `https://www.google.com/maps?q=...` |
| `valid_from` / `valid_to` | Date | فترة صلاحية الموقع اختيارياً | Admin | — | — |
| `company` / `branch` / `project` | Link | روابط اختيارية مطوية | Admin | — | — |

---

## 4. `Mobile Feature` — ميزات وقائمة التطبيق
كتالوج موحد للميزات وعناصر القائمة التي تظهر للموظف.

| Field | Type | Purpose / الغرض | Filled By | Default | Example |
|---|---|---|---|---|---|
| `feature_key` | Data | المفتاح الثابت في الـ API | System/Admin | — | `checkin` |
| `label_en` / `label_ar` | Data | الاسم الظاهر في التطبيق بالإنجليزية والعربية | Admin | — | `تسجيل الحضور` |
| `module_key` | Select | القسم (`hr`, `accounts`, `sales`, `purchase`, `stock`, `common`) | Admin | `hr` | `hr` |
| `release_state` | Select | `AVAILABLE` / `COMING_SOON` / `HIDDEN` | Admin | `COMING_SOON` | `AVAILABLE` |
| `always_allowed` | Check | إتاحة دائمة لجميع المستخدمين | Admin | `0` | `1` |
| `route_key` / `icon` / `sort_order` / `badge_source` | Data / Int / Select | توجيه الشاشة والأيقونة والترتيب والشارة | System/Admin | `10` | `hr_checkin` |

---

## 5. `Mobile Device` — أجهزة الموظفين والجلسات
سجل واحد لكل `(user, device_id)` يحمل حالة الجهاز وتوكنات الجلسة النشطة.

| Field | Type | Purpose / الغرض | Filled By | Default | Example |
|---|---|---|---|---|---|
| `user` / `device_id` / `device_name` | Link / Data | الموظف والمعرف الفريد وطراز الهاتف | System | — | `Xiaomi 14` |
| `enabled` | Check | إزالة العلامة تحظر الجهاز فوراً (`DEVICE_BLOCKED`) | Admin | `1` | `1` |
| `status` / `status_reason` | Select / Data | حالة الجلسة (`ACTIVE`, `SIGNED_OUT`, `REVOKED`) وسبب الإغلاق | System | `ACTIVE` | `DEVICE_LIMIT` |
| `last_seen_at` | Datetime | آخر اتصال نشط (يُحدّث بحد أقصى مرة/دقيقة) | System | — | — |

**أزرار الإدارة:** `Force Re-login` · `Block Device` / `Unblock Device` · `Send Test Push` + إجراء جماعي بالقائمة `Force re-login`.

---

## 6. `Mobile User Settings` وباقي السجلات
- **`Mobile User Settings`** (جدول فرعي `Mobile User Category Pref`): مستند واحد لكل مستخدم يخزن ساعات الهدوء واستثناءات التصنيفات فقط.
- **`Mobile Notification Category`**: تصنيفات الإشعارات (`approvals`, `leave_status`, `payroll`, ...).
- **`Mobile Approval Source`**: المستندات المفعّلة في شاشة الاعتمادات (`Leave Application`, ...).
- **السجلات التقنية (للقراءة فقط):** `Mobile Checkin Attempt` (كل محاولات الحضور المقبولة والمرفوضة)، `Mobile Push Log`، `Mobile Notification`، `Mobile Temporary Upload`، `Mobile Idempotency Record`.

---

## 7. `Mobile Doc Config` — شاشات وتقارير الموبايل (قراءة فقط)
تتيح للأدمن إظهار أو إخفاء أي مستند (`DocType`) أو تقرير (`Report`) في تطبيق الهاتف فوراً حسب صلاحيات كل مستخدم في Frappe.

| Field | Type | Purpose / الغرض | Filled By | Default | Example |
|---|---|---|---|---|---|
| `view_type` | Select | نوع العرض (`DocType` أو `Report`) | Admin | `DocType` | `DocType` |
| `target_doctype` | Link | المستند المستهدف (يظهر عند اختيار `DocType`) | Admin | — | `Sales Invoice` |
| `target_report` | Link | التقرير المستهدف (يظهر عند اختيار `Report`) | Admin | — | `Accounts Receivable` |
| `enabled` / `release_state` | Check / Select | تفعيل أو إخفاء الشاشة فوراً في الهاتف | Admin | `1` / `AVAILABLE` | `AVAILABLE` |
| `module_key` | Select | القسم الظاهر تحته (`sales`, `purchase`, `accounts`, `stock`, `hr`, `reports`, `other`) | Admin | `sales` | `sales` |
| `label_ar` / `label_en` | Data | الاسم الظاهر للموظف بالعربية والإنجليزية | Admin | Auto | `فواتير المبيعات` |
| `title_field` / `subtitle_field` / `status_field` / `amount_field` | Data | حقول البطاقة في القائمة (تُقترح تلقائياً) | Auto/Admin | `name` | `customer_name`, `grand_total` |
| `detail_fields` / `base_filters_json` / `max_rows` | Small Text / Int | تخصيص حقول التفاصيل أو فلاتر ثابتة أو حد الصفوف | Admin | `100` | `{"docstatus": 1}` |
