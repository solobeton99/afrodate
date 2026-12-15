"""Rapports : volumes, latences p50/p95/p99, répartition région/langue, erreurs par module, anomalies QA, exports CSV/JSON."""
import csv
import io
import json

from ..db import q, q1, val
from . import engine, llm

TARGET_KEYS = {"visit": "visit", "like": "like", "message": "message", "reply": "message", "gift": "gift", "wa_request": "wa", "recharge": "recharge", "withdraw": "withdraw", "report": "report"}


def pct(vals, p):
    if not vals:
        return None
    vals = sorted(vals)
    k = min(len(vals) - 1, int(round((p / 100) * (len(vals) - 1))))
    return vals[k]


def latency(cid, where="", args=()):
    v = [r["latency_ms"] for r in q(f"SELECT latency_ms FROM sim_log WHERE campaign_id=? AND latency_ms IS NOT NULL {where}", (cid,) + tuple(args))]
    return {"n": len(v), "p50": pct(v, 50), "p95": pct(v, 95), "p99": pct(v, 99), "max": max(v) if v else None}


def summary(cid):
    c = engine.campaign(cid)
    cfg = json.loads(c["config"])
    by_action = {r["action"]: r["n"] for r in q("SELECT action, COUNT(*) n FROM sim_log WHERE campaign_id=? GROUP BY action", (cid,))}
    by_agent = {r["agent"]: {"actions": r["n"], "errors": r["e"] or 0} for r in q("SELECT agent, COUNT(*) n, SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) e FROM sim_log WHERE campaign_id=? GROUP BY agent", (cid,))}
    tasks = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM sim_tasks WHERE campaign_id=? GROUP BY status", (cid,))}
    total = val("SELECT COUNT(*) FROM sim_log WHERE campaign_id=?", (cid,))
    err = val("SELECT COUNT(*) FROM sim_log WHERE campaign_id=? AND ok=0", (cid,))
    reg = {r["region"]: r["n"] for r in q("SELECT region, COUNT(*) n FROM sim_personas WHERE campaign_id=? GROUP BY region", (cid,))}
    lang = {r["lang"]: r["n"] for r in q("SELECT lang, COUNT(*) n FROM sim_personas WHERE campaign_id=? GROUP BY lang", (cid,))}
    arch = {r["archetype"]: r["n"] for r in q("SELECT archetype, COUNT(*) n FROM sim_personas WHERE campaign_id=? GROUP BY archetype", (cid,))}
    uid = "(SELECT user_id FROM sim_personas WHERE campaign_id=%d)" % cid
    matches = val(f"SELECT COUNT(*) FROM likes x JOIN likes y ON x.from_id=y.to_id AND x.to_id=y.from_id WHERE x.from_id<x.to_id AND x.from_id IN {uid}")
    sim_days = max(0.0001, (engine.P(c["sim_clock"]) - engine.P(cfg.get("sim_start", c["created_at"]))).total_seconds() / 86400)
    out = {"campagne": {"id": cid, "nom": c["name"], "etat": engine.STATES.get(c["status"], c["status"]), "seed": c["seed"], "version_code": engine.code_version(),
                        "profils": val("SELECT COUNT(*) FROM sim_personas WHERE campaign_id=?", (cid,)), "jours_simules": round(sim_days, 2), "horloge_simulation": c["sim_clock"], "cout_ia_usd": round(c["cost_usd"] or 0, 4)},
           "actions": by_action, "agents": by_agent, "taches": tasks, "total_actions": total, "erreurs": err, "taux_erreur": round(err / total, 4) if total else 0,
           "latence_ms": latency(cid), "regions": reg, "langues": lang, "archetypes": arch,
           "volumes": {"likes": val(f"SELECT COUNT(*) FROM likes WHERE from_id IN {uid}"), "matchs_emergents": matches,
                       "messages": val(f"SELECT COUNT(*) FROM messages WHERE sender_id IN {uid}"), "cadeaux": val(f"SELECT COUNT(*) FROM gift_sends WHERE from_id IN {uid}"),
                       "recharges_reussies": val(f"SELECT COUNT(*) FROM payments WHERE status='success' AND user_id IN {uid}"), "retraits": val(f"SELECT COUNT(*) FROM withdrawals WHERE user_id IN {uid}"),
                       "signalements": val(f"SELECT COUNT(*) FROM reports WHERE reporter_id IN {uid}")},
           "par_jour_simule": {k: round(v / sim_days, 1) for k, v in {"likes": by_action.get("like", 0), "messages": by_action.get("message", 0) + by_action.get("reply", 0), "visites": by_action.get("visit", 0)}.items()},
           "cibles_quotidiennes": cfg.get("targets"), "budget_ia": {"depense_usd": round(llm.spent(cid), 4), "plafond_usd": cfg.get("budget_usd"), "plafond_jour_usd": cfg.get("daily_budget_usd"), "ia_activee": bool(cfg.get("llm"))},
           "resultats_scenarios": [dict(r) for r in q("SELECT scenario, status, detail, duration_ms FROM sim_results WHERE campaign_id=? ORDER BY id", (cid,))],
           "anomalies": [dict(r) for r in q("SELECT id, scenario, kind, severity, expected, observed, steps, seed, code_version, logs, created_at FROM sim_anomalies WHERE campaign_id=? ORDER BY id", (cid,))]}
    return out


KIND = {"bug": "Bug confirmé", "investigate": "Anomalie à investiguer", "external_untested": "Intégration externe non testée"}


def markdown(cid):
    s = summary(cid)
    c = s["campagne"]
    L = [f"# Rapport Simulation Lab — {c['nom']} (campagne {c['id']})", "", f"- État : {c['etat']} · seed {c['seed']} · version du code `{c['version_code']}`",
         f"- Profils : {c['profils']} · jours simulés : {c['jours_simules']} · coût IA : {c['cout_ia_usd']} $",
         f"- Actions : {s['total_actions']} · erreurs : {s['erreurs']} ({s['taux_erreur']*100:.2f} %) · latence p50/p95/p99 : {s['latence_ms']['p50']}/{s['latence_ms']['p95']}/{s['latence_ms']['p99']} ms",
         "", "## Volumes", ""] + [f"- {k} : {v}" for k, v in s["volumes"].items()] + ["", "## Scénarios exécutés", "", "| Scénario | Résultat | Détail |", "|---|---|---|"]
    for r in s["resultats_scenarios"]:
        L.append(f"| {r['scenario']} | {r['status']} | {r['detail']} |")
    L += ["", "## Anomalies", ""]
    for a in s["anomalies"]:
        L += [f"### #{a['id']} {KIND.get(a['kind'], a['kind'])} — {a['scenario']} ({a['severity']})", f"- Attendu : {a['expected']}", f"- Observé : {a['observed']}", f"- Étapes : {a['steps']}", f"- Seed {a['seed']} · code `{a['code_version']}` · {a['created_at']}", ""]
    if not s["anomalies"]:
        L.append("Aucune anomalie enregistrée.")
    return "\n".join(L)


def csv_of(cid, what):
    out = io.StringIO()
    w = csv.writer(out)
    if what == "anomalies":
        w.writerow(["id", "scenario", "type", "gravite", "attendu", "observe", "etapes", "seed", "version", "date"])
        for r in q("SELECT * FROM sim_anomalies WHERE campaign_id=? ORDER BY id", (cid,)):
            w.writerow([r["id"], r["scenario"], KIND.get(r["kind"], r["kind"]), r["severity"], r["expected"], r["observed"], r["steps"], r["seed"], r["code_version"], r["created_at"]])
    elif what == "results":
        w.writerow(["scenario", "statut", "detail", "duree_ms", "version", "date"])
        for r in q("SELECT * FROM sim_results WHERE campaign_id=? ORDER BY id", (cid,)):
            w.writerow([r["scenario"], r["status"], r["detail"], r["duration_ms"], r["code_version"], r["created_at"]])
    elif what == "conversations":
        w.writerow(["conv", "expediteur", "destinataire", "texte", "date"])
        for r in q("SELECT m.id, m.sender_id, m.recipient_id, m.body, m.created_at FROM messages m WHERE m.sender_id IN (SELECT user_id FROM sim_personas WHERE campaign_id=?) ORDER BY m.id", (cid,)):
            w.writerow([r["id"], r["sender_id"], r["recipient_id"], r["body"], r["created_at"]])
    else:
        w.writerow(["id", "agent", "action", "ok", "code", "latence_ms", "cout_usd", "sim_at", "detail"])
        for r in q("SELECT * FROM sim_log WHERE campaign_id=? ORDER BY id", (cid,)):
            w.writerow([r["id"], r["agent"], r["action"], r["ok"], r["status_code"], r["latency_ms"], r["cost_usd"], r["sim_at"], r["detail"]])
    return out.getvalue()


def hourly(cid):
    """Activité par heure de simulation (24 h) pour la courbe du tableau de bord."""
    h = [0] * 24
    for r in q("SELECT sim_at FROM sim_log WHERE campaign_id=?", (cid,)):
        try:
            h[int(r["sim_at"][11:13])] += 1
        except Exception:  # noqa
            pass
    return h
