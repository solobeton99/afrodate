import pytest
from conftest import csrf_of
from afrodate.db import q1, val, ex
from afrodate.services import support


@pytest.fixture(autouse=True)
def _s(app):
    from afrodate import ensure_schema
    with app.app_context():
        ensure_schema(app)


def test_kb_answers_and_unknown(app, make_user):
    u, uid = make_user("hb@x.io", "Hb")
    with app.app_context():
        user = q1("SELECT * FROM users WHERE id=?", (uid,))
        t, link = support.answer(user, "Comment recharger mes AfroCoins ?")
        assert t and "Portefeuille" in t
        t, _ = support.answer(user, "xyzzy qwerty blabla inconnu")
        assert t is None  # pas d'IA configurée : on ne devine pas
    r = u.post("/help/ask", json=dict(q="comment fonctionne le parrainage"), headers={"X-CSRF-Token": csrf_of(u, "/messages")})
    assert r.status_code == 200 and r.get_json()["answer"]
    assert u.post("/help/ask", json=dict(q="zzzz qqqq wwww"), headers={"X-CSRF-Token": csrf_of(u, "/messages")}).get_json()["answer"] is None
    with app.app_context():
        assert val("SELECT COUNT(*) FROM help_log WHERE answered=0") >= 1


def test_help_button_present(app, make_user):
    u, _ = make_user("hb2@x.io", "Hb2")
    assert b"helpbtn" in u.get("/messages").data


def test_help_ticket_email_and_link(app, make_user):
    u, uid = make_user("hb3@x.io", "Hb3")
    r = u.post("/help/ticket", json=dict(q="Je n'arrive pas à payer avec mon opérateur"), headers={"X-CSRF-Token": csrf_of(u, "/messages")})
    d = r.get_json()
    assert d["ok"] and d["ref"].startswith("AD-")
    with app.app_context():
        mail = q1("SELECT * FROM outbox WHERE channel='email' AND target='hb3@x.io' ORDER BY id DESC")
        assert d["ref"] in mail["body"] and "/ticket/" in mail["body"]
        t = q1("SELECT * FROM support_tickets WHERE ref=?", (d["ref"],))
        assert t["source"] == "aide" and t["user_id"] == uid


def test_contact_form_anonymous_ticket_token_access_and_reply(app, make_user, ):
    c = app.test_client()
    tok = csrf_of(c, "/contact")
    r = c.post("/contact", data=dict(csrf_token=tok, name="Visiteur", email="vis@x.io", subject="Question", body="Bonjour, une question"))
    assert r.status_code == 302 and "/ticket/AD-" in r.headers["Location"]
    with app.app_context():
        t = q1("SELECT * FROM support_tickets WHERE email='vis@x.io'")
        assert t and q1("SELECT 1 FROM outbox WHERE target='vis@x.io' AND body LIKE ?", (f"%{t['ref']}%",))
        ref, token = t["ref"], t["token"]
    assert c.get(f"/ticket/{ref}?t={token}").status_code == 200
    assert app.test_client().get(f"/ticket/{ref}").status_code == 404                # sans jeton : introuvable
    assert app.test_client().get(f"/ticket/{ref}?t=mauvais").status_code == 404
    # honeypot
    c.post("/contact", data=dict(csrf_token=tok, email="bot@x.io", subject="spam", body="spam spam", website="http://x"))
    with app.app_context():
        assert not q1("SELECT 1 FROM support_tickets WHERE email='bot@x.io'")
        t = q1("SELECT * FROM support_tickets WHERE ref=?", (ref,))
        support.add_message(t, "staff", "Voici la réponse")
        assert q1("SELECT 1 FROM outbox WHERE target='vis@x.io' AND subject LIKE 'Réponse%'")
        assert q1("SELECT status FROM support_tickets WHERE ref=?", (ref,))["status"] == "answered"


def test_admin_pages(app, make_user):
    a, aid = make_user("ad@x.io", "Ad", role="admin")
    for p in ("/admin/tickets", "/admin/help", "/tickets", "/contact"):
        assert a.get(p).status_code == 200, p


def test_admin_block_and_delete(app, make_user):
    a, aid = make_user("ad1@x.io", "Ad", role="admin")
    _, vid = make_user("vic@x.io", "Vic")
    tok = csrf_of(a, "/admin/users")
    r = a.get("/admin/users")
    assert b"Bloquer" in r.data and b"Supprimer" in r.data
    a.post(f"/admin/users/{vid}", data=dict(act="suspend", reason="t", back="list", csrf_token=tok, _csrf=tok))
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (vid,))["status"] == "suspended"
    a.post(f"/admin/users/{vid}", data=dict(act="delete", back="list", csrf_token=tok, _csrf=tok))
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (vid,))["status"] == "deleted"


def test_admin_list_has_login_as(app, make_user):
    a, aid = make_user("ad2@x.io", "Ad2", role="admin")
    _, vid = make_user("v2@x.io", "V2")
    r = a.get("/admin/users")
    assert f"/admin/users/{vid}/impersonate".encode() in r.data


def test_my_photos_page_and_set_main(app, make_user):
    import os
    u, uid = make_user("ph@x.io", "Ph")
    with app.app_context():
        d = os.path.join(app.config["UPLOAD_DIR"], "public"); os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "a.jpg"), "wb").write(b"x")
        pid = ex("INSERT INTO photos(user_id,file,private,status,created_at) VALUES(?,?,0,'ok','2026-01-01')", (uid, "a.jpg"))
        ex("INSERT INTO photos(user_id,file,private,status,created_at) VALUES(?,?,1,'ok','2026-01-01')", (uid, "p.jpg"))
    r = u.get("/me/photos")
    assert b"Tout le monde pourra voir" in r.data and f"/me/photos/{pid}/main".encode() in r.data
    assert b"Personne ne voit ces photos" in u.get("/me/photos?tab=private").data
    tok = csrf_of(u, "/me/photos")
    u.post(f"/me/photos/{pid}/main", data=dict(csrf_token=tok, _csrf=tok))
    with app.app_context():
        assert q1("SELECT main_photo FROM users WHERE id=?", (uid,))["main_photo"] == "a.jpg"
    assert b"/me/photos" in u.get("/me").data


def test_admin_users_list_avatar(app, make_user):
    a, _ = make_user("ad3@x.io", "Ad3", role="admin")
    _, vid = make_user("v3@x.io", "V3")
    with app.app_context():
        ex("UPDATE users SET main_photo='zz.jpg' WHERE id=?", (vid,))
    r = a.get("/admin/users")
    assert b'data-big="/media/p/zz.jpg"' in r.data


def test_admin_users_pagination_and_message(app, make_user):
    a, aid = make_user("ad4@x.io", "Ad4", role="admin")
    _, first = make_user("pg0@x.io", "Pg0")
    with app.app_context():
        ids = [first] + [ex("INSERT INTO users(email,display_name,role,status,created_at) VALUES(?,?,'user','active','2026-01-01')", (f"pg{i}@x.io", f"Pg{i}")) for i in range(1, 27)]
    r1 = a.get("/admin/users")
    assert b"page 1/2" in r1.data and b"Suivant" in r1.data
    r2 = a.get("/admin/users?page=2")
    assert b"page 2/2" in r2.data
    assert r1.data.count(b"/impersonate") == 25
    vid = ids[0]
    assert b"crire" in a.get(f"/admin/users/{vid}/message").data
    tok = csrf_of(a, f"/admin/users/{vid}/message")
    a.post(f"/admin/users/{vid}/message", data=dict(body="Bonjour test", csrf_token=tok, _csrf=tok))
    with app.app_context():
        assert q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=? AND body='Bonjour test'", (aid, vid))
        assert q1("SELECT 1 FROM notifications WHERE user_id=? AND kind='message'", (vid,))


def test_fb_preview_and_photos_main(app, make_user):
    c, uid = make_user("fbp@x.io", "Fbp")
    with app.app_context():
        ex("UPDATE users SET main_photo='zz.jpg', fb_optin=NULL WHERE id=?", (uid,))
    assert b"exactement" in c.get("/me").data and b"/media/p/zz.jpg" in c.get("/me").data
    pg = c.get("/me/photos").data
    assert b"photo de profil actuelle" in pg.lower() and b"/media/p/zz.jpg" in pg


def test_announcement_approve_gives_feedback(app, make_user):
    a, aid = make_user("ad5@x.io", "Ad5", role="admin")
    _, uid = make_user("mm5@x.io", "Mm5")
    with app.app_context():
        an = ex("INSERT INTO announcements(user_id,title,body,template,slug,status,consent,kind,created_at) VALUES(?,?,?,?,?,'pending',1,'profile','2026-01-01')", (uid, "T", "B", "rose", "s5"))
    tok = csrf_of(a, "/admin/moderation")
    r = a.post(f"/admin/moderation/announcement/{an}/approve", data=dict(csrf_token=tok, _csrf=tok), follow_redirects=True)
    assert "Publiax".encode() in r.data


def test_admin_find_box(app, make_user):
    a, _ = make_user("ad6@x.io", "Ad6", role="admin")
    assert b'id="adminfind"' in a.get("/admin/").data


def test_photo_caps_and_camera(app, make_user):
    c, uid = make_user("cap@x.io", "Cap")
    a, _ = make_user("ad7@x.io", "Ad7", role="admin")
    from afrodate.services import photos as ps
    with app.app_context():
        assert ps.cap(q1("SELECT * FROM users WHERE id=?", (uid,)), False) == 10
        for i in range(10):
            ex("INSERT INTO photos(user_id,file,private,status,created_at) VALUES(?,?,0,'ok','2026-01-01')", (uid, f"f{i}.jpg"))
    pg = c.get("/me/photos").data
    assert b"capture=" in pg and b"10 / 10" in pg
    tok = csrf_of(a, "/admin/limits")
    a.post("/admin/limits", data=dict(csrf_token=tok, _csrf=tok, enabled="1", **{"photos.max_public": "3"}))
    with app.app_context():
        assert ps.cap(q1("SELECT * FROM users WHERE id=?", (uid,)), False) == 3


def test_admin_creates_member_profile(app, make_user):
    from afrodate.db import q1
    client, _aid = make_user("adm@x.io", "Adm", role="admin")
    page = client.get("/admin/users/new")
    assert page.status_code == 200
    data = {"csrf_token": csrf_of(client, "/admin/users/new"), "display_name": "Mama Ngo", "birthdate": "1970-05-05", "gender": "woman",
            "seeking": "man", "phone": "+237677000111", "city": "Douala", "country": "CM", "terms": "on", "password": "provisoire1"}
    bad = client.post("/admin/users/new", data={**data, "terms": ""})
    assert bad.status_code == 400
    ok = client.post("/admin/users/new", data=data)
    assert ok.status_code == 200 and b"provisoire1" in ok.data
    with app.app_context():
        u = q1("SELECT * FROM users WHERE phone='+237677000111'")
    assert u and u["display_name"] == "Mama Ngo" and u["role"] == "user"
    assert client.post("/admin/users/new", data=data).status_code == 400  # doublon


def test_admin_adds_photo_and_activates(app, make_user):
    import io
    from PIL import Image
    from afrodate.db import q1, ex
    a, _aid = make_user("adm2@x.io", "Adm2", role="admin")
    _c, uid = make_user("mem2@x.io", "Mem2")
    with app.app_context():
        ex("UPDATE users SET status='paused', email_verified=0 WHERE id=?", (uid,))
    buf = io.BytesIO(); Image.new("RGB", (80, 80), (200, 100, 50)).save(buf, "JPEG"); buf.seek(0)
    tok = csrf_of(a, f"/admin/users/{uid}")
    r = a.post(f"/admin/users/{uid}", data={"csrf_token": tok, "act": "photo", "main": "on", "photo": (buf, "p.jpg")}, content_type="multipart/form-data")
    assert r.status_code in (200, 302)
    r = a.post(f"/admin/users/{uid}", data={"csrf_token": tok, "act": "activate"})
    with app.app_context():
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        ph = q1("SELECT * FROM photos WHERE user_id=?", (uid,))
    assert ph and ph["status"] == "ok" and u["main_photo"]
    assert u["status"] == "active" and u["email_verified"] == 1
