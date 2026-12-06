# PRIMERS MOBILE — Notifications Implementation Progress

- [x] A1: Event Catalog & Jinja Template Renderer (`primer_mobile/notifications/events.py`) — added 9 categories, all P0/P1/P2 events, and safe SandboxedEnvironment renderer with AR/EN fallbacks.
- [x] A2: DocTypes (`Mobile Notification Event`, `Mobile Announcement`, Settings/Notification/Category/Device updates) & Idempotent Seed Patch — created new DocTypes, bumped modified timestamps, added workspace link, and registered v1_7 seed patch.
- [x] A3: FCM Hardening (`fcm.py`, `dispatcher.py`, `purge.py`, `fcm_health`, Settings JS) — hybrid payloads, build_android_block, F1-F12 error table, 270d token prune, health block & buttons.
- [x] A4: Unified Emitter (`emitter.py`), Emitters (`handlers.py`, `scheduler.py`, `auth.py`, `admin.py`, `checkin.py`), and `hooks.py` — single `emit()` with dedup, 60s bridge suppression, 5/min throttle, cron/daily scheduler, and security triggers.
- [x] A5: Additive APIs (`notifications.list`, `notifications.mark_read`, `device.send_test_push`, bootstrap badges) & `docs/API_CONTRACT.md` — cursor pagination, inline test push 3/min, live unread badges in bootstrap, contract updated.
- [x] A6: Backend Tests (`test_unit_notifications.py`), Docs (`FCM_REVIEW.md`, `NOTIFICATIONS.md`, `BACKEND_RUN_STEPS.md`), Preflight & Git Commit — all 26 unit tests pass offline, preflight & docs complete.
- [x] B1: Flutter AndroidManifest meta-data, `ic_notification.xml`, `colors.xml` — configured `primers_default` channel, monochrome icon, accent color.
- [x] B2: Flutter Core Notification Engine (`push_payload.dart`, `notification_router.dart`, `notification_service.dart`, `main.dart`, `app.dart`) — startup init order, channels, banners, taps, token lifecycle.
- [x] B3: Flutter Inbox Screen Upgrade, Notification Detail Screen, Unread Badges — cursor pagination, filters, day headers, swipe read, live badges.
- [x] B4: Flutter OEM Guidance Card, Preferences Screen, Diagnostics Screen Upgrade — Xiaomi/OEM steps, 409-safe prefs, 8 diag rows, 3-stage test push.
- [x] B5: Flutter Localization (`flutter gen-l10n`) — verified bilingual AR/EN support cleanly.
- [x] B6: Flutter Pure Dart Unit Tests (`test/notifications_test.dart`) — 34/34 Flutter tests pass covering allowlist, 10m pending route, payload, throttle, dedupe.
- [x] B7: Flutter `flutter analyze`, `flutter test`, `flutter build apk --debug`, Git Commit — 0 analyzer issues, debug APK built cleanly.
