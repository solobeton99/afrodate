"""Inscription en une étape, profil progressif, accords séparés, hors ligne, entonnoir et suivi publicitaire."""
import io
import json

import pytest

from afrodate.db import ex, now, q, q1, set_setting, val
from conftest import csrf_of

FB = "Mozilla/5.0 (Linux; Android 13; TECNO KI5k; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0 Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/480.0;]"
CHROME = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Mobile Safari/537.36"
GOOD = dict(display_name="Awa", email="awa@x.org", birth_d="5", birth_m="3", birth_y="1995", password="motdepasse1", terms="1")


def post(c, ua=CHROME, path="/register", ip=None, **kw):
    d = {**GOOD, **kw}
    h = {"User-Agent": ua, **({"X-Forwarded-For": ip} if ip else {})}
    r = c.get("/register", headers=h)
    import re
    d["csrf_token"] = re.search(r'name="csrf" content="([^"]+)"', r.get_data(as_text=True)).group(1)
    return c.post("/register", data={k: v for k, v in d.items() if v is not None}, headers=h)


def events(app, name=None):
    with app.app_context():
        return [r["event"] for r in q("SELECT event FROM funnel_events ORDER BY id")] if not name else q("SELECT * FROM funnel_events WHERE event=? ORDER BY id", (name,))


def test_one_step_signup_with_only_essentials(app, client):
    h = client.get("/register").get_data(as_text=True)
    for absent in ('name="gender"', 'name="country"', 'name="wa_number"', 'name="photo"', 'name="marital"'):
        assert absent not in h
    assert "Aucune carte bancaire" in h and h.count(" checked") == 0  # aucune case pré-cochée
    r = post(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/onboarding")
    with app.app_context():
        u = q1("SELECT * FROM users WHERE email='awa@x.org'")
        assert u["birthdate"] == "1995-03-05" and u["gender"] is None and u["terms_at"]
        assert not u["newsletter"] and u["fb_optin"] is None and not u["public_profile"] and not u["identity_verified"] and not u["email_verified"]
        assert {(c["kind"], c["granted"]) for c in q("SELECT * FROM consents WHERE user_id=?", (u["id"],))} == {("terms", 1), ("marketing", 0)}
        assert "/verify-email/" in q1("SELECT body FROM outbox WHERE target='awa@x.org'")["body"]
    assert client.get("/me").status_code == 200  # connecté directement
    assert client.get("/discover").headers["Location"].endswith("/onboarding?step=you")


def test_separate_consents_and_withdrawal(app, client):
    post(client, marketing="1", social="1")
    with app.app_context():
        u = q1("SELECT * FROM users WHERE email='awa@x.org'")
        assert u["newsletter"] == 1 and u["fb_optin"] == 1 and u["public_profile"] == 1
        uid = u["id"]
    t = csrf_of(client, "/me/settings")
    client.post("/me/settings", data=dict(csrf_token=t, section="news", has_social="1"))
    with app.app_context():
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        assert u["newsletter"] == 0 and u["fb_optin"] == 0
        assert [c["granted"] for c in q("SELECT granted FROM consents WHERE user_id=? AND kind='marketing' ORDER BY id", (uid,))] == [1, 0]


@pytest.mark.parametrize("kw,code", [(dict(birth_y="2015"), "underage"), (dict(birth_d="31", birth_m="2"), "birth_invalid"), (dict(birth_d=None), "birth_invalid"), (dict(password="abc"), "password_short"),
                                     (dict(terms=None), "terms"), (dict(email="nope"), "email_invalid"), (dict(email=""), "email_missing"), (dict(display_name="A"), "name_missing"), (dict(site_web="http://x"), "bot")])
def test_errors_are_explained_and_logged_without_values(app, client, kw, code):
    r = post(client, **kw)
    assert r.status_code == 400
    h = r.get_data(as_text=True)
    if code not in ("name_missing", "bot"):
        assert 'value="Awa"' in h  # les réponses restent dans le formulaire
    assert "motdepasse1" not in h
    ev = events(app, "registration_error")
    assert [e["detail"] for e in ev] == [code]
    assert "awa" not in json.dumps([dict(e) for e in ev], default=str).lower()
    with app.app_context():
        assert not val("SELECT COUNT(*) FROM users WHERE email='awa@x.org'")


def test_expired_session_keeps_answers(app, client):
    r = client.post("/register", data=GOOD)
    h = r.get_data(as_text=True)
    assert r.status_code == 400 and 'value="awa@x.org"' in h and "restée ouverte trop longtemps" in h
    with app.app_context():
        assert not val("SELECT COUNT(*) FROM users WHERE email='awa@x.org'")
    assert client.post("/me/settings", data={"section": "news"}).status_code == 400  # partout ailleurs la protection reste stricte


def test_shared_mobile_ip_does_not_block_neighbours(app):
    """Dix personnes derrière la même adresse d'opérateur, avec le même Chrome Android, doivent toutes pouvoir s'inscrire."""
    for i in range(10):
        assert post(app.test_client(), ip="41.202.1.1", email=f"p{i}@x.org").status_code == 302, i


def test_same_device_still_limited(app):
    c = app.test_client()
    for i in range(3):
        assert post(c, email=f"d{i}@x.org").status_code == 302
        with c.session_transaction() as s:
            s.pop("sid")
    r = post(c, email="d9@x.org")
    assert r.status_code == 400 and "Trop d" in r.get_data(as_text=True)


def test_onboarding_steps_skip_and_finish(app, client):
    post(client)
    def go(**d):
        return client.post("/onboarding", data=dict(csrf_token=csrf_of(client, "/onboarding"), **d))
    h = client.get("/onboarding").get_data(as_text=True)
    assert 'value="you"' in h and "Passer cette étape" not in h and 'role="progressbar"' in h
    assert go(step="you", gender="woman", skip="1").status_code == 400  # réponse nécessaire
    assert go(step="you", gender="woman", seeking="man").headers["Location"].endswith("step=place")
    assert go(step="place", country="ZZ").status_code == 400
    assert go(step="place", country="CM", city="Douala").headers["Location"].endswith("step=photo")
    assert client.get("/discover").status_code == 200  # utilisable avant la fin
    from test_flow import img_bytes
    r = client.post("/onboarding", data=dict(csrf_token=csrf_of(client, "/onboarding"), step="photo", photo=(img_bytes(), "a.jpg")), content_type="multipart/form-data")
    assert r.headers["Location"].endswith("step=goals")
    for s, n in (("goals", "bio"), ("bio", "whatsapp"), ("whatsapp", "verify")):
        assert go(step=s, skip="1").headers["Location"].endswith("step=" + n)
    h = client.get("/onboarding?step=verify").get_data(as_text=True)
    assert "Profil non vérifié" in h
    assert go(step="verify").headers["Location"].endswith("/discover")
    ev = events(app)
    for e in ("register_page_view", "registration_submitted", "registration_completed", "onboarding_started", "onboarding_completed", "first_photo_uploaded"):
        assert ev.count(e) == 1, e
    with app.app_context():
        u = q1("SELECT * FROM users WHERE email='awa@x.org'")
        assert u["onboarded_at"] and u["city"] == "Douala" and not u["photo_verified"] and u["main_photo"] is None  # photo en attente de modération


def test_google_account_must_confirm_age_before_counting(app, client):
    with app.app_context():
        client.get("/")
        uid = ex("INSERT INTO users(email,display_name,oauth_provider,oauth_id,email_verified,referral_code,created_at) VALUES('g@x.org','Gil','google','1',1,'gg1',?)", (now(),))
        ex("INSERT INTO user_sessions(token,user_id,created_at,last_seen) VALUES('tk',?,?,?)", (uid, now(), now()))
    with client.session_transaction() as s:
        s["sid"] = "tk"
    assert client.get("/me").headers["Location"].endswith("/onboarding")
    assert "registration_completed" not in events(app)
    t = csrf_of(client, "/onboarding")
    assert client.post("/onboarding", data=dict(csrf_token=t, step="birth", birth_d="1", birth_m="1", birth_y="2014", terms="1")).status_code == 400
    assert client.post("/onboarding", data=dict(csrf_token=t, step="you", gender="man", seeking="woman")).status_code == 400  # impossible de contourner l'âge
    assert client.post("/onboarding", data=dict(csrf_token=t, step="birth", birth_d="1", birth_m="1", birth_y="1990", terms="1")).headers["Location"].endswith("step=you")
    assert events(app).count("registration_completed") == 1


def test_facebook_browser_proposes_email_first(client):
    client.get("/?utm_source=fb&utm_campaign=c1", headers={"User-Agent": FB})
    h = client.get("/register", headers={"User-Agent": FB}).get_data(as_text=True)
    assert 'href="/auth/google"' not in h and "intent://" in h and "utm_campaign%3Dc1" in h.replace("=", "%3D") and "Ouvrir dans Chrome" in h
    r = client.get("/auth/google", headers={"User-Agent": FB})
    assert r.status_code == 302
    assert 'href="/auth/google"' in client.get("/register", headers={"User-Agent": CHROME}).get_data(as_text=True)


def test_offline_page_is_neutral_and_not_counted(app, make_user):
    c, uid = make_user("off@x.org", name="Secretnom")
    h = c.get("/offline").get_data(as_text=True)
    assert "Secretnom" not in h and "csrf" not in h and "Réessayer" in h
    with app.app_context():
        assert not val("SELECT COUNT(*) FROM pageviews WHERE path='/offline'")
    sw = c.get("/sw.js").get_data(as_text=True)
    assert "__V__" not in sw and "afd-v1" not in sw
    r = c.post("/t/e", data={"e": "offline_page_view", "d": "reseau"}, headers={"User-Agent": CHROME})
    assert r.status_code == 204 and events(app, "offline_page_view")[0]["detail"] == "reseau"
    c.post("/t/e", data={"e": "registration_completed"}, headers={"User-Agent": CHROME})  # le navigateur ne peut pas inventer une inscription
    assert not events(app, "registration_completed")
    assert c.post("/t/e", data={"e": "offline_page_view"}, headers={"Origin": "https://autre.site"}).status_code == 403


def test_private_pages_never_cached(client, make_user):
    assert "no-store" in client.get("/register").headers["Cache-Control"] and "no-store" in client.get("/login").headers["Cache-Control"]
    c, _u = make_user("cache@x.org")
    assert "no-store" in c.get("/discover").headers["Cache-Control"]
    assert "immutable" in client.get("/static/css/app.css?v=1").headers["Cache-Control"]


def test_public_members_need_real_consent(app, client, make_user):
    ids = {}
    for k in ("ok", "ferme", "demo", "sim", "admin"):
        _c, ids[k] = make_user(f"{k}@{'demo.afrodate.org' if k == 'demo' else 'x.org'}", name="Nom" + k)
    with app.app_context():
        ex("UPDATE users SET public_profile=1, main_photo='a.jpg', bio='Appelle +237 699 00 11 22 ou awa@mail.com wa.me/2376' WHERE id!=?", (ids["ferme"],))
        ex("UPDATE users SET main_photo='a.jpg' WHERE id=?", (ids["ferme"],))
        ex("UPDATE users SET is_synthetic=1 WHERE id=?", (ids["sim"],))
        ex("INSERT INTO audit_log(action,target,created_at) VALUES('user.create_assisted',?,?)", (str(ids["admin"]), now()))
        code = q1("SELECT referral_code FROM users WHERE id=?", (ids["ok"],))["referral_code"]
    for path in ("/", "/apercu"):
        h = client.get(path).get_data(as_text=True)
        assert "Nomok" in h, path
        assert not any("Nom" + k in h for k in ("ferme", "demo", "sim", "admin")), path
        assert f"/register?ref={code}" in h
    h = client.get(f"/p/{code}").get_data(as_text=True)
    assert "699" not in h and "awa@mail.com" not in h and "wa.me/2376" not in h


def test_funnel_report_attribution_and_admin(app, make_user):
    for i in range(4):
        c = app.test_client()
        c.get("/?utm_source=fb&utm_medium=paid&utm_campaign=cam1", headers={"User-Agent": FB, "CF-IPCountry": "CM"})
        if i < 2:
            c.post("/t/e", data={"e": "signup_button_clicked"}, headers={"User-Agent": FB, "CF-IPCountry": "CM"})
            c.get("/register", headers={"User-Agent": FB, "CF-IPCountry": "CM"})
        if i == 0:
            assert post(c, ua=FB, email="fun@x.org").status_code == 302
            c.get("/onboarding", headers={"User-Agent": FB})
    app.test_client().get("/", headers={"User-Agent": "facebookexternalhit/1.1"})  # robot
    app.test_client().get("/", headers={"User-Agent": CHROME, "Sec-Purpose": "prefetch"})
    from afrodate.services import funnel
    with app.app_context():
        r = funnel.report(7)
        s = {x["key"]: x for x in r["steps"]}
        assert s["homepage_view"]["visitors"] == 4 and s["signup_button_clicked"]["visitors"] == 2 and s["registration_completed"]["visitors"] == 1
        assert s["signup_button_clicked"]["drop"] == 50.0 and r["conversion"] == 25.0
        u = next(x for x in r["cuts"]["utm"] if x["key"] == "cam1")
        assert u["visitors"] == 4 and u["completed"] == 1  # la campagne suit jusqu'au compte créé
        assert r["cuts"]["browser"][0]["key"] == "Facebook (intégré)"
        assert funnel.report(7, country="fr")["entries"] == 0 and funnel.report(7, start="2020-01-01", end="2020-02-01")["entries"] == 0
    a, _uid = make_user("adm@x.org", role="admin")
    h = a.get("/admin/funnel?days=7&utm=cam1").get_data(as_text=True)
    assert "Bouton d&#39;inscription touché" in h and "cam1" in h
    assert a.get("/admin/funnel?format=csv").status_code == 200
    m, _u = make_user("nor@x.org")
    assert m.get("/admin/funnel").status_code == 403


def test_meta_only_with_consent_and_deduplicated(app, monkeypatch):
    from afrodate.services import metaads
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
        set_setting("meta.pixel_id", "123456"); set_setting("meta.capi_token", "TOK", secret=True)
    c = app.test_client()
    r = c.get("/")
    assert "connect.facebook.net" in r.headers["Content-Security-Policy"] and 'id="adsbar"' in r.get_data(as_text=True)
    post(c, email="non@x.org")
    with app.app_context():
        assert not val("SELECT COUNT(*) FROM capi_queue")  # pas de réponse = pas d'accord
    c = app.test_client()
    c.set_cookie("ads_ok", "1"); c.set_cookie("_fbp", "fb.1.1.2")
    post(c, email="oui@x.org")
    import re
    h = c.get("/onboarding").get_data(as_text=True)
    eid = re.search(r'data-event="([^"]+)"', h).group(1)
    with app.app_context():
        row = q1("SELECT * FROM capi_queue")
        p = json.loads(row["payload"])
        assert p["event_name"] == "CompleteRegistration" and p["event_id"] == eid and p["user_data"]["fbp"] == "fb.1.1.2"
        assert "oui@x.org" not in row["payload"] and "gender" not in row["payload"]
        sent = []
        monkeypatch.setattr(metaads, "_post", lambda e: sent.append(e))
        assert metaads.flush() == 1 and metaads.flush() == 0 and len(sent) == 1
        assert q1("SELECT payload FROM capi_queue")["payload"] is None
    assert "fbpx" not in c.get("/onboarding").get_data(as_text=True)  # une seule fois
    assert "connect.facebook.net" not in c.get("/me").headers["Content-Security-Policy"]  # jamais dans l'espace membre


def test_old_accounts_unchanged(app, make_user):
    c, uid = make_user("vieux@x.org")
    assert c.get("/me").status_code == 200 and c.get("/discover").status_code == 200 and c.get("/onboarding").status_code == 200


def test_terms_already_in_database_are_aligned(app):
    from afrodate import ensure_schema, seed
    with app.app_context():
        ensure_schema(app)
        for slug, old, new in seed.OPTIN_WORDING:
            ex("UPDATE pages SET body=REPLACE(body,?,?) WHERE slug=? AND lang='fr'", (new, old, slug))
        seed.seed_reference()
        for slug, old, new in seed.OPTIN_WORDING:
            b = q1("SELECT body FROM pages WHERE slug=? AND lang='fr'", (slug,))["body"]
            assert new in b and old not in b
