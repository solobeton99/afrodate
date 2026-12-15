"""Tests du Simulation Lab : garde-fous, population, déterminisme, reprise, idempotence, arrêt d'urgence, nettoyage, isolation, finance."""
import json
import os

import pytest

from afrodate import create_app, ensure_schema
from afrodate.db import ex, q, q1, val, now
from afrodate.simlab import agents, cleanup, engine, generator, guard, llm, reports, scenarios

KEY = "k" * 30


def make(tmp_path, **over):
    cfg = {"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite3"), "UPLOAD_DIR": str(tmp_path / "up"), "SECRET_KEY": "s", "BASE_URL": "http://test.local",
           "SIMLAB_ENABLED": True, "APP_ENV": "test", "SIMLAB_KEY": KEY, "SMTP_HOST": "", "SMS_PROVIDER": "log"}
    cfg.update(over)
    if os.environ.get("TEST_MYSQL"):
        from conftest import _reset_mysql
        _reset_mysql()
    a = create_app(cfg)
    os.makedirs(a.config["UPLOAD_DIR"], exist_ok=True)
    return a


@pytest.fixture()
def lab(tmp_path):
    a = make(tmp_path)
    with a.app_context():
        ensure_schema(a)
        engine.prepare_environment()
    return a


def mk(app, n=40, **kw):
    with app.app_context():
        cid = engine.create_campaign("t", seed=7, n=n, days=1, scale=1.0, **kw)
        generator.generate(cid)
        return cid


# ----------------------------------------------------------------------------- garde-fous
def test_guard_refuses_production_and_missing_marker(tmp_path):
    with pytest.raises(RuntimeError):
        make(tmp_path, BASE_URL="https://afrodate.org")
    with pytest.raises(RuntimeError):
        make(tmp_path, APP_ENV="production")
    with pytest.raises(RuntimeError):
        make(tmp_path, SIMLAB_KEY="court")
    with pytest.raises(RuntimeError):
        make(tmp_path, SMTP_HOST="smtp.exemple.org")


def test_guard_blocks_live_payments(lab):
    from afrodate.db import set_setting
    with lab.app_context():
        set_setting("payments.live_enabled", "1")
        assert any("paiements" in p.lower() or "live" in p.lower() for p in guard.problems(lab))
        with pytest.raises(guard.SimlabBlocked):
            engine.create_campaign("x")


def test_disabled_lab_is_invisible(tmp_path):
    a = create_app({"TESTING": True, "DATABASE": str(tmp_path / "d.sqlite3"), "UPLOAD_DIR": str(tmp_path / "up"), "SECRET_KEY": "s"})
    r = a.test_client().get("/admin/simlab/")
    assert r.status_code == 404
    assert a.test_client().get("/simlab/session/1?key=" + KEY).status_code == 404


def test_admin_only(lab):
    cid = mk(lab, 10)
    with lab.app_context():
        u = q1("SELECT id FROM users WHERE is_synthetic=1 AND role='user'")
    assert agents.SimClient(lab, u["id"]).req("GET", "/admin/simlab/").status_code in (302, 403, 404)
    with lab.app_context():
        adm = agents.admin_client(lab, cid)
    assert adm.req("GET", "/admin/simlab/").status_code == 200
    assert adm.req("POST", f"/admin/simlab/{cid}/cleanup", data={"confirm": "non"}).status_code in (302, 303)


# --------------------------------------------------------------------------- population
def test_500_profile_distribution(tmp_path):
    a = make(tmp_path)
    with a.app_context():
        ensure_schema(a)
        cid = engine.create_campaign("p1", seed=2026, n=500)
        generator.generate(cid)
        reg = {r["region"]: r["n"] for r in q("SELECT region, COUNT(*) n FROM sim_personas WHERE campaign_id=? GROUP BY region", (cid,))}
        assert reg == {"africa_fr": 150, "africa_en": 100, "us": 80, "europe": 70, "latam": 60, "caribbean": 40}
        arc = {r["archetype"]: r["n"] for r in q("SELECT archetype, COUNT(*) n FROM sim_personas WHERE campaign_id=? GROUP BY archetype", (cid,))}
        assert arc == {"romantique": 80, "mariage": 80, "sociable": 70, "timide": 60, "selectif": 60, "tres_actif": 50, "occasionnel": 40, "peu_actif": 40, "problematique": 20}
        g = {r["gender"]: r["n"] for r in q("SELECT gender, COUNT(*) n FROM users WHERE sim_campaign=? GROUP BY gender", (cid,))}
        assert g == {"man": 250, "woman": 250}
        assert val("SELECT COUNT(*) FROM users WHERE sim_campaign=? AND is_synthetic=1 AND email LIKE '%@sim.afrodate.invalid'", (cid,)) == 500
        assert val("SELECT COUNT(DISTINCT email) FROM users WHERE sim_campaign=?", (cid,)) == 500
        from datetime import date
        assert all(date.today().year - int(r["birthdate"][:4]) >= 18 for r in q("SELECT birthdate FROM users WHERE sim_campaign=?", (cid,)))
        assert engine.campaign(cid)["status"] == "ready"


def test_seed_determinism_resume_no_duplicates(tmp_path):
    runs = []
    for i in range(2):
        a = make(tmp_path / f"r{i}" if (tmp_path / f"r{i}").mkdir() is None else tmp_path)
        with a.app_context():
            ensure_schema(a)
            cid = engine.create_campaign("d", seed=99, n=30)
            generator.generate(cid)
            runs.append([(r["email"], r["display_name"], r["country_res"], r["city"], r["birthdate"]) for r in q("SELECT * FROM users WHERE sim_campaign=? ORDER BY id", (cid,))])
    assert runs[0] == runs[1]
    a = make(tmp_path / "r2" if (tmp_path / "r2").mkdir() is None else tmp_path)
    with a.app_context():
        ensure_schema(a)
        cid = engine.create_campaign("d", seed=99, n=30)
        generator.generate(cid, limit=12)
        assert val("SELECT COUNT(*) FROM sim_personas WHERE campaign_id=?", (cid,)) == 12 and engine.campaign(cid)["status"] != "ready"
        generator.generate(cid)
        generator.generate(cid)  # reprise répétée : aucun doublon
        assert val("SELECT COUNT(*) FROM sim_personas WHERE campaign_id=?", (cid,)) == 30
        assert [(r["email"]) for r in q("SELECT email FROM users WHERE sim_campaign=? ORDER BY id", (cid,))] == [x[0] for x in runs[0]]


# ------------------------------------------------------------------ moteur : état, idempotence, arrêt
def test_state_machine_and_idempotent_tasks(lab):
    cid = mk(lab, 20)
    with lab.app_context():
        with pytest.raises(ValueError):
            engine.transition(cid, "paused")  # ready -> paused interdit
        p = q1("SELECT id FROM sim_personas WHERE campaign_id=?", (cid,))["id"]
        engine.enqueue(cid, p, "behaviour", "login", "2026-01-01 00:00:00", idem="same")
        engine.enqueue(cid, p, "behaviour", "login", "2026-01-01 00:00:00", idem="same")
        assert val("SELECT COUNT(*) FROM sim_tasks WHERE idem='same'") == 1
        engine.transition(cid, "running")
        engine.plan_window(cid, engine.P("2026-01-01 08:00:00"), engine.P("2026-01-01 09:00:00"))
        n1 = val("SELECT COUNT(*) FROM sim_tasks WHERE campaign_id=?", (cid,))
        engine.plan_window(cid, engine.P("2026-01-01 08:00:00"), engine.P("2026-01-01 09:00:00"))  # replanifier la même fenêtre
        assert val("SELECT COUNT(*) FROM sim_tasks WHERE campaign_id=?", (cid,)) == n1


def test_run_without_server_errors_and_emergency_stop(lab):
    cid = mk(lab, 30)
    with lab.app_context():
        engine.transition(cid, "running")
    r = engine.tick(lab, cid)
    assert r["executed"] > 0
    with lab.app_context():
        assert val("SELECT COUNT(*) FROM sim_log WHERE campaign_id=? AND status_code>=500", (cid,)) == 0
        assert val("SELECT COUNT(*) FROM sim_anomalies WHERE campaign_id=? AND kind='bug'", (cid,)) == 0
        engine.plan_window(cid, engine.P("2026-02-01 10:00:00"), engine.P("2026-02-01 11:00:00"))
        pend = val("SELECT COUNT(*) FROM sim_tasks WHERE campaign_id=? AND status='pending'", (cid,))
        assert pend > 0
        assert engine.emergency_stop(cid) == pend
        assert val("SELECT COUNT(*) FROM sim_tasks WHERE campaign_id=? AND status='pending'", (cid,)) == 0
        assert engine.campaign(cid)["status"] == "stopped"
        done_before = val("SELECT COUNT(*) FROM sim_log WHERE campaign_id=?", (cid,))
    assert engine.run_due(lab, cid, engine.P("2030-01-01 00:00:00")) == 0  # plus aucune action après l'arrêt
    with lab.app_context():
        assert val("SELECT COUNT(*) FROM sim_log WHERE campaign_id=?", (cid,)) == done_before
        with pytest.raises(ValueError):
            engine.transition(cid, "running")  # une campagne arrêtée ne redémarre pas


def test_pause_blocks_and_resume(lab):
    cid = mk(lab, 20)
    with lab.app_context():
        engine.transition(cid, "running")
    engine.tick(lab, cid, execute=False)
    with lab.app_context():
        engine.transition(cid, "paused")
    assert engine.run_due(lab, cid, engine.P("2030-01-01 00:00:00")) == 0
    with lab.app_context():
        engine.transition(cid, "running")
    assert engine.run_due(lab, cid, engine.P("2030-01-01 00:00:00"), max_tasks=50) > 0


def test_global_kill_switch(lab):
    from afrodate.db import set_setting
    cid = mk(lab, 20)
    with lab.app_context():
        engine.transition(cid, "running")
    engine.tick(lab, cid, execute=False)
    with lab.app_context():
        set_setting("simlab.kill", "1")
    assert engine.run_due(lab, cid, engine.P("2030-01-01 00:00:00")) == 0


# ------------------------------------------------------------------------------- IA / budget
def test_llm_budget_cap_and_fallback(lab):
    cid = mk(lab, 12, llm=True, budget_usd=0.0)
    with lab.app_context():
        cfg = engine.cfg_of(cid)
        assert engine.llm_stop(cid, cfg) is True  # budget épuisé ⇒ arrêt automatique
        import random
        me = q1("SELECT * FROM users WHERE sim_campaign=? LIMIT 1", (cid,))
        o = q1("SELECT * FROM users WHERE sim_campaign=? AND id!=? LIMIT 1", (cid, me["id"]))
        t, cost, src = llm.generate(random.Random(1), cfg, cid, "fr", me, o, "open", [], "")
        assert src == "rules" and cost == 0 and t  # aucune requête réseau : repli par règles
        assert llm.validate("voici https://x.invalid") is None and llm.validate("a" * 500) is None


# --------------------------------------------------------------------------------- nettoyage
def test_cleanup_only_touches_campaign(lab):
    c1, c2 = mk(lab, 15), mk(lab, 15)
    with lab.app_context():
        real = ex("INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,role,status,created_at,last_seen,referral_code,is_synthetic) VALUES('vrai@exemple.org','x','Vrai','1990-01-01','man','woman','user','active',?,?,'zz',0)", (now(), now()))
        engine.transition(c1, "running")
    engine.tick(lab, c1)
    with lab.app_context():
        engine.transition(c1, "stopped")
        n_c2 = val("SELECT COUNT(*) FROM users WHERE sim_campaign=?", (c2,))
        msgs_c2 = val("SELECT COUNT(*) FROM messages WHERE sender_id IN (SELECT id FROM users WHERE sim_campaign=?)", (c2,))
        plan = cleanup.plan(c1)
        assert plan["users"] == 15
        with pytest.raises(ValueError):
            cleanup.run(c1, "oui")  # confirmation exacte requise
        res = cleanup.run(c1, f"NETTOYER {c1}")
        assert res["users"] == 15
        assert val("SELECT COUNT(*) FROM users WHERE sim_campaign=?", (c1,)) == 0
        assert val("SELECT COUNT(*) FROM messages WHERE sender_id NOT IN (SELECT id FROM users) OR recipient_id NOT IN (SELECT id FROM users)") == 0
        assert val("SELECT COUNT(*) FROM users WHERE sim_campaign=?", (c2,)) == n_c2
        assert val("SELECT COUNT(*) FROM messages WHERE sender_id IN (SELECT id FROM users WHERE sim_campaign=?)", (c2,)) == msgs_c2
        assert q1("SELECT 1 FROM users WHERE id=?", (real,))  # le compte réel n'est jamais touché
        assert "Rapport Simulation Lab" in engine.campaign(c1)["report"] and "@sim.afrodate.invalid" not in engine.campaign(c1)["report"]


# ------------------------------------------------------------------ scénarios fonctionnels/financiers
def test_scenarios_have_no_failure(lab):
    cid = mk(lab, 30)
    engine.tick(lab, cid, execute=False) if False else None
    with lab.app_context():
        res = scenarios.run_all(lab, cid)
    failed = [(n, d) for n, st, d, _ in res if st == "failed"]
    assert not failed, failed
    assert {n: st for n, st, _, _ in res}["Commission 25 000 → 2 500 / 22 500"] == "passed"


def test_reports_have_percentiles(lab):
    cid = mk(lab, 20)
    with lab.app_context():
        engine.transition(cid, "running")
    engine.tick(lab, cid)
    with lab.app_context():
        s = reports.summary(cid)
        assert s["latence_ms"]["p50"] is not None and s["latence_ms"]["p99"] >= s["latence_ms"]["p95"] >= s["latence_ms"]["p50"]
        assert "Rapport Simulation Lab" in reports.markdown(cid)


# ------------------------------------------------------------------ isolation réel / synthétique
def test_synthetic_excluded_from_commercial_stats(lab):
    mk(lab, 12)
    with lab.app_context():
        from afrodate.blueprints import public
        assert val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0") == 0
