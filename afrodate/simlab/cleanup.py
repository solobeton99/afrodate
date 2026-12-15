"""Nettoyage par identifiant de campagne : aperçu, puis suppression typée (comptes, médias, messages, transactions…) sans toucher aux données réelles.
Seuls les comptes dont sim_campaign = campagne ET dont l'e-mail se termine par @sim.afrodate.invalid sont concernés."""
import json
import os

from flask import current_app

from ..db import audit, ex, is_mysql, now, q, q1, val
from . import engine, guard, reports

USER_COLS = ("user_id", "from_id", "to_id", "sender_id", "recipient_id", "requester_id", "owner_id", "blocked_id", "reporter_id", "actor_id", "target_id", "viewer_id", "author_id", "inviter_id", "referrer_id")
KEEP = {"users", "sim_campaigns", "sim_anomalies", "sim_results", "sim_log", "audit_log", "settings", "feature_flags"}  # audit_log : traçabilité conservée


def _tables():
    if is_mysql():
        return [r["table_name"] if "table_name" in r.keys() else r["TABLE_NAME"] for r in q("SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()")]
    return [r["name"] for r in q("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]


def _cols(t):
    if is_mysql():
        return [r["column_name"] if "column_name" in r.keys() else r["COLUMN_NAME"] for r in q("SELECT column_name FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name=?", (t,))]
    return [r["name"] for r in q(f"PRAGMA table_info({t})")]


def user_ids(cid):
    return [r["id"] for r in q("SELECT id FROM users WHERE sim_campaign=? AND email LIKE ?", (cid, "%@sim.afrodate.invalid"))]


def plan(cid):
    ids = user_ids(cid)
    out = {"users": len(ids)}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    for t in _tables():
        if t in KEEP or t.startswith("sim_"):
            continue
        cols = [c for c in _cols(t) if c in USER_COLS]
        if not cols:
            continue
        n = 0
        for c in cols:
            n += val(f"SELECT COUNT(*) FROM {t} WHERE {c} IN ({marks})", ids)
        if n:
            out[t] = n
    out["fichiers"] = len(_files(cid, ids))
    out["sim_taches"] = val("SELECT COUNT(*) FROM sim_tasks WHERE campaign_id=?", (cid,))
    out["sim_personas"] = val("SELECT COUNT(*) FROM sim_personas WHERE campaign_id=?", (cid,))
    return out


def _files(cid, ids):
    base = current_app.config["UPLOAD_DIR"]
    files = []
    pub = os.path.join(base, "public")
    if os.path.isdir(pub):
        files += [os.path.join(pub, f) for f in os.listdir(pub) if f.startswith(f"sim-c{cid}-")]
    if ids:
        marks = ",".join("?" * len(ids))
        for r in q(f"SELECT file FROM photos WHERE user_id IN ({marks})", ids):
            for sub in ("public", "private", "pending"):
                p = os.path.join(base, sub, r["file"] or "")
                if r["file"] and os.path.isfile(p) and p not in files and f"sim-c{cid}-" in p:
                    files.append(p)
        for r in q(f"SELECT media FROM messages WHERE sender_id IN ({marks}) AND media IS NOT NULL", ids):
            for sub in ("chat", "voice", "media", "public"):
                p = os.path.join(base, sub, r["media"] or "")
                if r["media"] and os.path.isfile(p):
                    files.append(p)
    return files


def run(cid, confirm, actor=None):
    guard.require()
    if confirm != f"NETTOYER {cid}":
        raise ValueError(f"Confirmation incorrecte : tapez exactement « NETTOYER {cid} ».")
    c = engine.campaign(cid)
    if c["status"] == "running":
        raise ValueError("Arrêtez la campagne avant de la nettoyer.")
    ids = user_ids(cid)
    preview = plan(cid)
    report = reports.markdown(cid)  # rapport anonymisé conservé (aucun e-mail, aucun nom)
    files = _files(cid, ids)
    deleted = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for t in _tables():
            if t in KEEP or t.startswith("sim_"):
                continue
            for col in [c_ for c_ in _cols(t) if c_ in USER_COLS]:
                before = val(f"SELECT COUNT(*) FROM {t} WHERE {col} IN ({marks})", ids)
                if before:
                    ex(f"DELETE FROM {t} WHERE {col} IN ({marks})", ids)
                    deleted[t] = deleted.get(t, 0) + before
        ex(f"DELETE FROM users WHERE id IN ({marks})", ids)
    for p in files:
        try:
            os.remove(p)
        except OSError:
            pass
    ex("DELETE FROM sim_tasks WHERE campaign_id=?", (cid,))
    ex("DELETE FROM sim_conv WHERE campaign_id=?", (cid,))
    ex("DELETE FROM sim_personas WHERE campaign_id=?", (cid,))
    ex("DELETE FROM user_sessions WHERE ua='AfroDate-SimLab' AND user_id NOT IN (SELECT id FROM users)")
    ex("UPDATE sim_campaigns SET report=?, note=?, status=CASE WHEN status='running' THEN 'stopped' ELSE status END WHERE id=?", (report, f"nettoyée le {now()} : {len(ids)} comptes supprimés", cid))
    audit(actor, "simlab.cleanup", cid, json.dumps({"users": len(ids), "tables": deleted, "fichiers": len(files)})[:500])
    return {"users": len(ids), "tables": deleted, "fichiers": len(files), "apercu": preview}
