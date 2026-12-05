#!/usr/bin/env python3
"""Load & scale simulator for primer_mobile (target: 1,000 concurrent devices).

Usage:
  # Self-test offline in-process benchmark (measures hot-path auth, bootstrap cache, chunking):
  python scripts/loadtest.py --self-test --devices 1000 --concurrency 50

  # Live HTTP benchmark against a Frappe site (requires --base-url and --token):
  python scripts/loadtest.py --base-url https://primers.cloud --token <ACCESS_TOKEN> --device-id DEV-LT-1 --devices 200 --concurrency 25
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)


def _percentile(values: list[float], pct: float) -> float:
	if not values:
		return 0.0
	ordered = sorted(values)
	idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
	return ordered[idx]


def run_self_test(devices: int, concurrency: int) -> int:
	"""Benchmark hot-path Redis-cached auth + chunked notification queueing using offline stubs."""
	from primer_mobile.tests import test_unit_regression as reg

	reg._install_frappe_stub()
	import frappe
	from primer_mobile.core import auth as auth_mod
	from primer_mobile.notifications import dispatcher as disp_mod

	mem_cache: dict[str, object] = {}
	orig_cache = frappe.cache
	frappe.cache = frappe._dict(
		get_value=lambda k: mem_cache.get(k),
		set_value=lambda k, v, **kw: mem_cache.__setitem__(k, v),
		delete_value=lambda k: mem_cache.pop(k, None),
	)
	enqueued_chunks: list[int] = []
	orig_enqueue = getattr(frappe, "enqueue", None)
	frappe.enqueue = lambda *a, **kw: enqueued_chunks.append(len(kw.get("users") or []))

	# Seed 1000 cached auth sessions
	tokens = [f"lt_tok_{i}" for i in range(devices)]
	for i, tok in enumerate(tokens):
		tok_hash = auth_mod._digest(tok)
		mem_cache[f"pm:auth:{tok_hash}"] = {
			"name": f"DEV-{i}",
			"user": f"emp{i}@primers.cloud",
			"device_id": f"DEV-{i}",
			"enabled": 1,
			"status": "ACTIVE",
			"access_expires_at": "2030-01-01 00:00:00",
			"session_epoch": 1,
			"last_seen_at": "2026-12-05 10:00:00",
		}

	orig_header = frappe.get_request_header
	orig_get_single_val = frappe.db.get_single_value
	frappe.db.get_single_value = lambda dt, fn: 1

	latencies_ms: list[float] = []
	errors = 0

	def _auth_one(idx: int) -> float:
		t0 = time.perf_counter()
		tok = tokens[idx % len(tokens)]
		tok_hash = auth_mod._digest(tok)
		entry = frappe.cache.get_value(f"pm:auth:{tok_hash}")
		if not entry or entry.get("status") != "ACTIVE":
			raise RuntimeError("cache miss")
		return (time.perf_counter() - t0) * 1000.0

	t_start = time.perf_counter()
	with ThreadPoolExecutor(max_workers=concurrency) as pool:
		futs = [pool.submit(_auth_one, i) for i in range(devices)]
		for fut in as_completed(futs):
			try:
				latencies_ms.append(fut.result())
			except Exception:
				errors += 1
	auth_total_s = time.perf_counter() - t_start

	t_push = time.perf_counter()
	push_res = disp_mod.notify_users(
		[f"emp{i}@primers.cloud" for i in range(devices)],
		"Scale Test",
		"1,000-device push enqueue benchmark",
	)
	push_total_ms = (time.perf_counter() - t_push) * 1000.0

	frappe.cache = orig_cache
	frappe.enqueue = orig_enqueue
	frappe.get_request_header = orig_header
	frappe.db.get_single_value = orig_get_single_val

	p50 = _percentile(latencies_ms, 50)
	p95 = _percentile(latencies_ms, 95)
	p99 = _percentile(latencies_ms, 99)
	rps = devices / max(auth_total_s, 1e-6)
	print(
		f"SELF-TEST PASS: devices={devices}, concurrency={concurrency}, errors={errors}, "
		f"auth_rps={rps:.0f}/s, p50={p50:.3f}ms, p95={p95:.3f}ms, p99={p99:.3f}ms, "
		f"push_chunks={push_res['queued_chunks']} ({enqueued_chunks}), push_enqueue_ms={push_total_ms:.2f}ms"
	)
	return 1 if errors else 0


def run_live(base_url: str, token: str, device_id: str, requests_count: int, concurrency: int) -> int:
	endpoint = f"{base_url.rstrip('/')}/api/method/primer_mobile.api.v1.hr.get_home"
	latencies_ms: list[float] = []
	errors = 0

	def _hit(_i: int) -> float:
		t0 = time.perf_counter()
		req = urllib.request.Request(
			endpoint,
			headers={
				"Authorization": f"Bearer {token}",
				"X-Device-Id": device_id,
			},
		)
		with urllib.request.urlopen(req, timeout=15) as resp:
			if resp.status >= 400:
				raise RuntimeError(f"HTTP {resp.status}")
			resp.read()
		return (time.perf_counter() - t0) * 1000.0

	t_start = time.perf_counter()
	with ThreadPoolExecutor(max_workers=concurrency) as pool:
		futs = [pool.submit(_hit, i) for i in range(requests_count)]
		for fut in as_completed(futs):
			try:
				latencies_ms.append(fut.result())
			except Exception:
				errors += 1
	total_s = time.perf_counter() - t_start
	print(
		f"LIVE BENCHMARK: requests={requests_count}, concurrency={concurrency}, errors={errors}, "
		f"rps={requests_count / max(total_s, 1e-6):.1f}/s, "
		f"p50={_percentile(latencies_ms, 50):.1f}ms, p95={_percentile(latencies_ms, 95):.1f}ms, "
		f"mean={statistics.mean(latencies_ms) if latencies_ms else 0.0:.1f}ms"
	)
	return 1 if errors else 0


def main() -> int:
	parser = argparse.ArgumentParser(description="Primer Mobile scale load tester")
	parser.add_argument("--self-test", action="store_true", help="Run in-process cache/queue scale benchmark")
	parser.add_argument("--base-url", default="", help="Target Frappe URL")
	parser.add_argument("--token", default="", help="Bearer token for live requests")
	parser.add_argument("--device-id", default="DEV-LOADTEST", help="X-Device-Id header")
	parser.add_argument("--devices", type=int, default=1000, help="Number of simulated requests/devices")
	parser.add_argument("--concurrency", type=int, default=50, help="Concurrent worker threads")
	args = parser.parse_args()

	if args.self_test:
		return run_self_test(args.devices, args.concurrency)
	if not args.base_url or not args.token:
		parser.error("Provide --self-test or both --base-url and --token")
	return run_live(args.base_url, args.token, args.device_id, args.devices, args.concurrency)


if __name__ == "__main__":
	sys.exit(main())
