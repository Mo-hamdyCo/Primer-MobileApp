import os
import frappe


def run():
	os.chdir("/home/hamdy/frappe-bench/frappe-bench-v15/sites")
	frappe.init(site="site15")
	frappe.connect()

	print("--- Running Primer Mobile Verification ---")
	from primer_mobile.install import create_default_configuration, setup_custom_fields

	create_default_configuration()
	setup_custom_fields()
	frappe.db.commit()
	print("1. Seed & Custom Fields: SUCCESS")

	from primer_mobile.core.access import bootstrap as get_bootstrap

	bs = get_bootstrap("Administrator")
	print(f"2. Bootstrap access_granted: {bs.get('access_granted')}")
	print(f"   Profile: {bs.get('profile')}")
	print(f"   Menu items count: {len(bs.get('menu', []))}")

	from primer_mobile.core.auth import issue_session, rotate_refresh_session

	dev_id = "test_device_verify_001"
	s = issue_session("Administrator", dev_id, "ANDROID", 1, "Pixel 8")
	print(f"3. Issue Session: SUCCESS (access token length={len(s['access_token'])})")

	rotate_refresh_session(s["refresh_token"], dev_id)
	print("4. Rotate Refresh Session: SUCCESS")

	from primer_mobile.notifications.service import get_notification_prefs

	prefs = get_notification_prefs("Administrator")
	print(f"5. Notification Prefs: version={prefs['version']}, categories={len(prefs['categories'])}")
	print("--- ALL VERIFICATIONS PASSED ---")


if __name__ == "__main__":
	run()
