import io
import pytest
from PIL import Image
from conftest import csrf_of
from afrodate.db import ex, q1, set_setting, val
from afrodate.services import safety, nsfw, digest, health, referral


@pytest.fixture(autouse=True)
def _s(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def _msg(c, uid, body):
    return c.post(f"/messages/{uid}", data=dict(body=body, csrf_token=csrf_of(c, "/messages")), headers={"X-Requested-With": "fetch"})


def test_contact_detection():
    for t in ("appelle moi au +33 6 12 34 56 78", "ecris sur whatsapp", "va sur www.x.com", "moi@mail.com", "mon snap"):
        assert safety.contact_info(t), t
    assert not safety.contact_info("Bonjour, comment vas-tu ?")


def test_contact_blocked_until_reply_and_force_option(app, make_user):
    a, aid = make_user("s1@x.io", "A", gender="man", seeking="woman")
    b, bid = make_user("s2@x.io", "B", gender="woman", seeking="man")
    r = _msg(a, bid, "mon numéro +33 6 12 34 56 78")
    assert r.status_code == 400, r.data
    with app.app_context():
        assert val("SELECT COUNT(*) FROM messages WHERE sender_id=?", (aid,)) == 0
        set_setting("safety.contact_block", "0")  # option de secours
    assert _msg(a, bid, "mon numéro +33 6 12 34 56 78").status_code == 200
    with app.app_context():
        set_setting("safety.contact_block", "1")


def test_repeat_scam_creates_priority_report(app, make_user):
    a, aid = make_user("sc@x.io", "Sc")
    with app.app_context():
        for i in range(3):
            ex("INSERT INTO messages(sender_id,recipient_id,body,created_at,flagged) VALUES(?,?,?,?,1)", (aid, 999, "x", "2999-01-01 00:00:00"))
        assert safety.register_scam_flag(aid) is True
        assert safety.register_scam_flag(aid) is False  # une seule fois
        assert q1("SELECT 1 FROM reports WHERE reason='scam_repeat' AND target_id=?", (aid,))


def test_nsfw_prescreen_orders_queue(app):
    def img(color):
        b = io.BytesIO(); Image.new("RGB", (200, 200), color).save(b, "JPEG"); return b.getvalue()
    assert nsfw.local_score(img((120, 120, 255))) == 0          # image sans peau
    assert nsfw.local_score(img((200, 140, 120))) >= 40         # presque toute l'image « peau »
    with app.app_context():
        assert nsfw.external_score(b"x") is None                    # pas de service configuré : rien d'inventé


def test_digest_unread_once_and_force(app, make_user):
    a, aid = make_user("d1@x.io", "A")
    b, bid = make_user("d2@x.io", "B")
    with app.app_context():
        ex("INSERT INTO messages(sender_id,recipient_id,body,created_at) VALUES(?,?,?,?)", (aid, bid, "salut", __import__("afrodate.db", fromlist=["now"]).now(delta_hours=-3)))
        assert digest.run() >= 1
        assert q1("SELECT 1 FROM notifications WHERE user_id=? AND kind='digest_unread'", (bid,))
        assert digest.run() == 0           # délai de 3 jours respecté
        assert digest.run(force=True) >= 1  # option de secours


def test_health_and_admin_page(app, make_user):
    make_user("h1@x.io", "H")
    with app.app_context():
        s = health.snapshot()
        assert s["threshold"] == 1000 and "advice" not in s and health.advice(s)


def test_referral_leaderboard_and_share(app, make_user):
    a, aid = make_user("l1@x.io", "Alice Z")
    b, bid = make_user("l2@x.io", "Bob")
    with app.app_context():
        ex("UPDATE users SET referred_by=? WHERE id=?", (aid, bid))
        lb = referral.leaderboard()
        assert lb and lb[0]["name"] == "Alice" and lb[0]["n"] == 1
    r = a.get("/me/referral")
    assert r.status_code == 200 and b"wa.me" in r.data and "Meilleurs parrains".encode() in r.data


def test_install_page_and_counter(app, make_user):
    c = app.test_client()
    r = c.get("/installer")
    assert r.status_code == 200 and b"instbtn" in r.data
    tok = csrf_of(c, "/installer")
    h = {"X-CSRF-Token": tok}
    assert c.post("/app/installed", json=dict(dev="abcdef123456", how="event"), headers=h).status_code == 200
    assert c.post("/app/installed", json=dict(dev="abcdef123456", how="standalone"), headers=h).status_code == 200  # même appareil : pas de doublon
    assert c.post("/app/installed", json=dict(dev="x"), headers=h).status_code == 400
    with app.app_context():
        assert val("SELECT COUNT(*) FROM app_installs") == 1
        assert health.snapshot()["installs"] == 1
