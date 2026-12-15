"""Contrôleur central : campagnes (machine à états), planificateur, file de tâches idempotente, workers à concurrence limitée,
horloge de simulation explicite (temps réel ou accéléré), arrêt d'urgence."""
import json
import math
import random
import secrets
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from flask import current_app

from ..db import audit, ex, now, q, q1, set_setting, setting, val
from . import data, guard
from .generator import default_config

FMT = "%Y-%m-%d %H:%M:%S"
STATES = {"draft": "brouillon", "ready": "prête", "running": "en cours", "paused": "pause", "stopped": "arrêtée", "done": "terminée", "error": "erreur"}
TRANSITIONS = {"draft": {"ready", "stopped"}, "ready": {"running", "stopped"}, "running": {"paused", "stopped", "done", "error"}, "paused": {"running", "stopped"},
               "error": {"running", "stopped"}, "stopped": set(), "done": {"ready"}}
CODE_VERSION = "afrodate-simlab-1.0"


def code_version():
    import subprocess, os
    try:
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return subprocess.check_output(["git", "-C", root, "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL, timeout=3).decode().strip()
    except Exception:  # noqa
        return CODE_VERSION


def P(s):
    return datetime.strptime(s, FMT)


def F(d):
    return d.strftime(FMT)


# ------------------------------------------------------------------ campagnes
def create_campaign(name, seed=None, actor=None, **cfg):
    guard.require()
    seed = int(seed if seed is not None else secrets.randbelow(10 ** 6))
    c = default_config(**cfg)
    cid = ex("INSERT INTO sim_campaigns(name,status,seed,config,sim_clock,created_at,note) VALUES(?, 'draft', ?, ?, ?, ?, ?)", (name[:80], seed, json.dumps(c), now(), now(), "créée"))
    audit(actor, "simlab.create", cid, f"{name} n={c['n']} seed={seed}")
    return cid


def campaign(cid):
    return q1("SELECT * FROM sim_campaigns WHERE id=?", (cid,))


def cfg_of(cid):
    return json.loads(campaign(cid)["config"])


def transition(cid, new, actor=None, note=None):
    guard.require()
    c = campaign(cid)
    if not c:
        raise ValueError("campagne inconnue")
    if new not in TRANSITIONS.get(c["status"], set()):
        raise ValueError(f"transition interdite : {STATES.get(c['status'])} → {STATES.get(new)}")
    sets, args = "status=?", [new]
    if new == "running" and not c["started_at"]:
        sets += ", started_at=?"
        args.append(now())
    if new in ("done", "stopped"):
        sets += ", ended_at=?"
        args.append(now())
    if note:
        sets += ", note=?"
        args.append(note[:250])
    ex(f"UPDATE sim_campaigns SET {sets} WHERE id=?", args + [cid])
    audit(actor, "simlab.state", cid, f"{c['status']}→{new}")


def prepare_environment():
    """Réglages du laboratoire (environnement de test uniquement) : retraits actifs, rétention d'AfroCash à 0 pour pouvoir tester les retraits."""
    guard.require()
    from ..db import ex as _ex
    _ex("INSERT OR IGNORE INTO feature_flags(k,enabled,descr) VALUES('feature.withdrawals',1,'Retraits')")
    _ex("UPDATE feature_flags SET enabled=1 WHERE k='feature.withdrawals'")
    set_setting("cash.hold_days", "0", descr="Laboratoire : délai de rétention AfroCash à 0 (environnement de test)")
    set_setting("payments.mode", "sandbox")
    set_setting("payments.live_enabled", "0")
    set_setting("msg.unanswered_cap", setting("msg.unanswered_cap", "3"))
    for r in q("SELECT DISTINCT country_res c FROM users WHERE is_synthetic=1"):
        _ex("UPDATE countries SET finance_enabled=1 WHERE code=?", (r["c"],))


def emergency_stop(cid, actor=None):
    """Arrêt d'urgence : plus aucune nouvelle action ; les tâches en attente sont annulées."""
    ex("UPDATE sim_campaigns SET status='stopped', ended_at=?, note='arrêt d''urgence' WHERE id=?", (now(), cid))
    n = q1("SELECT COUNT(*) n FROM sim_tasks WHERE campaign_id=? AND status='pending'", (cid,))["n"]
    ex("UPDATE sim_tasks SET status='cancelled', done_at=? WHERE campaign_id=? AND status='pending'", (now(), cid))
    audit(actor, "simlab.emergency_stop", cid, f"{n} tâches annulées")
    return n


def killed():
    return setting("simlab.kill", "0") == "1"


# ----------------------------------------------------------------- planificateur
def poisson(rng, lam):
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, int(rng.gauss(lam, math.sqrt(lam))))
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


REF_N = 500  # les cibles quotidiennes sont définies pour 500 profils : le débit par personnage reste constant quelle que soit la taille de la campagne
# action -> (agent, clé de cible quotidienne, part des événements proactifs)
RATE = {"login": ("behaviour", "active", 1.0), "visit": ("behaviour", "visit", 1.0), "search": ("behaviour", "visit", 0.08), "like": ("behaviour", "like", 1.0),
        "favorite": ("behaviour", "like", 0.12), "message": ("conversation", "message", 0.30), "gift": ("finance", "gift", 1.0), "wa_request": ("finance", "wa", 1.0),
        "recharge": ("finance", "recharge", 1.0), "withdraw": ("finance", "withdraw", 1.0), "report": ("security", "report", 1.0),
        "post": ("behaviour", "visit", 0.01), "comment": ("behaviour", "visit", 0.015), "ad_event": ("behaviour", "visit", 0.03)}
MULT_KEY = {"like": "like", "favorite": "like", "message": "message", "gift": "gift", "wa_request": "gift", "recharge": "gift", "withdraw": "gift"}


def enqueue(cid, persona_id, agent, action, run_at, payload=None, idem=None):
    idem = idem or f"c{cid}:p{persona_id}:{action}:{run_at}:{secrets.token_hex(3)}"
    return ex("INSERT OR IGNORE INTO sim_tasks(campaign_id,persona_id,agent,action,run_at,idem,payload,created_at) VALUES(?,?,?,?,?,?,?,?)",
              (cid, persona_id, agent, action, run_at, idem, json.dumps(payload or {}), now()))


def plan_window(cid, start, end):
    """Planifie les actions proactives de chaque personnage sur [start, end[ : probabilités × archétype × courbe horaire locale ; déterministe (seed)."""
    c = campaign(cid)
    cfg = json.loads(c["config"])
    scale = float(cfg.get("scale", 1.0))
    personas = q("SELECT * FROM sim_personas WHERE campaign_id=?", (cid,))
    if not personas:
        return 0
    n = len(personas)
    minutes = (end - start).total_seconds() / 60
    norm = {}
    for key in ("mult", "like", "message", "gift"):
        norm[key] = sum(data.TRAITS[p["archetype"]][key] for p in personas) / n
    win = int(start.timestamp() // 60)
    made = 0
    for p in personas:
        tr = data.TRAITS[p["archetype"]]
        rng = random.Random((c["seed"] * 7919 + p["id"]) * 104729 + win)
        lh = int((start.hour + p["tz"]) % 24)
        curve = data.CURVE[lh]
        for action, (agent, tkey, share) in RATE.items():
            tgt = cfg["targets"].get(tkey, 0)
            mk = MULT_KEY.get(action, "mult")
            m = tr["mult"] if action not in MULT_KEY else tr[MULT_KEY[action]]
            lam = tgt * scale * share / REF_N * (m / norm[mk if mk in norm else "mult"]) * curve * minutes / 1440
            if p["archetype"] == "problematique" and action in ("message", "like"):
                lam *= 1.5
            for k in range(poisson(rng, lam)):
                at = start + timedelta(seconds=rng.random() * minutes * 60)
                made += 1 if enqueue(cid, p["id"], agent, action, F(at), idem=f"c{cid}:p{p['id']}:{action}:w{win}:{k}") else 0
        # un comportement problématique explicite par fenêtre active (rare)
        if p["archetype"] == "problematique" and rng.random() < 0.15 * scale * minutes / 60:
            made += 1 if enqueue(cid, p["id"], "security", "misbehave", F(start + timedelta(seconds=rng.random() * minutes * 60)), idem=f"c{cid}:p{p['id']}:misbehave:w{win}") else 0
    return made


# ---------------------------------------------------------------------- exécution
def _claim(tid):
    return get_rowcount("UPDATE sim_tasks SET status='running', attempts=attempts+1 WHERE id=? AND status='pending'", (tid,))


def get_rowcount(sql, args):
    from ..db import get_db
    cur = get_db().execute(sql, args)
    return getattr(cur, "rowcount", 0)


def _execute(app, tid):
    from . import agents
    with app.app_context():
        t = q1("SELECT * FROM sim_tasks WHERE id=?", (tid,))
        if not t or t["status"] != "pending":
            return None
        c = campaign(t["campaign_id"])
        if killed() or c["status"] != "running" and not app.config.get("_SIMLAB_FORCE"):
            return None  # arrêt/pause : aucune nouvelle action
        if not _claim(tid):
            return None  # déjà pris par un autre worker : pas de double exécution
        t0 = time.perf_counter()
        try:
            res = agents.run(app, c, t)
            status = "done" if res.get("ok", True) else "failed"
        except agents.Skip as e:
            res, status = {"ok": True, "detail": "skip: " + str(e), "code": 0}, "skipped"
        except Exception as e:  # noqa — anomalie QA enregistrée, jamais de secret dans le détail
            tb = "".join(traceback.format_exception_only(type(e), e))[:300]
            res, status = {"ok": False, "detail": tb, "code": 500}, "error"
            if not isinstance(e, agents.ServerError):  # ServerError (HTTP 5xx) est déjà enregistrée comme bug applicatif ; le reste est à investiguer
                agents.qa_record(t["campaign_id"], f"lab.{t['agent']}.{t['action']}", "investigate", "medium", "action sans exception", tb, f"tâche #{tid}", c["seed"])
            if "locked" in tb.lower() and t["attempts"] < 3:  # verrou SQLite transitoire : nouvelle tentative idempotente
                ex("UPDATE sim_tasks SET status='pending' WHERE id=?", (tid,))
                return None
        ms = int((time.perf_counter() - t0) * 1000)
        ex("UPDATE sim_tasks SET status=?, result=?, latency_ms=?, done_at=? WHERE id=?", (status, json.dumps(res)[:1500], ms, now(), tid))
        ex("INSERT INTO sim_log(campaign_id,persona_id,agent,action,ok,status_code,latency_ms,cost_usd,sim_at,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (t["campaign_id"], t["persona_id"], t["agent"], t["action"], 1 if res.get("ok", True) else 0, res.get("code", 0), ms, res.get("cost", 0), t["run_at"], (res.get("detail") or "")[:300], now()))
        if res.get("cost"):
            ex("UPDATE sim_campaigns SET cost_usd=cost_usd+? WHERE id=?", (res["cost"], t["campaign_id"]))
        return status


def run_due(app, cid, until, max_tasks=500, workers=4):
    """Exécute les tâches échues (run_at <= until) avec une concurrence limitée. Renvoie le nombre de tâches traitées."""
    done = 0
    while done < max_tasks:
        with app.app_context():
            c = campaign(cid)
            if not c or (c["status"] != "running" and not app.config.get("_SIMLAB_FORCE")) or killed():
                break
            batch = [r["id"] for r in q("SELECT id FROM sim_tasks WHERE campaign_id=? AND status='pending' AND run_at<=? ORDER BY run_at, id LIMIT ?", (cid, F(until), min(100, max_tasks - done)))]
        if not batch:
            break
        if workers <= 1:
            results = [_execute(app, t) for t in batch]
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex_:
                results = list(ex_.map(lambda t: _execute(app, t), batch))
        done += len([r for r in results if r])
        if not any(results):
            break
    return done


def tick(app, cid, minutes=None, execute=True):
    """Fait avancer l'horloge de simulation d'un pas : planifie la fenêtre puis exécute les tâches échues."""
    with app.app_context():
        c = campaign(cid)
        cfg = json.loads(c["config"])
        step = float(minutes or cfg.get("step_minutes", 60))
        if cfg.get("mode") == "realtime":
            start, end = P(c["sim_clock"]), datetime.utcnow()
            if end <= start:
                end = start + timedelta(minutes=step)
        else:
            start = P(c["sim_clock"])
            end = start + timedelta(minutes=step)
        made = plan_window(cid, start, end)
        ex("UPDATE sim_campaigns SET sim_clock=? WHERE id=?", (F(end), cid))
        workers = int(cfg.get("concurrency", 4))
    n = run_due(app, cid, end, max_tasks=int(cfg.get("max_tasks_per_tick", 5000)), workers=workers) if execute else 0
    return {"planned": made, "executed": n, "clock": F(end)}


class Runner(threading.Thread):
    """Boucle de fond d'une campagne (thread démon). Une seule par campagne."""
    registry = {}

    def __init__(self, app, cid):
        super().__init__(daemon=True, name=f"simlab-{cid}")
        self.app, self.cid = app, cid

    @classmethod
    def start_for(cls, app, cid):
        r = cls.registry.get(cid)
        if r and r.is_alive():
            return r
        r = cls(app, cid)
        cls.registry[cid] = r
        r.start()
        return r

    @classmethod
    def alive(cls, cid):
        r = cls.registry.get(cid)
        return bool(r and r.is_alive())

    def run(self):
        while True:
            try:
                with self.app.app_context():
                    c = campaign(self.cid)
                    if not c or c["status"] != "running" or killed():
                        return
                    cfg = json.loads(c["config"])
                    start = P(c["started_at"]) if c["started_at"] else None
                    end_sim = P(c["sim_clock"])
                    # fin de campagne : `days` jours simulés depuis le début de la simulation
                    t0 = P(cfg.get("sim_start", c["created_at"]))
                    if end_sim >= t0 + timedelta(days=float(cfg.get("days", 1))):
                        transition(self.cid, "done", note="durée simulée atteinte")
                        return
                    if llm_stop(self.cid, cfg):
                        transition(self.cid, "paused", note="budget IA atteint : arrêt automatique")
                        return
                tick(self.app, self.cid)
                if cfg.get("mode") == "realtime":
                    time.sleep(max(1, float(cfg.get("step_minutes", 5)) * 60))
            except Exception as e:  # noqa
                with self.app.app_context():
                    try:
                        transition(self.cid, "error", note=f"{type(e).__name__}: {str(e)[:120]}")
                    except Exception:  # noqa
                        pass
                return


def llm_stop(cid, cfg):
    from . import llm
    return bool(cfg.get("llm")) and not llm.budget_ok(cid, cfg)


def start(app, cid, actor=None, background=True):
    guard.require(app)
    c = campaign(cid)
    cfg = json.loads(c["config"])
    if c["status"] in ("ready", "paused", "error"):
        transition(cid, "running", actor)
    if "sim_start" not in cfg:
        cfg["sim_start"] = c["sim_clock"]
        ex("UPDATE sim_campaigns SET config=? WHERE id=?", (json.dumps(cfg), cid))
    if background:
        Runner.start_for(app, cid)
