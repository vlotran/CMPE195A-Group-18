# monitor_api.py: records dashboard API response times during a period of "normal use"
# Simulates N dashboard users polling every 5 s (like useDashboardData), logs every request
# to CSV, then computes p50/p95/p99 per endpoint and saves a chart.
#
# Usage:  python monitor_api.py http://<pi-ip>:8000 --minutes 30 --users 3
#         (add --email / --password if the routes need login; Ctrl+C stops early and still saves)
import argparse, csv, time, threading, statistics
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
TARGET_MS = 200  # evaluation criterion: p95 < 200 ms

parser = argparse.ArgumentParser()
parser.add_argument("base", help="backend URL")
parser.add_argument("--minutes", type=float, default=30, help="how long to record")
parser.add_argument("--users", type=int, default=3, help="simulated dashboard users ('normal load')")
parser.add_argument("--interval", type=float, default=5, help="seconds between polls (dashboard uses 5)")
parser.add_argument("--email", help="dashboard account email (profile + alert routes need login)")
parser.add_argument("--password")
args = parser.parse_args()

stamp = f"{datetime.now():%Y%m%d_%H%M}"
raw_path, summary_path, chart_path = (f"api_monitor_raw_{stamp}.csv",
                                      f"api_monitor_summary_{stamp}.csv",
                                      f"api_monitor_{stamp}.png")
rows, lock, stop = [], threading.Lock(), threading.Event()
start_time = time.time()

raw_file = open(raw_path, "w", newline="")
raw = csv.writer(raw_file)
raw.writerow(["timestamp", "elapsed_s", "user", "endpoint", "status", "ms"])


def make_session():
    session = requests.Session()
    session.headers["ngrok-skip-browser-warning"] = "true"  # bypass ngrok's interstitial page
    if args.email:  # log in once; backend returns a token, sent as "Authorization: Bearer <token>"
        r = session.post(args.base + "/api/auth/login",
                         json={"email": args.email, "password": args.password}, timeout=10)
        if r.status_code != 200:
            raise SystemExit(f"Login failed ({r.status_code}): {r.text[:200]}")
        session.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return session


def simulated_user(uid):
    """One dashboard user: fetch every endpoint, wait until the next poll, repeat."""
    session = make_session()  # each simulated user gets its own logged-in session
    while not stop.is_set():
        cycle_start = time.time()
        for ep in ENDPOINTS:
            t0 = time.perf_counter()
            try:
                status = session.get(args.base + ep, timeout=5).status_code
            except requests.RequestException:
                status = 0  # timeout / connection error
            ms = (time.perf_counter() - t0) * 1000
            row = [datetime.now().isoformat(timespec="seconds"),
                   round(time.time() - start_time, 1), uid, ep, status, round(ms, 1)]
            with lock:  # threads share the CSV
                rows.append(row)
                raw.writerow(row)
                raw_file.flush()  # data is safe on disk even if the script crashes
        stop.wait(max(0, args.interval - (time.time() - cycle_start)))


make_session()  # check login once up front, so a bad password stops here (not silently in threads)
print(f"Recording {args.users} simulated users for {args.minutes} min -> {raw_path}  (Ctrl+C to stop early)")
threads = [threading.Thread(target=simulated_user, args=(i + 1,), daemon=True) for i in range(args.users)]
try:
    for t in threads:  # stagger start so users don't all hit at the same instant
        t.start()
        time.sleep(args.interval / args.users)
    end = start_time + args.minutes * 60
    while time.time() < end:
        time.sleep(10)
        print(f"  {int(time.time() - start_time)}s elapsed, {len(rows)} requests recorded")
except KeyboardInterrupt:
    print("Stopped early — saving what was recorded.")
stop.set()
for t in threads:
    t.join(timeout=10)
raw_file.close()

# ---- Summary: p50 / p95 / p99 per endpoint (successful requests only) ----
summary = []
for ep in ENDPOINTS:
    ok = [r[5] for r in rows if r[3] == ep and r[4] == 200]
    errors = sum(1 for r in rows if r[3] == ep and r[4] != 200)
    if len(ok) < 20:
        print(f"{ep}: only {len(ok)} successful samples (errors={errors}) — check path/login, skipped")
        continue
    q = statistics.quantiles(ok, n=100)  # q[49]=p50, q[94]=p95, q[98]=p99
    summary.append([ep, len(ok), errors, round(q[49], 1), round(q[94], 1), round(q[98], 1),
                    round(max(ok), 1), "PASS" if q[94] < TARGET_MS else "FAIL"])

with open(summary_path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["endpoint", "samples", "errors", "p50_ms", "p95_ms", "p99_ms", "max_ms", "result"])
    w.writerows(summary)

print(f"\n{'endpoint':35} {'n':>5} {'err':>4} {'p50':>7} {'p95':>7} {'p99':>7}")
for s in summary:
    print(f"{s[0]:35} {s[1]:5} {s[2]:4} {s[3]:7} {s[4]:7} {s[5]:7}  {s[7]}")

#  Chart: latency over time (top) + p95 per endpoint vs target (bottom) 
if summary:
    label = lambda ep: ep.replace("/api/", "").split("?")[0]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 8))
    for ep in [s[0] for s in summary]:
        pts = [(r[1] / 60, r[5]) for r in rows if r[3] == ep and r[4] == 200]
        ax1.scatter(*zip(*pts), s=6, alpha=0.6, label=label(ep))
    ax1.axhline(TARGET_MS, color="#ef4444", linestyle="--", label=f"Target {TARGET_MS} ms")
    ax1.set(xlabel="Minutes", ylabel="Response time (ms)",
            title=f"API response time — {args.users} simulated users, {args.interval:g}s polling")
    ax1.legend(fontsize=8, markerscale=2)

    names, p95 = [label(s[0]) for s in summary], [s[4] for s in summary]
    ax2.barh(names, p95, color="#3b82f6")
    ax2.axvline(TARGET_MS, color="#ef4444", linestyle="--")
    for i, v in enumerate(p95):
        ax2.text(v + 2, i, f"{v:.0f} ms", va="center")
    ax2.set(xlabel="p95 response time (ms)", title="p95 per endpoint vs target")
    fig.tight_layout()
    fig.savefig(chart_path, dpi=200)

print(f"\nSaved: {raw_path}, {summary_path}, {chart_path if summary else '(no chart)'}")