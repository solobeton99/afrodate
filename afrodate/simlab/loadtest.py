"""Paliers de charge 10/50/100/250/500 sessions simultanées, arrêt automatique dès saturation.
Mesure : p50/p95/p99, débit, erreurs HTTP, CPU, RAM. À lancer contre le serveur de TEST uniquement.
Les chiffres d'un bac à sable ne représentent PAS la capacité de production."""
import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

TIERS = [10, 50, 100, 250, 500]


def sample(stop, out):
    try:
        import psutil
    except ImportError:
        return
    psutil.cpu_percent(None)
    while not stop.is_set():
        time.sleep(1)
        out.append((psutil.cpu_percent(None), psutil.virtual_memory().percent))


def run_tier(host, users, duration, key, personas):
    d = tempfile.mkdtemp()
    env = dict(os.environ, SIMLAB_KEY=key, SIMLAB_PERSONAS=str(personas))
    stop, cpu = threading.Event(), []
    th = threading.Thread(target=sample, args=(stop, cpu), daemon=True)
    th.start()
    subprocess.run([sys.executable, "-m", "locust", "-f", os.path.join(os.path.dirname(__file__), "locustfile.py"), "--host", host, "-u", str(users), "-r", str(max(5, users // 5)),
                    "-t", f"{duration}s", "--headless", "--csv", os.path.join(d, "r"), "--only-summary"], env=env, capture_output=True, text=True)
    stop.set()
    th.join(2)
    rows = list(csv.DictReader(open(os.path.join(d, "r_stats.csv"))))
    agg = next(r for r in rows if r["Name"] == "Aggregated")
    req, fail = int(agg["Request Count"]), int(agg["Failure Count"])
    return {"sessions": users, "requetes": req, "erreurs_http": fail, "taux_erreur": round(fail / req, 4) if req else 1, "debit_req_s": round(float(agg["Requests/s"]), 1),
            "p50_ms": float(agg["50%"]), "p95_ms": float(agg["95%"]), "p99_ms": float(agg["99%"]), "cpu_max_pct": max((c for c, _ in cpu), default=None), "ram_max_pct": max((m for _, m in cpu), default=None)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--key", default=os.environ.get("SIMLAB_KEY", ""))
    ap.add_argument("--duration", type=int, default=45)
    ap.add_argument("--personas", type=int, default=500)
    ap.add_argument("--tiers", default=",".join(map(str, TIERS)))
    ap.add_argument("--max-error", type=float, default=0.05, help="arrêt si taux d'erreur >")
    ap.add_argument("--max-p95", type=float, default=3000, help="arrêt si p95 (ms) >")
    ap.add_argument("--out", default="loadtest.json")
    a = ap.parse_args()
    res = []
    for t in [int(x) for x in a.tiers.split(",")]:
        r = run_tier(a.host, t, a.duration, a.key, a.personas)
        res.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
        if r["taux_erreur"] > a.max_error or r["p95_ms"] > a.max_p95 or (r["cpu_max_pct"] or 0) > 98:
            print(f"SATURATION au palier {t} : arrêt automatique.", flush=True)
            res[-1]["saturation"] = True
            break
    json.dump(res, open(a.out, "w"), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
