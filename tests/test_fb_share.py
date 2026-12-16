from afrodate.db import ex, q, q1
from tests.conftest import csrf_of


def _photo(app, uid):
    with app.app_context():
        ex("UPDATE users SET main_photo='x.jpg' WHERE id=?", (uid,))


def test_share_profile_needs_photo_then_pending(app, make_user):
    c, uid = make_user("fb1@t.io", "Awa", gender="woman", seeking="man")
    r = c.get("/me/share-profile")
    assert r.status_code == 302  # pas de photo approuvée
    _photo(app, uid)
    r = c.get("/me/share-profile")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Je cherche un homme" in html and "Femme" in html
    tok = csrf_of(c, "/me/share-profile")
    r = c.post("/me/share-profile", data=dict(csrf_token=tok, body="Appelez-moi au +237 677 12 34 56", consent="1"))
    with app.app_context():
        assert q1("SELECT 1 FROM announcements WHERE kind='profile'") is None  # téléphone refusé
    r = c.post("/me/share-profile", data=dict(csrf_token=tok, body="Femme, 30 ans. Je cherche un homme.", consent="1"))
    with app.app_context():
        a = q1("SELECT * FROM announcements WHERE kind='profile'")
        assert a and a["status"] == "pending" and a["consent"] == 1 and a["image"] == "x.jpg"
    # sans consentement : rien
    r = c.post("/me/share-profile", data=dict(csrf_token=tok, body="Texte"))
    with app.app_context():
        assert len(q("SELECT * FROM announcements")) == 1


def test_short_links_and_admin_integrations(app, make_user):
    adm, aid = make_user("adm@t.io", "Adm", role="admin")
    tok = csrf_of(adm, "/admin/integrations")
    r = adm.get("/admin/integrations")
    assert r.status_code == 200 and "Publiax" in r.get_data(as_text=True) and "OpenRouter" in r.get_data(as_text=True)
    adm.post("/admin/integrations", data=dict(csrf_token=tok, act="short_new", url="https://example.org/x", code="promo1"))
    c = app.test_client()
    r = c.get("/s/promo1")
    assert r.status_code == 302 and r.headers["Location"] == "https://example.org/x"
    with app.app_context():
        assert q1("SELECT clicks FROM short_links WHERE code='promo1'")["clicks"] == 1
    assert c.get("/s/inconnu").status_code == 404
    # la clé n'est jamais réaffichée
    adm.post("/admin/integrations", data=dict(csrf_token=tok, act="save", **{"publiax.api_key": "SECRET-KEY-123", "publiax.api_url": "https://x.test"}))
    assert "SECRET-KEY-123" not in adm.get("/admin/integrations").get_data(as_text=True)


def test_publish_uses_short_link_and_image(app, make_user, monkeypatch):
    import urllib.request, json
    from afrodate.blueprints.admin import publish_announcement
    from afrodate.db import set_setting
    c, uid = make_user("fb2@t.io", "Awa", gender="woman")
    sent = {}

    class R:
        def read(self): return b"{}"

    def fake(req, timeout=0):
        sent["body"] = req.data.decode()
        return R()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with app.test_request_context():
        set_setting("publiax.api_url", "https://p.test"); set_setting("publiax.api_key", "k", secret=True); set_setting("publiax.publish_path", "/pub")
        set_setting("publiax.payload_template", '{"text":"{text} {link}","media":["{image}"]}')
        aid = ex("INSERT INTO announcements(user_id,title,body,slug,status,consent,image,kind,created_at) VALUES(?,?,?,?,?,1,?,?,?)", (uid, "T", "B", "slugx", "published", "x.jpg", "profile", "2026-01-01 00:00:00"))
        assert publish_announcement(aid)
        body = json.loads(sent["body"])
        assert "/s/" in body["text"] and body["media"][0].endswith("/media/p/x.jpg")


def test_public_profile_link_and_optin(app, make_user):
    c, uid = make_user("pp1@t.io", "Awa Ndiaye", gender="woman", seeking="man")
    with app.app_context():
        code = q1("SELECT referral_code FROM users WHERE id=?", (uid,))["referral_code"]
    anon = app.test_client()
    assert anon.get(f"/p/{code}").status_code == 404  # lien inactif tant que le membre n'a pas accepté
    # OUI sans photo : lien actif, publication en attente de photo
    tok = csrf_of(c, "/dashboard")
    c.post("/me/fb-optin", data=dict(csrf_token=tok, answer="yes"))
    with app.app_context():
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        assert u["fb_optin"] == 1 and u["public_profile"] == 1
        assert q1("SELECT 1 FROM announcements WHERE kind='profile'") is None
    # la photo est approuvée -> la publication part automatiquement en file admin (une seule fois)
    with app.app_context():
        ex("UPDATE users SET main_photo='x.jpg' WHERE id=?", (uid,))
        from afrodate.services import profile_share
        assert profile_share.ensure_profile_post(uid) is True
        assert profile_share.ensure_profile_post(uid) is False
        a = q1("SELECT * FROM announcements WHERE kind='profile'")
        assert a["status"] == "pending" and a["consent"] == 1
    r = anon.get(f"/p/{code}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Awa" in html and "Ndiaye" not in html and "noindex" in r.headers.get("X-Robots-Tag", "")
    assert f"/register?ref={code}" in html
    with anon.session_transaction() as s:
        assert s.get("ref") == code
    # NON : la publication non encore publiée est retirée
    c.post("/me/fb-optin", data=dict(csrf_token=tok, answer="no"))
    with app.app_context():
        assert q1("SELECT 1 FROM announcements WHERE kind='profile'") is None
        assert q1("SELECT fb_optin FROM users WHERE id=?", (uid,))["fb_optin"] == 0


def test_facebook_post_contains_profile_link(app, make_user, monkeypatch):
    import json
    import urllib.request
    from afrodate.blueprints.admin import publish_announcement
    from afrodate.db import set_setting
    c, uid = make_user("pp2@t.io", "Awa", gender="woman")
    with app.app_context():
        ex("UPDATE users SET public_profile=1, fb_optin=1, main_photo='x.jpg' WHERE id=?", (uid,))
        code = q1("SELECT referral_code FROM users WHERE id=?", (uid,))["referral_code"]
    sent = {}

    class R:
        def read(self): return b"{}"

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: (sent.__setitem__("b", req.data.decode()), R())[1])
    with app.test_request_context():
        set_setting("publiax.api_url", "https://p.test"); set_setting("publiax.api_key", "k", secret=True); set_setting("publiax.publish_path", "/pub")
        set_setting("publiax.payload_template", '{"text":"{text}","media":["{image}"]}')  # gabarit SANS {link} : le lien est ajouté d'office
        aid = ex("INSERT INTO announcements(user_id,title,body,slug,status,consent,image,kind,created_at) VALUES(?,?,?,?,?,1,?,?,?)", (uid, "T", "B", "sl1", "published", "x.jpg", "profile", "2026-01-01 00:00:00"))
        assert publish_announcement(aid)
        text = json.loads(sent["b"])["text"]
        assert "/s/" in text
        short = text.split("/s/")[1].split()[0]
        assert q1("SELECT url FROM short_links WHERE code=?", (short,))["url"].endswith(f"/p/{code}")
