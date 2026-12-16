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


def test_shortio_used_cached_with_fallback_and_never_for_tokens(app, monkeypatch):
    import requests
    from afrodate.db import set_setting
    from afrodate.services import shortlinks, notify
    calls = []

    class Resp:
        def __init__(self, ok=True): self.ok = ok
        def raise_for_status(self):
            if not self.ok: raise RuntimeError("boom")
        def json(self): return {"shortURL": "https://go.afro.test/Ab12"}

    state = {"ok": True}
    monkeypatch.setattr(requests, "post", lambda url, json=None, headers=None, timeout=0: (calls.append((url, json, headers)), Resp(state["ok"]))[1])
    with app.test_request_context():
        from afrodate import ensure_schema
        ensure_schema(app)
        set_setting("shortio.api_key", "sk_test", secret=True); set_setting("shortio.domain", "go.afro.test")
        u = "https://afrodate.org/p/abc123"
        assert shortlinks.shorten(u) == "https://go.afro.test/Ab12"
        assert calls[0][0] == "https://api.short.io/links" and calls[0][1]["originalURL"] == u and calls[0][1]["domain"] == "go.afro.test" and calls[0][2]["Authorization"] == "sk_test"
        assert shortlinks.shorten(u) == "https://go.afro.test/Ab12" and len(calls) == 1  # mis en cache : un seul appel API
        assert shortlinks.shorten("https://go.afro.test/Ab12") == "https://go.afro.test/Ab12"  # déjà court
        # liens de sécurité : jamais raccourcis (le jeton ne passe pas par un tiers)
        for secure in ("https://afrodate.org/reset/TOKEN123", "https://afrodate.org/verify-email/TOK"):
            assert shortlinks.shorten(secure) == secure
        assert len(calls) == 1
        # panne Short.io : repli sur le lien interne, jamais d'erreur
        state["ok"] = False
        out = shortlinks.shorten("https://afrodate.org/register?ref=zz")
        assert "/s/" in out
        # texte sortant : toutes les URL publiques raccourcies, pas celles de sécurité
        state["ok"] = True
        txt = shortlinks.shorten_text("Voir https://afrodate.org/p/abc123, puis https://afrodate.org/reset/T9.")
        assert "https://go.afro.test/Ab12," in txt and "https://afrodate.org/reset/T9." in txt
        oid = notify.send_email("a@b.c", "s", "Mon profil : https://afrodate.org/p/abc123")
        from afrodate.db import q1 as _q1
        assert "go.afro.test/Ab12" in _q1("SELECT body FROM outbox WHERE id=?", (oid,))["body"]
