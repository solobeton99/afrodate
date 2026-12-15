import glob
import json
import os
import sqlite3

from afrodate.db import ex, q1, val
from conftest import csrf_of


def test_seo_jsonld_canonical_and_pages(client):
    h = client.get("/").get_data(as_text=True)
    assert 'application/ld+json' in h and '"Organization"' in h and 'rel="canonical"' in h and "NexaServe Ltd" in h
    ld = h.split('application/ld+json">')[1].split("</script>")[0]
    assert json.loads(ld)["@graph"][0]["name"]


def test_admin_filters_broadcast_backup_restore(app, make_user):
    a, aid = make_user("adm@test.io", "Admin", role="admin")
    u, uid = make_user("mem@test.io", "Kwabena", phone_verified=True)
    with app.app_context():
        ex("UPDATE users SET newsletter=1 WHERE id=?", (uid,))
    assert "Kwabena" in a.get("/admin/users?v=phone").get_data(as_text=True)
    assert "Kwabena" not in a.get("/admin/users?v=suspended").get_data(as_text=True)
    t = csrf_of(a, "/admin/broadcast")
    r = a.post("/admin/broadcast", data=dict(csrf_token=t, subject="Nouveauté", body="Les forums sont ouverts"))
    assert r.status_code == 302
    with app.app_context():
        assert q1("SELECT 1 FROM notifications WHERE user_id=? AND title='Nouveauté'", (uid,))
        # non abonné : rien reçu
        assert not q1("SELECT 1 FROM notifications WHERE user_id=? AND title='Nouveauté'", (aid,))
    assert a.get("/admin/analytics?format=csv").status_code == 200
    # sauvegarde + restauration vérifiée
    from afrodate.blueprints.admin import make_backup
    with app.app_context():
        dst = make_backup()
        n = val("SELECT COUNT(*) FROM users")
    if dst.endswith(".sql"):  # MySQL : restauration réelle dans une base vierge puis comparaison
        import pymysql
        from afrodate.dbmysql import settings_from_env
        c = settings_from_env(os.environ)
        con = pymysql.connect(host=c["host"], port=c["port"], user=c["user"], password=c["password"], autocommit=True)
        cur = con.cursor()
        cur.execute("DROP DATABASE IF EXISTS restore_check")
        cur.execute("CREATE DATABASE restore_check CHARACTER SET utf8mb4")
        cur.execute("USE restore_check")
        for stmt in [x for x in open(dst, encoding="utf8").read().split(";\n") if x.strip()]:
            cur.execute(stmt)
        cur.execute("SELECT COUNT(*) FROM users")
        assert cur.fetchone()[0] == n
        cur.execute("DROP DATABASE restore_check")
        con.close()
    else:
        con = sqlite3.connect(dst)
        assert con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == n
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        con.close()
    # tâche planifiée : ne plante pas et la sauvegarde reste récente
    from afrodate.blueprints.admin import run_jobs
    with app.app_context():
        assert "nettoyage" in run_jobs()


def test_sms_adapter_log_and_missing_keys(app):
    from afrodate import ensure_schema
    from afrodate.services import notify
    with app.app_context():
        ensure_schema(app)
        oid = notify.send_sms("+237600000000", "code 123456")
        assert q1("SELECT status FROM outbox WHERE id=?", (oid,))["status"] == "queued"
        app.config["SMS_PROVIDER"] = "twilio"
        oid = notify.send_sms("+237600000000", "x")
        row = q1("SELECT status, error FROM outbox WHERE id=?", (oid,))
        assert row["status"] == "error" and "Twilio" in row["error"]  # pas de faux succès sans clés
        app.config["SMS_PROVIDER"] = "log"


def test_feed_follow_filter_and_featured(app, make_user):
    a, aid = make_user("fa@test.io", "Alice")
    b, bid = make_user("fb@test.io", "Bob", gender="M", seeking="F")
    t = csrf_of(b, "/community")
    b.post("/community/post", data=dict(csrf_token=t, body="Bonjour la communauté"))
    with app.app_context():
        pid = q1("SELECT id FROM posts WHERE user_id=?", (bid,))["id"]
    ta = csrf_of(a, "/community")
    assert "Bonjour la communauté" not in a.get("/community?f=follow").get_data(as_text=True)
    a.post(f"/follow/{bid}", data=dict(csrf_token=ta))
    assert "Bonjour la communauté" in a.get("/community?f=follow").get_data(as_text=True)
    with app.app_context():
        ex("UPDATE posts SET featured_until='2999-01-01 00:00:00' WHERE id=?", (pid,))
    assert "À la une" in a.get("/community").get_data(as_text=True)
    assert a.get("/discover?mode=list").status_code == 200
