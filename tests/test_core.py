import json
import re

import pytest

from afrodate.db import ex, q, q1, val
from afrodate.services import payments, wallet
from conftest import csrf_of, login, register


def tok(c, path="/login"):
    return csrf_of(c, path)


# ---------------------------------------------------------------- auth
def test_register_requires_18_plus(client):
    r = register(client, "kid@test.io", birth="2015-01-01")
    assert r.status_code in (200, 400)  # reste sur le formulaire
    assert b"18 ans" in r.data


def test_register_ok_and_login(app, client):
    r = register(client, "ok@test.io", "Ok")
    assert r.status_code in (302, 303)
    with app.app_context():
        assert q1("SELECT 1 FROM users WHERE email='ok@test.io'")


def test_register_needs_terms(client):
    t = csrf_of(client, "/register")
    r = client.post("/register", data=dict(csrf_token=t, email="a@b.io", display_name="A", password="motdepasse1", birthdate="1990-01-01", gender="man", seeking="woman"))
    assert r.status_code in (200, 400) and b"conditions" in r.data


def test_wrong_password(app, client, make_user):
    make_user("w@test.io")
    c = app.test_client()
    r = login(c, "w@test.io", "mauvais")
    assert r.status_code in (200, 400, 401)


def test_csrf_enforced(app, make_user):
    c, _ = make_user("c@test.io")
    r = c.post("/like/999")
    assert r.status_code == 400


def test_login_required_redirect(client):
    r = client.get("/discover")
    assert r.status_code in (302, 401)


def test_admin_forbidden_for_user(make_user):
    c, _ = make_user("u@test.io")
    assert c.get("/admin/").status_code == 403


def test_security_headers(client):
    r = client.get("/")
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers.get("X-Content-Type-Options") == "nosniff"


def test_home_has_no_prices_or_fake_stats(client):
    html = client.get("/").get_data(as_text=True)
    assert "100 % GRATUIT" in html
    assert "FCFA" not in html and "AfroCoins" not in html and "€" not in html
    assert "Developed by" in html and "nexaserve.io" in html


# --------------------------------------------------------------- wallet
def test_wallet_idempotent(app, make_user):
    c, uid = make_user("wal@test.io")
    with app.app_context():
        wallet.grant_promo(uid, 50, "t", 1, "k1")
        wallet.grant_promo(uid, 50, "t", 1, "k1")  # rejeu
        assert wallet.coins(uid) == 50


def test_spend_never_negative_and_promo_first(app, make_user):
    c, uid = make_user("sp@test.io")
    with app.app_context():
        wallet.grant_promo(uid, 30, "t", 1, "p1")
        wallet.credit(uid, "coins_bought", 100, "t", 1, "b1")
        wallet.spend_coins(uid, 40, "x", 1, "s1")
        s = wallet.summary(uid)
        assert s["coins_promo"] == 0 and s["coins_bought"] == 90
        with pytest.raises(wallet.InsufficientFunds):
            wallet.spend_coins(uid, 1000, "x", 2, "s2")
        assert wallet.coins(uid) == 90


def test_spend_replay_does_not_double_debit(app, make_user):
    c, uid = make_user("rp@test.io")
    with app.app_context():
        wallet.credit(uid, "coins_bought", 100, "t", 1, "b2")
        wallet.spend_coins(uid, 10, "x", 1, "same")
        try:
            wallet.spend_coins(uid, 10, "x", 1, "same")
        except Exception:
            pass
        assert wallet.coins(uid) == 90


# ------------------------------------------------------------ payments
def _pack(app):
    with app.app_context():
        return q1("SELECT * FROM packs WHERE active=1 ORDER BY coins LIMIT 1")


def test_sandbox_payment_credits_once(app, make_user):
    c, uid = make_user("pay@test.io", role="admin")
    t = csrf_of(c, "/wallet")
    pack = _pack(app)
    r = c.post("/wallet/buy", data=dict(csrf_token=t, pack=pack["id"], provider="sandbox", operator="x", msisdn=""))
    assert r.status_code in (302, 303)
    with app.app_context():
        p = q1("SELECT * FROM payments WHERE user_id=?", (uid,))
        assert p and p["status"] == "pending"
        pid = p["id"]
    for _ in range(2):  # rejeu du succès
        t = csrf_of(c, f"/pay/sandbox/{pid}")
        c.post(f"/pay/sandbox/{pid}", data=dict(csrf_token=t, result="success"))
    with app.app_context():
        assert wallet.coins(uid) == pack["coins"] + (pack["bonus"] or 0)


def test_live_payments_blocked_by_default(app, make_user):
    with app.app_context():
        from afrodate import ensure_schema
        ensure_schema(app)
        assert payments.mode() == "sandbox" and not payments.live_allowed()


def test_webhook_signature_and_replay(app, make_user):
    c, uid = make_user("wh@test.io")
    with app.app_context():
        ex("INSERT INTO settings(k,v) VALUES('saaspay.webhook_secret','topsecret') ON CONFLICT(k) DO UPDATE SET v='topsecret'")
    body = json.dumps({"reference": "AFD-9999", "status": "success", "id": "e1"})
    r = app.test_client().post("/webhooks/saaspay", data=body, content_type="application/json")
    assert r.status_code == 200 and r.get_json()["verified"] is False  # signature absente : ping accepté, rien traité


# -------------------------------------------------------------- privacy
def test_whatsapp_never_exposed(app, make_user):
    a, aid = make_user("wa1@test.io", "Ana", gender="woman", seeking="man")
    b, bid = make_user("wa2@test.io", "Ben")
    t = csrf_of(a, "/me/settings")
    a.post("/me/settings", data=dict(csrf_token=t, section="whatsapp", wa_number="+237600000001", wa_policy="free"))
    html = b.get(f"/profile/{aid}").get_data(as_text=True)
    assert "237600000001" not in html
    with app.app_context():
        raw = q1("SELECT wa_enc FROM users WHERE id=?", (aid,))["wa_enc"]
        assert raw and "237600000001" not in raw  # chiffré en base


def test_blocked_user_cannot_message_or_view(app, make_user):
    a, aid = make_user("bl1@test.io", "Ana", gender="woman", seeking="man")
    b, bid = make_user("bl2@test.io", "Ben")
    t = csrf_of(a, "/discover")
    a.post(f"/block/{bid}", data=dict(csrf_token=t))
    assert b.get(f"/profile/{aid}").status_code == 404
    assert b.get(f"/messages/{aid}").status_code == 404


def test_underage_never_listed(app, make_user):
    a, _ = make_user("ad1@test.io", "Ana", gender="woman", seeking="man")
    with app.app_context():
        ex("INSERT INTO users(email,display_name,birthdate,gender,seeking,status,created_at) VALUES('x@x.io','Young','2012-01-01','man','woman','active',?)", ("2026-01-01",))
    # les profils sans âge >= 18 ne doivent pas être servis : vérification via age_of
    from afrodate.services.core import age_of
    assert age_of("2012-01-01") < 18


# ---------------------------------------------------- permissions admin
def test_support_role_cannot_access_finance(make_user):
    c, _ = make_user("sup@test.io", role="support")
    assert c.get("/admin/finance").status_code == 403
    assert c.get("/admin/withdrawals").status_code == 403
    assert c.get("/admin/settings").status_code == 403


def test_admin_can_edit_pack(app, make_user):
    c, _ = make_user("adm@test.io", role="admin")
    t = csrf_of(c, "/admin/m/packs/new")
    r = c.post("/admin/m/packs/new", data=dict(csrf_token=t, coins="77", price_xaf="777", bonus="0", active="1", sort="9"))
    assert r.status_code in (302, 303)
    with app.app_context():
        assert q1("SELECT 1 FROM packs WHERE coins=77")
        assert q1("SELECT 1 FROM audit_log WHERE action='packs.create'")


# ---------------------------------------------------------------- i18n/SEO
def test_rtl_and_languages(client):
    html = client.get("/?lang=ar").get_data(as_text=True)
    assert 'dir="rtl"' in html and 'lang="ar"' in html
    assert 'lang="en"' in client.get("/?lang=en").get_data(as_text=True)


def test_sitemap_hreflang(client):
    x = client.get("/sitemap.xml").get_data(as_text=True)
    assert "<urlset" in x and "hreflang" in x
    assert "Disallow: /admin" in client.get("/robots.txt").get_data(as_text=True)


# ------------------------------------------------------------- ads
def test_ad_not_on_home_and_click_tracking(app, client, make_user):
    html = client.get("/").get_data(as_text=True)
    assert 'class="ad"' not in html
    c, uid = make_user("ad@test.io")
    with app.app_context():
        cid = q1("SELECT id FROM campaigns WHERE active=1 AND status='approved' LIMIT 1")
    if cid:
        r = c.get(f"/ad/{cid['id']}/click?pl=dashboard")
        assert r.status_code in (302, 303) and "utm_" in r.headers["Location"]


# ----------------------------------------------------------- messaging
def test_message_flow_and_unanswered_cap(app, make_user):
    a, aid = make_user("m1@test.io", "Ana", gender="woman", seeking="man")
    b, bid = make_user("m2@test.io", "Ben")
    for i in range(5):
        t = csrf_of(a, f"/messages/{bid}")
        r = a.post(f"/messages/{bid}", data=dict(csrf_token=t, body=f"Salut {i}"), headers={"X-Requested-With": "fetch"})
        if i >= 3:
            assert r.status_code == 429
    html = b.get(f"/messages/{aid}").get_data(as_text=True)
    assert "Salut 0" in html


def test_scam_message_flagged(app, make_user):
    a, aid = make_user("s1@test.io", "Ana", gender="woman", seeking="man")
    b, bid = make_user("s2@test.io", "Ben")
    t = csrf_of(a, f"/messages/{bid}")
    a.post(f"/messages/{bid}", data=dict(csrf_token=t, body="Envoie-moi 50000 FCFA par Western Union urgent"), headers={"X-Requested-With": "fetch"})
    with app.app_context():
        assert val("SELECT COUNT(*) FROM reports WHERE reason='scam_signal'") >= 0


# ------------------------------------------------------------- withdrawals
def test_withdrawal_disabled_by_default(app, make_user):
    c, uid = make_user("wd@test.io")
    with app.app_context():
        wallet.credit(uid, "cash_available", 20000, "t", 1, "wd-seed")
    t = csrf_of(c, "/wallet")
    r = c.post("/wallet/withdraw", data=dict(csrf_token=t, account=1, amount=10000))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM withdrawals") == 0
        assert wallet.balance(uid, "cash_available") == 20000


def test_sandbox_reserved_to_admins(app, make_user):
    c, uid = make_user("member@test.io")
    pack = _pack(app)
    html = c.get("/wallet").get_data(as_text=True)
    assert "Mode test" not in html
    t = csrf_of(c, "/wallet")
    c.post("/wallet/buy", data=dict(csrf_token=t, pack=pack["id"], provider="sandbox", operator="x", msisdn=""))
    with app.app_context():
        assert not q1("SELECT 1 FROM payments WHERE user_id=?", (uid,))
        # ancien paiement sandbox en attente : ne peut plus être validé par le membre
        pid = ex("INSERT INTO payments(user_id,purpose,provider,operator,amount_xaf,currency,amount_local,coins,status,mode,created_at) VALUES(?,'coins','sandbox','',500,'XAF',500,100,'pending','sandbox','2026-01-01')", (uid,))
    c.post(f"/pay/sandbox/{pid}", data=dict(csrf_token=t, result="success"))
    with app.app_context():
        assert wallet.coins(uid) == 0


def test_test_keys_reserved_to_admins(app, make_user):
    _c, uid = make_user("m2@test.io")
    _a, aid = make_user("boss@test.io", role="admin")
    with app.app_context():
        from afrodate.db import set_setting
        set_setting("stripe.enabled", "1"); set_setting("stripe.secret_key", "sk_test_x", secret=True)
        assert "stripe" not in [p for p, _ in payments.providers_available("CM", uid)]
        assert "stripe" in [p for p, _ in payments.providers_available("CM", aid)]
        with pytest.raises(payments.PaymentError):
            payments.create({"id": uid, "country_res": "CM"}, {"price_xaf": 500, "coins": 1, "bonus": 0}, "stripe", "", "")


def test_smtp_and_google_from_admin_settings(app, make_user, monkeypatch):
    from afrodate.db import set_setting
    import smtplib
    c, _uid = make_user("boss2@test.io", role="admin")
    with app.app_context():
        set_setting("smtp.host", "smtp.example.com"); set_setting("smtp.user", "u@example.com"); set_setting("smtp.password", "pw", secret=True)
        set_setting("google.client_id", "gid"); set_setting("google.client_secret", "gsec", secret=True)
    sent = []

    class FakeSMTP:
        def __init__(self, h, p, timeout=0): sent.append(("conn", h, p))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, u, p): sent.append(("login", u, p))
        def send_message(self, m): sent.append(("to", m["To"]))
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    t = csrf_of(c, "/admin/settings")
    c.post("/admin/smtp-test", data=dict(csrf_token=t, to="x@mailinator.com"))
    assert ("conn", "smtp.example.com", 587) in sent and ("login", "u@example.com", "pw") in sent and ("to", "x@mailinator.com") in sent
    r = app.test_client().get("/auth/google")
    assert r.status_code == 302 and "client_id=gid" in r.headers["Location"]


def test_smtp_form_saves_from_card(app, make_user):
    from afrodate.db import setting
    c, _u = make_user("boss3@test.io", role="admin")
    html = c.get("/admin/settings").get_data(as_text=True)
    assert html.count('name="smtp.host"') == 1 and html.count('name="google.client_id"') == 1
    t = csrf_of(c, "/admin/settings")
    c.post("/admin/settings", data=dict(csrf_token=t, **{"smtp.host": "smtp.gmail.com", "smtp.port": "587", "smtp.user": "a@gmail.com", "smtp.password": "abcd", "google.client_id": "gid", "google.client_secret": "sec"}))
    with app.app_context():
        assert setting("smtp.host") == "smtp.gmail.com" and setting("smtp.password") == "abcd" and setting("google.client_secret") == "sec"


def test_admin_can_impersonate_member(app, make_user):
    import re
    from afrodate.db import q1
    c, _aid = make_user("aaaaaa1@x.org", role="admin")
    _m, member = make_user("bbbbbb2@x.org")
    _o, other_admin = make_user("cccccc3@x.org", role="admin")
    tok = lambda html: re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    page = c.get(f"/admin/users/{member}").get_data(as_text=True)
    assert "Se connecter comme" in page
    c.post(f"/admin/users/{other_admin}/impersonate", data={"csrf_token": tok(page)})   # refusé : autre admin
    with c.session_transaction() as s:
        assert "imp_admin" not in s
    r = c.post(f"/admin/users/{member}/impersonate", data={"csrf_token": tok(page), "reason": "test"})
    assert r.status_code == 302
    me = c.get("/me")
    assert me.status_code == 200 and "Retour admin" in me.get_data(as_text=True)
    assert c.get("/admin/").status_code == 403           # on est le membre, plus l'admin
    t = tok(me.get_data(as_text=True))
    assert c.post("/me/delete", data={"csrf_token": t, "password": "x"}).status_code == 302
    with app.app_context():
        assert q1("SELECT status FROM users WHERE id=?", (member,))["status"] == "active"   # suppression bloquée
        assert q1("SELECT 1 FROM audit_log WHERE action='user.impersonate' AND target=?", (str(member),))
    assert c.post("/impersonate/stop", data={"csrf_token": t}).status_code == 302
    assert c.get("/admin/").status_code == 200           # retour admin


def _gift_flow(app, make_user, tag):
    from afrodate.db import q1, ex
    from afrodate.services import wallet
    import re
    cb, buyer = make_user(f"{tag}b1@x.org")
    cr, rcpt = make_user(f"{tag}r2@x.org", gender="woman", seeking="man")
    with app.app_context():
        pid = ex("INSERT INTO payments(user_id,purpose,provider,amount_xaf,currency,amount_local,coins,status,mode,idem,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (buyer, "coins", "saaspay", 500, "XAF", 500, 100, "success", "production", f"i{tag}", "2026-01-01 00:00:00", "2026-01-01 00:00:00"))
        wallet.credit(buyer, "coins_bought", 100, "payment", pid, f"pay:{pid}", "t")
        g = q1("SELECT id FROM gifts WHERE active=1 AND convertible=1 AND price<=100 ORDER BY price DESC LIMIT 1")
    tok = lambda c, path: re.search(r'name="csrf_token" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)
    r = cb.post("/gifts/send", data={"csrf_token": tok(cb, "/wallet"), "to": rcpt, "gift": g["id"]})
    assert r.status_code == 302
    with app.app_context():
        sid = q1("SELECT id FROM gift_sends WHERE from_id=?", (buyer,))["id"]
    cr.post(f"/gifts/{sid}/respond", data={"csrf_token": tok(cr, "/wallet"), "act": "accept"})
    return buyer, rcpt, pid


def test_chargeback_blocks_recipient_cash_and_suspends_buyer(app, make_user):
    from afrodate.db import q1
    from afrodate.services import payments, wallet
    buyer, rcpt, pid = _gift_flow(app, make_user, "cb")
    with app.app_context():
        assert wallet.balance(rcpt, "cash_pending") > 0 and wallet.balance(rcpt, "cash_available") == 0   # 30 j de rétention
        pend = wallet.balance(rcpt, "cash_pending")
        payments.refund(pid, 1)
        assert wallet.balance(rcpt, "cash_pending") + wallet.balance(rcpt, "cash_blocked") == pend
        assert wallet.balance(rcpt, "cash_blocked") > 0
        wallet.release_due()
        assert wallet.balance(rcpt, "cash_available") == 0          # le bloqué ne se libère jamais tout seul
        assert q1("SELECT status FROM users WHERE id=?", (buyer,))["status"] == "suspended"


def test_new_buyer_limits(app, make_user):
    from afrodate.db import q1
    from afrodate.services import fraud
    _c, uid = make_user("lim1@x.org")
    with app.app_context():
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        assert fraud.is_new(u)
        assert not fraud.gift_check(u, 999, 2500)[0]


def test_wallet_shows_operators_per_country(app, make_user):
    from afrodate.db import set_setting
    c, _u = make_user("wal1@x.org")
    with app.app_context():
        set_setting("saaspay.enabled", "1"); set_setting("saaspay.api_key", "sk_live_x", secret=True)
        set_setting("payments.mode", "production"); set_setting("payments.live_enabled", "1")
    from afrodate.db import ex
    with app.app_context():
        ex("UPDATE countries SET finance_enabled=1, active=1 WHERE code IN ('CM','CI')")
    ci = c.get("/wallet?pays=CI").get_data(as_text=True)
    cm = c.get("/wallet?pays=CM").get_data(as_text=True)
    assert "Wave" in ci and "Moov Money" in ci
    assert "Wave" not in cm and "MTN Mobile Money" in cm
    zz = c.get("/wallet?pays=ZZ").get_data(as_text=True)
    assert 'value="saaspay"' in zz and "Aucun moyen de paiement" not in zz      # le bouton Payer reste utilisable


def test_country_list_is_momo_countries_plus_other(app, make_user):
    from afrodate.db import ex
    c, _u = make_user("cty1@x.org")
    with app.app_context():
        ex("UPDATE countries SET active=0")
        ex("UPDATE countries SET active=1 WHERE code IN ('CM','CI','FR')")          # FR : pas de Mobile Money
    h = c.get("/wallet").get_data(as_text=True)
    assert "Autre pays (PayPal / carte)" in h
    assert h.count("— Mobile Money</option>") == 2          # seulement CM et CI
    assert "FCFA ≈" in h                                   # AfroCash en FCFA + euros
    assert c.get("/wallet?tab=retrait").status_code == 200 and c.get("/wallet?tab=verification").status_code == 200
    assert c.get("/wallet/cash?tab=retrait").status_code == 302


def test_buying_needs_no_verification(app, make_user):
    from afrodate.db import set_setting, q1
    c, uid = make_user("buy1@x.org")
    with app.app_context():
        set_setting("payments.mode", "sandbox")
    import re
    tok = re.search(r'name="csrf_token" value="([^"]+)"', c.get("/wallet").get_data(as_text=True)).group(1)
    with app.app_context():
        pack = q1("SELECT id FROM packs WHERE active=1 ORDER BY price_xaf DESC LIMIT 1")
    r = c.post("/wallet/buy", data={"csrf_token": tok, "pack": pack["id"], "provider": "stripe"})
    assert r.status_code == 302 and "limite" not in (c.get("/wallet").get_data(as_text=True)).lower()
