# دليل الإعداد السريع للمشرف — Primers Mobile

اتبع هذه الخطوات الخمس البسيطة لتشغيل التطبيق لأي عميل جديد في دقائق:

---

## 1. تشغيل الإعدادات الافتراضية
1. افتح مساحة عمل **Primers Mobile** ثم ادخل إلى **Primers Mobile Settings**.
2. فعّل خيار **Enabled**.
3. من قائمة **Actions** بالأعلى، اضغط **Create default configuration**.
   > يقوم هذا الزر تلقائياً بإنشاء كل الميزات، وتصنيفات الإشعارات، وملف الصلاحيات الجاهز **`All Employees`**.

---

## 2. ربط إشعارات Firebase (اختياري للإشعارات الفورية)
1. داخل **Primers Mobile Settings ← Push Notifications (Firebase)**:
   - أدخل `Firebase Project ID`, `App ID`, `Sender ID`, `API Key`.
   - الصق محتوى ملف **Firebase Service Account JSON** (يُحفظ مشفراً).
2. احفظ المستند، ثم من **Actions** اضغط **Test Firebase** للتأكد من نجاح الاتصال.

---

## 3. إضافة موقع الشركة على الخريطة
1. افتح **Mobile Location ← New**.
2. اكتب **Location Name** (مثلاً: المقر الرئيسي) وحدد **Radius (Meters)** (مثلاً `150`).
3. في قسم **Map & Geolocation** ضع دبوساً على موقع الشركة؛ سيتم ملء الإحداثيات ورابط خرائط جوجل تلقائياً.
4. احفظ المستند (وتأكد من الضغط على **Actions ← Open in Google Maps** للمعاينة).

---

## 4. مراجعة ملف الصلاحيات `All Employees`
1. افتح **Mobile Access Profile ← All Employees**.
2. تأكد أن جدول **Who Gets This Profile** يحتوي على صف `Everyone`.
3. في قسم **Attendance & Check-in**:
   - اختر وضع الحضور (`GEOFENCE` للمواقع المحددة، أو `ANYWHERE_WITH_GPS` للمناديب).
   - اترك **Allowed Locations** فارغاً للسماح بكل المواقع المفعّلة، أو اختر مواقع معينة.

---

## 5. التجربة من الهاتف
1. افتح تطبيق **Primers Mobile** على الهاتف وأدخل رابط السيرفر (مثل `https://primers.cloud`).
2. سجّل الدخول بحساب موظف نشط (`Employee` مربوط بحساب `User`).
3. جرّب تسجيل الحضور من داخل الموقع وخارجه، وتابع تفاصيل كل محاولة في **Check-in Attempts Log**.

---

## 6. إظهار أي مستند أو تقرير في الهاتف (للقراءة فقط)
لإظهار شاشة مثل **فواتير المبيعات (`Sales Invoice`)** أو أي تقرير في الهاتف بناءً على صلاحيات المستخدم:
1. افتح **Primers Mobile ← Mobile Doc Config ← New**.
2. اختر **View Type** (`DocType` لمستند أو `Report` لتقرير).
3. اختر **Target DocType** (مثل `Sales Invoice`) أو **Target Report** — سيتم ملء الاسم والمفاتيح وحقول العرض تلقائياً.
4. تأكد أن **Enabled = 1** و **Release State = AVAILABLE** واحفظ.
   > سيظهر تلقائياً للموظفين المصرح لهم بقراءته فقط في شاشة الهاتف مع منع أي تعديل أو إنشاء.
