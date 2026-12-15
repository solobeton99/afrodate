"""Module d'administration « Simulation Lab » : invisible (404) tant que SIMLAB_ENABLED n'est pas actif ; refuse tout en production."""
import hmac
import json
import threading

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for)

from ..db import audit, ex, now, q, q1, val
from ..security import needs
from ..simlab import cleanup, engine, generator, guard, reports, scenarios, VERSION
from ..simlab import agents as sim_agents

bp = Blueprint("simlab", __name__, url_prefix="/admin/simlab")
lab = Blueprint("simlab_session", __name__)


@bp.before_request
def _gate():
    if not guard.enabled():
        abort(404)  # le module n'existe pas pour le public / en production


def _back(cid=None):
    return redirect(url_for("simlab.index", c=cid) if cid else url_for("simlab.index"))


def _ok_or_flash():
    pb = guard.problems(current_app)
    if pb:
        for p in pb:
            flash("🛑 " + p, "error")
        return False
    return True


@bp.route("/")
@needs("*")
def index():
    pb = guard.problems(current_app)
    camps = list(q("SELECT * FROM sim_campaigns ORDER BY id DESC"))
    cid = request.args.get("c", type=int) or (camps[0]["id"] if camps else None)
    cur = engine.campaign(cid) if cid else None
    ctx = dict(problems=pb, camps=camps, cur=cur, states=engine.STATES, version=VERSION, plan=None)
    if cur:
        s = reports.summary(cid)
        ctx.update(s=s, cfg=json.loads(cur["config"]), hourly=reports.hourly(cid), alive=engine.Runner.alive(cid), kill=engine.killed(),
                   last=list(q("SELECT l.*, p.archetype, p.region FROM sim_log l LEFT JOIN sim_personas p ON p.id=l.persona_id WHERE l.campaign_id=? ORDER BY l.id DESC LIMIT 25", (cid,))),
                   convs=list(q("SELECT * FROM sim_conv WHERE campaign_id=? ORDER BY last_at DESC LIMIT 15", (cid,))),
                   pending=val("SELECT COUNT(*) FROM sim_tasks WHERE campaign_id=? AND status='pending'", (cid,)))
        if request.args.get("preview") == "1":
            ctx["plan"] = cleanup.plan(cid)
    return render_template("admin/simlab.html", **ctx)


@bp.route("/create", methods=["POST"])
@needs("*")
def create():
    if not _ok_or_flash():
        return _back()
    f = request.form
    over = {"n": max(1, min(5000, int(f.get("n") or 500))), "days": float(f.get("days") or 7), "mode": f.get("mode") if f.get("mode") in ("accelerated", "realtime") else "accelerated",
            "concurrency": max(1, min(32, int(f.get("concurrency") or 4))), "budget_usd": float(f.get("budget_usd") or 5), "daily_budget_usd": float(f.get("daily_budget_usd") or 1),
            "llm": bool(f.get("llm")), "scale": float(f.get("scale") or 1)}
    cid = engine.create_campaign((f.get("name") or "Campagne").strip(), seed=int(f["seed"]) if (f.get("seed") or "").isdigit() else None, actor=g.user["id"], **over)
    flash(f"Campagne #{cid} créée (brouillon).", "ok")
    return _back(cid)


@bp.route("/<int:cid>/generate", methods=["POST"])
@needs("*")
def generate(cid):
    if not _ok_or_flash():
        return _back(cid)
    engine.prepare_environment()
    generator.generate(cid)
    c = engine.campaign(cid)
    audit(g.user["id"], "simlab.generate", cid, c["note"] or "")
    flash(f"Profils générés : {c['note']}.", "ok")
    return _back(cid)


@bp.route("/<int:cid>/<act>", methods=["POST"])
@needs("*")
def control(cid, act):
    if not _ok_or_flash():
        return _back(cid)
    app = current_app._get_current_object()
    try:
        if act == "start":
            engine.prepare_environment()
            engine.start(app, cid, g.user["id"])
            flash("Campagne démarrée (workers actifs).", "ok")
        elif act == "pause":
            engine.transition(cid, "paused", g.user["id"])
            flash("Campagne en pause : aucune nouvelle action.", "ok")
        elif act == "resume":
            engine.start(app, cid, g.user["id"])
            flash("Campagne reprise.", "ok")
        elif act == "stop":
            n = engine.emergency_stop(cid, g.user["id"])
            flash(f"Arrêt d'urgence : {n} tâche(s) annulée(s), plus aucune action possible.", "ok")
        elif act == "step":
            engine.prepare_environment()
            c = engine.campaign(cid)
            if c["status"] in ("ready", "paused"):
                engine.transition(cid, "running", g.user["id"])
            r = engine.tick(app, cid)
            flash(f"Pas de simulation : {r['planned']} actions planifiées, {r['executed']} exécutées (horloge {r['clock']}).", "ok")
        elif act == "scenarios":
            res = scenarios.run_all(app, cid)
            audit(g.user["id"], "simlab.scenarios", cid, f"{len(res)} scénarios")
            flash(f"{len(res)} scénarios exécutés : {sum(1 for r in res if r[1] == 'passed')} réussis, {sum(1 for r in res if r[1] in ('failed', 'anomaly'))} à examiner.", "ok")
        elif act == "kill":
            from ..db import set_setting
            set_setting("simlab.kill", "0" if request.form.get("off") else "1", descr="Laboratoire : interrupteur d'arrêt global")
            flash("Interrupteur global " + ("désactivé." if request.form.get("off") else "activé : plus aucune action de simulation."), "ok")
        else:
            abort(404)
    except (ValueError, guard.SimlabBlocked) as e:
        flash(str(e), "error")
    return _back(cid)


@bp.route("/<int:cid>/config", methods=["POST"])
@needs("*")
def config(cid):
    if not _ok_or_flash():
        return _back(cid)
    c = engine.campaign(cid)
    cfg = json.loads(c["config"])
    f = request.form
    for k, cast in (("concurrency", int), ("budget_usd", float), ("daily_budget_usd", float), ("scale", float), ("step_minutes", float), ("max_tokens", int)):
        if f.get(k):
            cfg[k] = cast(f[k])
    cfg["llm"] = bool(f.get("llm"))
    if f.get("mode") in ("accelerated", "realtime"):
        cfg["mode"] = f["mode"]
    for k in list(cfg["targets"]):
        if f.get("t_" + k):
            cfg["targets"][k] = int(f["t_" + k])
    ex("UPDATE sim_campaigns SET config=? WHERE id=?", (json.dumps(cfg), cid))
    audit(g.user["id"], "simlab.config", cid, "")
    flash("Configuration enregistrée.", "ok")
    return _back(cid)


@bp.route("/<int:cid>/cleanup", methods=["POST"])
@needs("*")
def do_cleanup(cid):
    if not _ok_or_flash():
        return _back(cid)
    try:
        r = cleanup.run(cid, (request.form.get("confirm") or "").strip(), g.user["id"])
        flash(f"Nettoyage terminé : {r['users']} comptes et leurs données supprimés, rapport anonymisé conservé.", "ok")
    except ValueError as e:
        flash(str(e), "error")
    return _back(cid)


@bp.route("/<int:cid>/report.<fmt>")
@needs("*")
def report(cid, fmt):
    if fmt == "json":
        return Response(json.dumps(reports.summary(cid), ensure_ascii=False, indent=2, default=str), mimetype="application/json")
    if fmt == "md":
        return Response(reports.markdown(cid), mimetype="text/markdown; charset=utf-8")
    abort(404)


@bp.route("/<int:cid>/export/<what>.csv")
@needs("*")
def export(cid, what):
    if what not in ("anomalies", "results", "conversations", "log"):
        abort(404)
    return Response(reports.csv_of(cid, what), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename=simlab-{cid}-{what}.csv"})


@bp.route("/<int:cid>/conv/<int:convid>")
@needs("*")
def conv(cid, convid):
    c = q1("SELECT * FROM sim_conv WHERE id=? AND campaign_id=?", (convid, cid))
    if not c:
        abort(404)
    msgs = list(q("SELECT m.*, u.display_name FROM messages m JOIN users u ON u.id=m.sender_id WHERE (m.sender_id=? AND m.recipient_id=?) OR (m.sender_id=? AND m.recipient_id=?) ORDER BY m.id", (c["a_id"], c["b_id"], c["b_id"], c["a_id"])))
    audit(g.user["id"], "simlab.view_conv", convid, "conversation fictive")
    return render_template("admin/simlab_conv.html", c=c, msgs=msgs, cid=cid)


@lab.route("/simlab/session/<int:persona_id>")
def lab_session(persona_id):
    """Connexion d'un personnage pour Playwright/Locust. Uniquement environnement de test validé + clé du laboratoire."""
    if not guard.ok(current_app) or not hmac.compare_digest(request.args.get("key", ""), current_app.config.get("SIMLAB_KEY", "")):
        abort(404)
    p = q1("SELECT user_id FROM sim_personas WHERE id=?", (persona_id,))
    if not p:
        abort(404)
    session["sid"] = sim_agents._session_token(p["user_id"])
    session["csrf"] = session.get("csrf") or "lab" + __import__("secrets").token_hex(8)
    session.permanent = True
    if request.args.get("json"):
        return jsonify(ok=True, user_id=p["user_id"], csrf=session["csrf"])
    return redirect("/me")
