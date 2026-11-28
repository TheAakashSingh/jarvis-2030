#!/usr/bin/env python3
"""Small HTTP load test with percentile and error budget checks.

  load_test.py http://127.0.0.1:8000 --token $JARVIS_API_TOKEN --clients 16 --requests 400
Exits non-zero on any 5xx/transport error or when p95 exceeds --p95-ms (default 500).
"""
import argparse
import statistics
import sys
import threading
import time

import httpx

PATHS = ["/health", "/v1/tasks?limit=5", "/v1/settings", "/metrics"]


def worker(base, token, count, latencies, errors):
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=base, headers=headers, timeout=10) as client:
        for index in range(count):
            started = time.perf_counter()
            try:
                status = client.get(PATHS[index % len(PATHS)]).status_code
            except httpx.HTTPError:
                errors.append("transport")
                continue
            latencies.append(time.perf_counter() - started)
            if status >= 500:
                errors.append(str(status))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("--token", required=True)
    parser.add_argument("--clients", type=int, default=16)
    parser.add_argument("--requests", type=int, default=400, help="total requests")
    parser.add_argument("--p95-ms", type=float, default=500)
    args = parser.parse_args(argv)
    latencies: list[float] = []
    errors: list[str] = []
    per_client = max(1, args.requests // args.clients)
    threads = [threading.Thread(target=worker, args=(args.base_url, args.token, per_client,
                                                     latencies, errors))
               for _ in range(args.clients)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.perf_counter() - started
    ordered = sorted(latencies)
    p95 = ordered[int(len(ordered) * 0.95) - 1] * 1000 if ordered else float("inf")
    print(f"requests={len(latencies)} errors={len(errors)} rps={len(latencies) / elapsed:.0f} "
          f"p50={statistics.median(ordered) * 1000:.1f}ms p95={p95:.1f}ms "
          f"max={ordered[-1] * 1000:.1f}ms" if ordered else "no successful requests")
    return 0 if not errors and p95 <= args.p95_ms else 1


if __name__ == "__main__":
    sys.exit(main())
