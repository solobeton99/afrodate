import hashlib, hmac, json, time
import pytest
from afrodate import ensure_schema
from afrodate.db import ex, q1, set_setting, setting
from afrodate.services import payments, wallet


@pytest.fixture(autouse=True)
def _schema(app):
    with app.app_context():
        ensure_schema(app)


def _signup(client, email="p1@t.io"):
    r = client.post("/register", data={"email": email, "password": "Passw0rd!x", "name": "Pay", "birthdate": "1990-01-01", "gender": "man", "seeking": "woman", "country": "CM", "terms": "1", "csrf": ""}, follow_redirects=True)
    return q1("SELECT * FROM users WHERE email=?", (email,))


def test_dev_login_disabled_without_key(client):
    assert client.get("/dev-login/user?key=x").status_code == 404
    assert client.get("/dev-login/admin?key=x").status_code == 404


def test_dev_login_with_key(app):
    app.config["DEV_LOGIN_KEY"] = "k" * 32
    c = app.test_client()
    assert c.get("/dev-login/user?key=bad").status_code == 404
    r = c.get("/dev-login/user?key=" + "k" * 32)
    assert r.status_code == 302
    with app.app_context():
        u = q1("SELECT * FROM users WHERE email='woman@demo.afrodate.org'")
        assert u["gender"] == "woman" and u["role"] == "user" and u["main_photo"]
    assert c.get("/dev-login/admin?key=" + "k" * 32).status_code == 404  # admin désactivé par défaut
    app.config["DEV_LOGIN_ADMIN"] = "1"
    c2 = app.test_client()
    assert c2.get("/dev-login/admin?key=" + "k" * 32).status_code == 302
    assert c2.get("/admin/").status_code == 200
    with app.app_context():
        assert q1("SELECT role FROM users WHERE email='demo-admin@afrodate.org'")["role"] == "admin"
        assert q1("SELECT COUNT(*) c FROM audit_log WHERE action='devlogin.ok'")["c"] == 2


def test_providers_and_guard(app, monkeypatch):
    with app.app_context():
        aid = ex("INSERT INTO users(email,password_hash,display_name,country_res,created_at,role) VALUES('ad@t.io','x','A','CM','2026-01-01','admin')")
        assert ("stripe", "Carte bancaire (Stripe)") not in payments.providers_available("CM", aid)
        set_setting("stripe.enabled", "1"); set_setting("stripe.secret_key", "sk_test_abc", secret=True)
        set_setting("paypal.enabled", "1"); set_setting("paypal.client_id", "cid"); set_setting("paypal.client_secret", "sec", secret=True)
        codes = [c for c, _l in payments.providers_available("CM", aid)]
        assert "stripe" in codes and "paypal" in codes
        # clé RÉELLE sans validation => refus
        set_setting("stripe.secret_key", "sk_live_abc", secret=True)
        pack = {"price_xaf": 6560, "coins": 100, "bonus": 0}
        with pytest.raises(payments.PaymentError):
            payments.create({"id": aid, "country_res": "CM"}, pack, "stripe", "", "")


def test_stripe_flow_and_webhook(app, monkeypatch):
    c = app.test_client()
    with app.app_context():
        set_setting("stripe.enabled", "1"); set_setting("stripe.secret_key", "sk_test_abc", secret=True); set_setting("stripe.webhook_secret", "whsec_x", secret=True)
        uid = ex("INSERT INTO users(email,password_hash,display_name,country_res,created_at,role) VALUES('s@t.io','x','S','CM','2026-01-01','admin')")
        user = q1("SELECT * FROM users WHERE id=?", (uid,))
        calls = []
        monkeypatch.setattr(payments, "_http", lambda m, u, h=None, d=None, timeout=20: (calls.append((m, u, d)) or {"id": "cs_1", "url": "https://checkout.stripe.com/c/pay/cs_1"}))
        pack = {"price_xaf": 6560, "coins": 100, "bonus": 10}
        with app.test_request_context():
            p, url = payments.create(user, pack, "stripe", "", "")
        assert url.startswith("https://checkout.stripe.com") and p["currency"] == "USD" and p["provider_ref"] == "cs_1"
        assert b"client_reference_id=AFD-%d" % p["id"] in calls[0][2]
        cents = int(round(float(p["amount_local"]) * 100))
        ev = {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {"id": "cs_1", "client_reference_id": f"AFD-{p['id']}", "payment_status": "paid", "amount_total": cents, "currency": "usd"}}}
        raw = json.dumps(ev).encode(); t = str(int(time.time()))
        sig = hmac.new(b"whsec_x", t.encode() + b"." + raw, hashlib.sha256).hexdigest()
    assert c.post("/webhooks/stripe", data=raw, headers={"Stripe-Signature": f"t={t},v1=bad"}).status_code == 401
    assert c.post("/webhooks/stripe", data=raw, headers={"Stripe-Signature": f"t={t},v1={sig}"}).status_code == 200
    assert c.post("/webhooks/stripe", data=raw, headers={"Stripe-Signature": f"t={t},v1={sig}"}).status_code == 200  # rejeu
    with app.app_context():
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "success"
        assert wallet.balance(uid, "coins_bought") == 110  # crédité UNE seule fois


def test_stripe_amount_mismatch_never_credits(app, monkeypatch):
    c = app.test_client()
    with app.app_context():
        set_setting("stripe.enabled", "1"); set_setting("stripe.secret_key", "sk_test_abc", secret=True); set_setting("stripe.webhook_secret", "whsec_x", secret=True)
        uid = ex("INSERT INTO users(email,password_hash,display_name,country_res,created_at,role) VALUES('m@t.io','x','M','CM','2026-01-01','admin')")
        user = q1("SELECT * FROM users WHERE id=?", (uid,))
        monkeypatch.setattr(payments, "_http", lambda *a, **k: {"id": "cs_2", "url": "https://x"})
        with app.test_request_context():
            p, _u = payments.create(user, {"price_xaf": 6560, "coins": 100, "bonus": 0}, "stripe", "", "")
        ev = {"id": "evt_2", "type": "checkout.session.completed", "data": {"object": {"id": "cs_2", "client_reference_id": f"AFD-{p['id']}", "payment_status": "paid", "amount_total": 1, "currency": "usd"}}}
        raw = json.dumps(ev).encode(); t = str(int(time.time()))
        sig = hmac.new(b"whsec_x", t.encode() + b"." + raw, hashlib.sha256).hexdigest()
    c.post("/webhooks/stripe", data=raw, headers={"Stripe-Signature": f"t={t},v1={sig}"})
    with app.app_context():
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "failed"
        assert wallet.balance(uid, "coins_bought") == 0


def test_paypal_capture(app, monkeypatch):
    with app.app_context():
        set_setting("paypal.enabled", "1"); set_setting("paypal.client_id", "cid"); set_setting("paypal.client_secret", "sec", secret=True)
        uid = ex("INSERT INTO users(email,password_hash,display_name,country_res,created_at,role) VALUES('pp@t.io','x','P','CM','2026-01-01','admin')")
        user = q1("SELECT * FROM users WHERE id=?", (uid,))
        seq = []
        def fake(m, u, h=None, d=None, timeout=20):
            seq.append(u)
            if "oauth2" in u: return {"access_token": "tok"}
            if u.endswith("/capture"):
                amt = q1("SELECT amount_local, currency FROM payments ORDER BY id DESC LIMIT 1")
                return {"status": "COMPLETED", "purchase_units": [{"payments": {"captures": [{"status": "COMPLETED", "amount": {"currency_code": amt["currency"], "value": f"{float(amt['amount_local']):.2f}"}}]}}]}
            return {"id": "ORD1", "links": [{"rel": "payer-action", "href": "https://www.sandbox.paypal.com/checkoutnow?token=ORD1"}]}
        monkeypatch.setattr(payments, "_http", fake)
        with app.test_request_context():
            p, url = payments.create(user, {"price_xaf": 6560, "coins": 50, "bonus": 0}, "paypal", "", "")
        assert "sandbox.paypal.com" in url and p["provider_ref"] == "ORD1"
        st, raw = payments.PROVIDERS["paypal"].capture(p)
        assert st == "success"
        payments.settle(p["id"], st); payments.settle(p["id"], st)
        assert wallet.balance(uid, "coins_bought") == 50


def test_saaspay_checkout_and_signed_webhook(app, monkeypatch):
    c = app.test_client()
    with app.app_context():
        set_setting("saaspay.enabled", "1"); set_setting("saaspay.api_key", "sk_test_abc", secret=True); set_setting("saaspay.webhook_secret", "sec_w", secret=True)
        uid = ex("INSERT INTO users(email,password_hash,display_name,country_res,created_at,role) VALUES('sp@t.io','x','Sp','CM','2026-01-01','admin')")
        user = q1("SELECT * FROM users WHERE id=?", (uid,))
        seen = {}
        def fake(m, u, h=None, d=None, timeout=20):
            seen.update(m=m, u=u, h=h, d=json.loads(d))
            return {"id": "sess-uuid", "checkout_url": "https://pay.saspay.me/c/sess"}
        monkeypatch.setattr(payments, "_http", fake)
        ex("UPDATE countries SET finance_enabled=1 WHERE code='CM'")
        assert "saaspay" in [x for x, _l in payments.providers_available("CM", uid)]
        with app.test_request_context():
            p, url = payments.create(user, {"price_xaf": 6560, "coins": 100, "bonus": 0}, "saaspay", "", "")
        assert url == "https://pay.saspay.me/c/sess" or url.endswith("/c/sess")
        assert seen["u"] == "https://sandbox-api.saspay.me/api/v1/checkout-sessions/" and seen["h"]["Authorization"] == "Bearer sk_test_abc"
        assert seen["d"]["metadata"]["payment_id"] == str(p["id"]) and seen["d"]["amount"].count(".") == 1
        ev = {"event": "transaction.success", "data": {"id": "tx1", "reference": "TXN-1", "status": "SUCCESS", "amount": f"{float(p['amount_local']):.2f}", "currency": p["currency"], "metadata": {"payment_id": str(p["id"])}}}
        raw = json.dumps(ev).encode(); ts = str(int(time.time()))
        sig = hmac.new(b"sec_w", ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    h = {"X-Webhook-Timestamp": ts, "X-Webhook-Signature": sig}
    r0 = c.post("/webhooks/saaspay", data=raw, headers={"X-Webhook-Timestamp": ts, "X-Webhook-Signature": "0" * 64})
    assert r0.status_code == 200 and r0.get_json()["verified"] is False  # ping non signé accepté, mais rien n'est traité
    with app.app_context():
        assert wallet.balance(uid, "coins_bought") == 0
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "pending"
    assert c.post("/webhooks/saaspay", data=raw, headers=h).status_code == 200
    assert c.post("/webhooks/saaspay", data=raw, headers=h).status_code == 200
    with app.app_context():
        assert wallet.balance(uid, "coins_bought") == 100
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "success"


def test_login_shows_dev_buttons_only_with_key(app):
    app.config["DEV_LOGIN_KEY"] = "z" * 32
    app.config["DEV_LOGIN_ADMIN"] = "1"
    c = app.test_client()
    assert "dev-login" not in c.get("/login").get_data(as_text=True)
    assert "dev-login" not in c.get("/login?dev=bad").get_data(as_text=True)
    html = c.get("/login?dev=" + "z" * 32).get_data(as_text=True)
    assert "/dev-login/woman?key=" in html and "/dev-login/man?key=" in html and "/dev-login/admin?key=" in html


def test_demo_people_hidden_from_real_members_and_purge(app, make_user):
    app.config["DEV_LOGIN_KEY"] = "q" * 32
    c = app.test_client()
    assert c.get("/dev-login/man?key=" + "q" * 32).status_code == 302
    with app.app_context():
        assert q1("SELECT COUNT(*) c FROM users WHERE email LIKE '%@demo.afrodate.org'")["c"] == 12
    # le compte démo homme voit les profils féminins factices
    html = c.get("/discover").get_data(as_text=True)
    assert "Mireille" in html and "Beatriz" in html
    # un vrai membre (homme) ne voit JAMAIS les comptes factices ni les comptes de démo
    real, _rid = make_user("real@test.io", "Reel", gender="man", seeking="woman")
    assert "Mireille" not in real.get("/discover").get_data(as_text=True) and "Amina" not in real.get("/discover").get_data(as_text=True)
    from afrodate.blueprints.auth import purge_demo_accounts
    with app.app_context():
        assert purge_demo_accounts() == 13
        assert q1("SELECT COUNT(*) c FROM users WHERE email LIKE '%@demo.afrodate.org'")["c"] == 0


def _paypal_setup(app, monkeypatch, email):
    set_setting("paypal.enabled", "1"); set_setting("paypal.client_id", "cid"); set_setting("paypal.client_secret", "sec", secret=True)
    set_setting("paypal.env", "sandbox"); set_setting("paypal.webhook_id", "WH-1")
    uid = ex("INSERT INTO users(email,password_hash,display_name,country_res,created_at,role) VALUES(?,'x','P','CM','2026-01-01','admin')", (email,))
    user = q1("SELECT * FROM users WHERE id=?", (uid,))
    monkeypatch.setattr(payments, "_http", lambda *a, **k: {"access_token": "tok", "id": "ORD1", "links": [{"rel": "payer-action", "href": "https://paypal.test/approve"}]})
    with app.test_request_context():
        p, _u = payments.create(user, {"price_xaf": 6560, "coins": 100, "bonus": 10}, "paypal", "", "")
    return uid, p


def _hdr():
    return {"Paypal-Auth-Algo": "a", "Paypal-Cert-Url": "https://c", "Paypal-Transmission-Id": "t", "Paypal-Transmission-Sig": "s", "Paypal-Transmission-Time": "2026-01-01T00:00:00Z"}


def test_paypal_webhook_rejects_bad_signature(app, monkeypatch):
    c = app.test_client()
    with app.app_context():
        uid, p = _paypal_setup(app, monkeypatch, "pw1@t.io")
        monkeypatch.setattr(payments, "_http", lambda *a, **k: {"verification_status": "FAILURE", "access_token": "x"})
    ev = {"id": "WH-E1", "event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": {"status": "COMPLETED", "custom_id": str(p["id"]), "amount": {"value": "1.00", "currency_code": "USD"}}}
    assert c.post("/webhooks/paypal", data=json.dumps(ev), headers=_hdr()).status_code == 401
    with app.app_context():
        assert wallet.balance(uid, "coins_bought") == 0


def test_paypal_webhook_capture_credit_once_and_refund(app, monkeypatch):
    c = app.test_client()
    with app.app_context():
        uid, p = _paypal_setup(app, monkeypatch, "pw2@t.io")
        amt = f"{float(p['amount_local']):.2f}"
        def fake(m, u, h=None, d=None, timeout=20):
            if "verify-webhook-signature" in u:
                return {"verification_status": "SUCCESS"}
            if u.endswith("/capture"):
                return {"status": "COMPLETED", "purchase_units": [{"payments": {"captures": [{"status": "COMPLETED", "amount": {"value": amt, "currency_code": p["currency"]}}]}}]}
            return {"access_token": "tok"}
        monkeypatch.setattr(payments, "_http", fake)
    approved = {"id": "WH-E2", "event_type": "CHECKOUT.ORDER.APPROVED", "resource": {"id": "ORD1", "purchase_units": [{"custom_id": str(p["id"]), "amount": {"value": amt, "currency_code": p["currency"]}}]}}
    done = {"id": "WH-E3", "event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": {"status": "COMPLETED", "custom_id": str(p["id"]), "amount": {"value": amt, "currency_code": p["currency"]}}}
    assert c.post("/webhooks/paypal", data=json.dumps(approved), headers=_hdr()).status_code == 200
    assert c.post("/webhooks/paypal", data=json.dumps(done), headers=_hdr()).status_code == 200  # rejeu après capture
    with app.app_context():
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "success"
        assert wallet.balance(uid, "coins_bought") == 110  # crédité UNE seule fois
    refunded = {"id": "WH-E4", "event_type": "PAYMENT.CAPTURE.REFUNDED", "resource": {"supplementary_data": {"related_ids": {"order_id": "ORD1"}}}}
    assert c.post("/webhooks/paypal", data=json.dumps(refunded), headers=_hdr()).status_code == 200
    with app.app_context():
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "refunded"
        assert wallet.balance(uid, "coins_bought") == 0


def test_paypal_webhook_amount_mismatch_never_credits(app, monkeypatch):
    c = app.test_client()
    with app.app_context():
        uid, p = _paypal_setup(app, monkeypatch, "pw3@t.io")
        monkeypatch.setattr(payments, "_http", lambda *a, **k: {"verification_status": "SUCCESS", "access_token": "x"})
    ev = {"id": "WH-E5", "event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": {"status": "COMPLETED", "custom_id": str(p["id"]), "amount": {"value": "0.01", "currency_code": "USD"}}}
    c.post("/webhooks/paypal", data=json.dumps(ev), headers=_hdr())
    with app.app_context():
        assert q1("SELECT status FROM payments WHERE id=?", (p["id"],))["status"] == "failed"
        assert wallet.balance(uid, "coins_bought") == 0
