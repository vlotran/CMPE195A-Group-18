# bench_api.py: burst test of dashboard API response time (criterion: p95 < 200 ms)
# Sends N requests per endpoint with a few concurrent clients, then reports p50/p95/p99,
# saves a CSV summary and a bar chart of p95 vs the 200 ms target.
#
# Usage:  python bench_api.py http://<pi-ip>:8000 --requests 200 --concurrency 3
#         (add --email / --password if the routes need login)
import argparse, csv, time, statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import requests
import matplotlib
matplotlib.use("Agg")  # save PNG without needing a display (works on the Pi too)
import matplotlib.pyplot as plt

# Routes the real dashboard calls (from frontend/src/services/api.js + useDashboardData.js)
#   status / latest / active profile / 24 h chart history on page load,
#   latest every 5 s, unread alerts every 15 s
ENDPOINTS = [
    "/api/status",
    "/api/sensors/latest",
    "/api/configurations/active",                                   # needs login
    "/api/sensors/historical?sensor_type=bme280&hours=24&limit=3000",
    "/api/alerts/?limit=50&unread_only=true",                       # needs login
    "/api/dosing/",                                                 # needs login; Controls tab polls every 3 s
    "/api/actuators/",                                              # needs login; polled every 5 s
]
TARGET_MS = 200

parser = argparse.ArgumentParser()
parser.add_argument("base", help="backend URL, e.g. http://192.168.1.50:8000")
parser.add_argument("--requests", type=int, default=200, help="requests per endpoint")
parser.add_argument("--concurrency", type=int, default=3, help="simultaneous clients ('normal load')")
parser.add_argument("--email", help="dashboard account email (profile + alert routes need login)")
parser.add_argument("--password")
args = parser.parse_args()

stamp = f"{datetime.now():%Y%m%d_%H%M}"
summary_path, chart_path = f"api_bench_summary_{stamp}.csv", f"api_bench_{stamp}.png"

session = requests.Session()
session.headers["ngrok-skip-browser-warning"] = "true"  # bypass ngrok's interstitial page
if args.email:  # log in once; backend returns a token, sent as "Authorization: Bearer <token>"
    r = session.post(args.base + "/api/auth/login",
                     json={"email": args.email, "password": args.password}, timeout=10)
    if r.status_code != 200:
        raise SystemExit(f"Login failed ({r.status_code}): {r.text[:200]}")
    session.headers["Authorization"] = f"Bearer {r.json()['token']}"


def timed_get(path):
    """Return (milliseconds, status) for one GET; status 0 = timeout/connection error."""
    start = time.perf_counter()
    try:
        status = session.get(args.base + path, timeout=5).status_code
    except requests.RequestException:
        status = 0
    return (time.perf_counter() - start) * 1000, status


summary = []
print(f"Burst test: {args.requests} requests/endpoint, {args.concurrency} concurrent clients\n")
for ep in ENDPOINTS:
    for _ in range(10):  # warm-up requests (not counted): caches, DB connections
        timed_get(ep)
    with ThreadPoolExecutor(args.concurrency) as pool:
        results = list(pool.map(lambda _: timed_get(ep), range(args.requests)))
    ok = [ms for ms, code in results if code == 200]
    errors = len(results) - len(ok)
    if len(ok) < 20:
        print(f"{ep}: only {len(ok)} successful responses (errors={errors}) — check path/login, skipped")
        continue
    q = statistics.quantiles(ok, n=100)  # q[49]=p50, q[94]=p95, q[98]=p99
    result = "PASS" if q[94] < TARGET_MS else "FAIL"
    summary.append([ep, len(ok), errors, round(q[49], 1), round(q[94], 1), round(q[98], 1),
                    round(max(ok), 1), result])
    print(f"{ep:35} p50={q[49]:6.1f}  p95={q[94]:6.1f}  p99={q[98]:6.1f} ms  errors={errors}  {result}")

with open(summary_path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["endpoint", "samples", "errors", "p50_ms", "p95_ms", "p99_ms", "max_ms", "result"])
    w.writerows(summary)

#  Chart: p95 per endpoint vs the 200 ms target 
if summary:
    names = [s[0].replace("/api/", "").split("?")[0] for s in summary]
    p95 = [s[4] for s in summary]
    plt.figure(figsize=(9, 4))
    plt.barh(names, p95, color="#3b82f6")
    plt.axvline(TARGET_MS, color="#ef4444", linestyle="--", label=f"Target: {TARGET_MS} ms")
    for i, v in enumerate(p95):
        plt.text(v + 2, i, f"{v:.0f} ms", va="center")
    plt.xlabel("p95 response time (ms)")
    plt.title(f"Burst test  {args.requests} requests/endpoint, {args.concurrency} concurrent clients")
    plt.legend()
    plt.tight_layout()
    plt.savefig(chart_path, dpi=200)

print(f"\nSaved: {summary_path}, {chart_path if summary else '(no chart)'}")