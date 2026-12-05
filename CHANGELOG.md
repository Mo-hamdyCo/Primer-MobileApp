# Changelog — Primers Mobile v3 Upgrade

## v3.0.0 (Phases 1–9)
- **Simplified Admin UX:** Tabbed `Primers Mobile Settings` (8 HTML-guided tabs), checkbox + table selectors on `Mobile Access Profile`, unified `Mobile Log` with 5,000-row batched retention, and read-only deprecation of legacy log DocTypes via idempotent `v1_2_simplify_v3`.
- **High-Concurrency Backend:** Redis hot-path bearer auth (`pm:auth:*`), bootstrap/home caching, pooled FCM HTTP v1 with 50m OAuth2 caching, 200-user `mobile_push` chunked queue with concurrent HTTP delivery, `admin.get_health`, rate limiters, and `scripts/loadtest.py`.
- **Easier Server Linking:** Additive `canonical_url`/`company_name`/`logo_url` on `public.handshake`, QR scanner (`mobile_scanner`), `primersmobile://connect` deep links, smart `UrlNormalizer`, recent servers history, and 4-step diagnosis.
- **Locations & OpenStreetMap:** `Mobile Location` eligibility (`All`/`Branch`/`Department`/`Specific employees`), 500m default radius (`50..5000`), and `pm_geolocation`/`pm_maps_link` OSM links on `Employee Checkin` (`v1_3_locations_v3`).
- **Dynamic Views & Security:** Extended `Mobile Doc Config` (`Number Card`, slots, `Mobile Doc Field`, `Mobile Report Filter`, Approvals tab), sensitive-field blacklist validation, 200-row & 10s `REPORT_TOO_HEAVY` guard, and permission-checked `modules.get_pdf`.
- **Flutter UI/UX & Field Missions:** Light/Dark/System theme toggle, `lib/ui/` Bento components, Material 3 `NavigationBar`, `<=1280px` compressed image uploads, and full `Mobile Mission` workflow (`v1_4_missions_v3`, outdoor geofence bypass, `Expense Claim` integration, Flutter `/missions` screens).
