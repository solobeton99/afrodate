"""Paiements : abstraction multi-prestataires (sandbox interne + adaptateur SaaSPay configurable).

IMPORTANT : aucun endpoint SaaSPay n'est codé en dur. Les chemins, le gabarit de payload et les noms de
champs se saisissent dans Admin > Prestataires, d'après la documentation officielle du prestataire.
Les paiements réels restent bloqués tant que `payments.live_enabled` n'est pas activé explicitement."""
import hashlib
import hmac
import json
import os
import base64
import secrets
import time
import urllib.parse
import urllib.request

from flask import current_app, url_for

from ..db import is_mysql, ex, now, q, q1, setting, tx, val, audit, get_db
from . import wallet


class PaymentError(Exception):
    pass


def mode():
    return setting("payments.mode", "sandbox")


def live_allowed():
    return mode() == "production" and setting("payments.live_enabled", "0") == "1"


def may_test(user_id):
    """Sandbox et clés de test : réservés aux admins (et aux comptes synthétiques du laboratoire)."""
    u = q1("SELECT role, is_synthetic FROM users WHERE id=?", (user_id,)) if user_id else None
    if not u:
        return False
    return u["role"] == "admin" or bool(u["is_synthetic"] and current_app.config.get("SIMLAB_ENABLED"))


def currency_for(country_code):
    c = q1("SELECT currency FROM countries WHERE code=?", (country_code,))
    return c["currency"] if c else "XAF"


def to_local(amount_xaf, cur):
    r = q1("SELECT per_xaf, decimals FROM currencies WHERE code=?", (cur,))
    rate = r["per_xaf"] if r else 1.0
    return round(amount_xaf * rate, (r["decimals"] if r else 0))


def momo_countries():
    """Pays proposés dans la liste Mobile Money : pays actifs ayant des opérateurs Mobile Money."""
    return [c for c in q("SELECT code, name FROM countries WHERE active=1 ORDER BY name") if operators(c["code"]) and (c["code"] in OPERATORS_BY_COUNTRY or setting("saaspay.operators." + c["code"], ""))]


def providers_available(country_code, user_id=None):
    tester = may_test(user_id)

    def usable(code):
        return tester or (live_allowed() and not PROVIDERS[code].is_test())
    out = [("sandbox", "Mode test (sandbox)")] if mode() == "sandbox" and tester else []
    if stripe_ok() and usable("stripe"):
        out.append(("stripe", "Carte bancaire (Stripe)"))
    if paypal_ok() and usable("paypal"):
        out.append(("paypal", "PayPal"))
    if setting("saaspay.enabled", "0") == "1" and setting("saaspay.api_key", "") and usable("saaspay"):
        out.append(("saaspay", "Mobile Money"))     # disponible dans tous les pays
    return out


# Opérateurs Mobile Money par pays (modifiables dans Réglages : saaspay.operators.<PAYS>)
OPERATORS_BY_COUNTRY = {
    "CM": ["MTN Mobile Money", "Orange Money"], "CI": ["Orange Money", "MTN Mobile Money", "Moov Money", "Wave"],
    "SN": ["Orange Money", "Wave", "Free Money"], "ML": ["Orange Money", "Moov Money"], "BF": ["Orange Money", "Moov Money"],
    "BJ": ["MTN Mobile Money", "Moov Money"], "TG": ["Moov Money", "T-Money"], "NE": ["Airtel Money", "Moov Money"],
    "GN": ["Orange Money", "MTN Mobile Money"], "GA": ["Airtel Money", "Moov Money"], "CG": ["MTN Mobile Money", "Airtel Money"],
    "CD": ["Orange Money", "Airtel Money", "M-Pesa"], "TD": ["Airtel Money", "Moov Money"], "CF": ["Orange Money", "Moov Money"],
    "GH": ["MTN Mobile Money", "Vodafone Cash", "AirtelTigo Money"], "KE": ["M-Pesa", "Airtel Money"], "TZ": ["M-Pesa", "Tigo Pesa", "Airtel Money"],
    "UG": ["MTN Mobile Money", "Airtel Money"], "RW": ["MTN Mobile Money", "Airtel Money"], "ZM": ["MTN Mobile Money", "Airtel Money"],
    "MG": ["Orange Money", "Airtel Money", "MVola"], "NG": [], "BI": ["Lumicash"],
}
# Couleurs des pastilles (nom d'opérateur → fond, texte). Les logos officiels : déposer static/img/pay/<slug>.svg|png
PAY_COLORS = {"mtn": ("#ffcc00", "#000"), "orange": ("#ff7900", "#000"), "moov": ("#0072bc", "#fff"), "wave": ("#1dc8f2", "#000"),
              "airtel": ("#e40000", "#fff"), "m-pesa": ("#4caf50", "#fff"), "free": ("#cd1e25", "#fff"), "t-money": ("#00a859", "#fff"),
              "vodafone": ("#e60000", "#fff"), "tigo": ("#0033a0", "#fff"), "mvola": ("#ffd100", "#000"), "lumicash": ("#00843d", "#fff"),
              "visa": ("#1a1f71", "#fff"), "mastercard": ("#eb001b", "#fff"), "paypal": ("#003087", "#fff"), "stripe": ("#635bff", "#fff")}


def pay_slug(name):
    import re as _re
    return _re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def pay_logo(name):
    """Logo d'un moyen de paiement : fichier officiel s'il a été déposé, sinon pastille typographique."""
    slug = pay_slug(name)
    root = os.path.join(current_app.root_path, "static", "img", "pay")
    for ext in ("svg", "png", "webp"):
        if os.path.exists(os.path.join(root, f"{slug}.{ext}")):
            return {"name": name, "url": f"/static/img/pay/{slug}.{ext}", "bg": None, "fg": None}
    bg, fg = next((v for k, v in PAY_COLORS.items() if slug.startswith(k) or k in slug), ("#e5e7eb", "#111"))
    return {"name": name, "url": None, "bg": bg, "fg": fg}


def operators(country_code):
    raw = setting("saaspay.operators." + (country_code or ""), "")
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    if country_code in OPERATORS_BY_COUNTRY:
        return list(OPERATORS_BY_COUNTRY[country_code])
    raw = setting("saaspay.operators.default", "Orange Money,MTN Mobile Money")
    return [o.strip() for o in raw.split(",") if o.strip()]


def validate_msisdn(msisdn):
    from ..security import norm_phone
    return norm_phone(msisdn)


def create(user, pack, provider, operator, msisdn, purpose="coins", ref_id=None, amount_xaf=None, coins=None, country=None):
    if provider == "sandbox" and mode() != "sandbox":
        raise PaymentError("Le mode test est désactivé.")
    if (provider == "sandbox" or (provider in PROVIDERS and PROVIDERS[provider].is_test())) and not may_test(user["id"]):
        raise PaymentError("Le mode test est réservé aux administrateurs.")
    if provider != "sandbox":
        if provider not in PROVIDERS:
            raise PaymentError("Prestataire inconnu.")
        # Stripe/PayPal : clés de TEST (sk_test_ / sandbox) autorisées ; clés réelles seulement après validation (payments.live_enabled).
        test_only = provider in CARD_PROVIDERS + ("saaspay",) and PROVIDERS[provider].is_test()
        if not test_only and not live_allowed():
            raise PaymentError("Les paiements réels ne sont pas activés (validation requise).")
    amount_xaf = amount_xaf if amount_xaf is not None else pack["price_xaf"]
    coins = coins if coins is not None else (pack["coins"] + pack["bonus"] if pack else 0)
    country = user["country_res"] if (not country or country == "ZZ") else country
    cur = card_currency() if provider in CARD_PROVIDERS else currency_for(country)
    pid = ex("""INSERT INTO payments(user_id,purpose,ref_id,provider,operator,msisdn,amount_xaf,currency,amount_local,coins,status,mode,idem,created_at,updated_at,country)
                VALUES(?,?,?,?,?,?,?,?,?,?, 'pending',?,?,?,?,?)""",
             (user["id"], purpose, ref_id, provider, operator, msisdn, amount_xaf, cur, to_local(amount_xaf, cur), coins,
              mode(), secrets.token_hex(12), now(), now(), country))
    p = q1("SELECT * FROM payments WHERE id=?", (pid,))
    if provider == "sandbox":
        return p, url_for("shop.sandbox_pay", pid=pid)
    ref, redirect = PROVIDERS[provider].create(p)
    ex("UPDATE payments SET provider_ref=?, updated_at=? WHERE id=?", (ref, now(), pid))
    return q1("SELECT * FROM payments WHERE id=?", (pid,)), redirect or url_for("shop.payment_status", pid=pid)


def settle(pid, status, provider_ref=None, raw=None):
    """Transition idempotente. 'success' crédite exactement une fois (clé d'idempotence pay:<id>)."""
    assert status in ("success", "failed", "cancelled", "refunded")
    with tx() as db:
        p = db.execute("SELECT * FROM payments WHERE id=?" + (" FOR UPDATE" if is_mysql() else ""), (pid,)).fetchone()
        if not p:
            return None
        if p["status"] in ("success", "refunded") and status != "refunded":
            return dict(p)  # déjà traité : rejeu sans effet
        if p["status"] == "failed" and status == "success":
            pass  # un webhook tardif peut valider un paiement échoué
        db.execute("UPDATE payments SET status=?, provider_ref=COALESCE(?,provider_ref), raw=COALESCE(?,raw), updated_at=? WHERE id=?",
                   (status, provider_ref, raw, now(), pid))
        if status == "success":
            if p["purpose"] == "coins" and p["coins"]:
                wallet.credit(p["user_id"], "coins_bought", p["coins"], "payment", pid, f"pay:{pid}", "Recharge AfroCoins", db=db)
            elif p["purpose"] == "ad_campaign":
                db.execute("UPDATE campaigns SET status='paid' WHERE id=? AND status IN ('draft','pending_payment')", (p["ref_id"],))
    p = q1("SELECT * FROM payments WHERE id=?", (pid,))
    if status == "success" and p["purpose"] == "coins":
        from .notify import send
        send(p["user_id"], "recharge_ok", name=p["coins"], link="/wallet")
        try:
            from . import referral
            referral.on_payment_success(p)
        except Exception:  # la commission ne doit jamais bloquer une recharge
            pass
    return dict(p)


def refund(pid, admin_id):
    """Remboursement : reprend les AfroCoins achetés restants ; ce qui a déjà été dépensé bloque l'AfroCash correspondant."""
    p = q1("SELECT * FROM payments WHERE id=?", (pid,))
    if not p or p["status"] != "success":
        raise PaymentError("Paiement non remboursable.")
    have = wallet.balance(p["user_id"], "coins_bought")
    take = min(have, p["coins"])
    with tx() as db:
        if take:
            wallet.credit(p["user_id"], "coins_bought", -take, "refund", pid, f"refund:{pid}:coins", "Remboursement", db=db)
        unrecovered = p["coins"] - take
        if unrecovered > 0:
            # bloque l'AfroCash disponible à hauteur de la valeur non récupérée (anti-fraude)
            cash = min(wallet.balance(p["user_id"], "cash_available"), int(unrecovered * wallet.coin_value_xaf()))
            if cash:
                wallet.credit(p["user_id"], "cash_available", -cash, "refund", pid, f"refund:{pid}:cash-", db=db)
                wallet.credit(p["user_id"], "cash_blocked", cash, "refund", pid, f"refund:{pid}:cash+", db=db)
        db.execute("UPDATE payments SET status='refunded', updated_at=? WHERE id=?", (now(), pid))
    if unrecovered > 0:
        # AfroCoins déjà dépensés : on reprend l'AfroCash des bénéficiaires et on suspend l'acheteur (fraude probable)
        from . import fraud
        fraud.clawback(p, unrecovered, admin_id)
        if setting("fraud.suspend_on_chargeback", "1") == "1":
            ex("UPDATE users SET status='suspended', pause_reason=? WHERE id=? AND role='user'", ("Paiement contesté ou remboursé", p["user_id"]))
            ex("UPDATE user_sessions SET revoked=1 WHERE user_id=?", (p["user_id"],))
            audit(admin_id, "user.suspend", p["user_id"], f"paiement {pid} contesté/remboursé, coins déjà dépensés")
    try:
        from . import referral
        referral.on_refund(pid)
    except Exception:
        pass
    audit(admin_id, "payment.refund", pid, f"coins repris={take}")
    return take


# ------------------------------------------------------------ adaptateur SaaSPay (d'après https://docs.saspay.me)
class SaaSPay:
    """Checkout hébergé SaaSPay : POST /checkout-sessions/ puis redirection vers checkout_url.
    Auth : Bearer sk_test_… (test) / sk_live_… (réel). Webhook : X-Webhook-Signature = HMAC-SHA256(secret, f"{timestamp}.{corps brut}")."""
    DEFAULT_BASE = "https://api.saspay.me/api/v1"
    SANDBOX_BASE = "https://sandbox-api.saspay.me/api/v1"

    def is_test(self):
        return (setting("saaspay.api_key", "") or "").startswith("sk_test_")

    def _base(self):
        custom = setting("saaspay.base_url", "").rstrip("/")
        if custom:
            return custom
        return self.SANDBOX_BASE if self.is_test() else self.DEFAULT_BASE

    def create(self, p):
        key = setting("saaspay.api_key", "")
        if not key:
            raise PaymentError("SaaSPay n'est pas configuré (clé API manquante).")
        u = q1("SELECT * FROM users WHERE id=?", (p["user_id"],))
        base_url = current_app.config["BASE_URL"]
        body = {"amount": f"{float(p['amount_local']):.2f}", "currency": p["currency"], "country": (p["country"] or u["country_res"] or "")[:2],
                "customer_email": u["email"] or f"user{u['id']}@afrodate.org", "customer_name": (u["display_name"] or "Client")[:80],
                "description": f"AfroCoins x{p['coins']}" if p["coins"] else "AfroDate",
                "return_url": f"{base_url}/pay/{p['id']}", "metadata": {"payment_id": str(p["id"]), "reference": f"AFD-{p['id']}"}}
        if u["phone"]:
            body["customer_phone"] = u["phone"]
        d = _http("POST", self._base() + "/checkout-sessions/", {"Authorization": "Bearer " + key, "Content-Type": "application/json"}, json.dumps(body).encode())
        d = d.get("data", d) if isinstance(d.get("data"), dict) else d
        if not d.get("checkout_url"):
            raise PaymentError("SaaSPay n'a pas renvoyé d'adresse de paiement.")
        return str(d.get("id") or ""), d["checkout_url"]

    def verify_webhook(self, raw: bytes, headers, tolerance=300):
        secret = setting("saaspay.webhook_secret", "")
        ts = headers.get("X-Webhook-Timestamp", "")
        sig = (headers.get("X-Webhook-Signature", "") or "").lower()
        if not secret or not ts.isdigit() or abs(time.time() - int(ts)) > tolerance:
            return False
        mac = hmac.new(secret.encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(mac, sig)

    def parse_event(self, ev):
        """-> (payment_id|None, transaction_id, statut|None, id d'événement, data)"""
        data = ev.get("data") or {}
        t = ev.get("event", "")
        status = "success" if t == "transaction.success" else "failed" if t in ("transaction.failed", "transaction.cancelled") else None
        md = data.get("metadata") or {}
        pid = md.get("payment_id")
        pid = int(pid) if str(pid).isdigit() else None
        return pid, str(data.get("id") or ""), status, f"{t}:{data.get('id')}", data

    def test_connection(self):
        key = setting("saaspay.api_key", "")
        if not key:
            raise PaymentError("SaaSPay : clé API manquante.")
        _http("GET", self._base() + "/pricing/my-rates/", {"Authorization": "Bearer " + key})
        return f"SaaSPay OK ({'clé de test' if self.is_test() else 'clé RÉELLE'})"


# ------------------------------------------------------------ Stripe et PayPal (clés saisies dans l'admin)
CARD_PROVIDERS = ("stripe", "paypal")


def card_currency():
    c = (setting("payments.card_currency", "USD") or "USD").upper()
    return c if c in ("USD", "EUR", "GBP", "CAD") else "USD"


def stripe_ok():
    return setting("stripe.enabled", "0") == "1" and bool(setting("stripe.secret_key", ""))


def paypal_ok():
    return setting("paypal.enabled", "0") == "1" and bool(setting("paypal.client_id", "")) and bool(setting("paypal.client_secret", ""))


def _http(method, url, headers=None, data=None, timeout=20):
    """Appel HTTP JSON (remplaçable dans les tests). Lève PaymentError avec le message du prestataire."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode() or "{}")
            msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("message") or body.get("error_description")
        except Exception:
            msg = None
        raise PaymentError(f"Erreur prestataire ({e.code}) : {msg or 'refusé'}")
    except Exception as e:
        raise PaymentError(f"Erreur prestataire : {e}")


def _minor(amount_local, cur):
    return int(round(float(amount_local) * 100))  # USD/EUR/GBP/CAD : 2 décimales


class Stripe:
    """Stripe Checkout (page hébergée par Stripe : aucune donnée de carte ne passe par AfroDate)."""
    api = "https://api.stripe.com/v1"

    def is_test(self):
        return (setting("stripe.secret_key", "") or "").startswith(("sk_test_", "rk_test_"))

    def create(self, p):
        key = setting("stripe.secret_key", "")
        if not key:
            raise PaymentError("Stripe n'est pas configuré.")
        base = current_app.config["BASE_URL"]
        cur = p["currency"].lower()
        form = {"mode": "payment", "success_url": f"{base}/pay/{p['id']}?paid=1", "cancel_url": f"{base}/wallet",
                "client_reference_id": f"AFD-{p['id']}", "metadata[payment_id]": str(p["id"]),
                "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": cur,
                "line_items[0][price_data][unit_amount]": str(_minor(p["amount_local"], cur)),
                "line_items[0][price_data][product_data][name]": f"AfroCoins x{p['coins']}" if p["coins"] else "AfroDate"}
        auth = base64.b64encode(f"{key}:".encode()).decode()
        d = _http("POST", self.api + "/checkout/sessions", {"Authorization": "Basic " + auth, "Content-Type": "application/x-www-form-urlencoded"},
                  urllib.parse.urlencode(form).encode())
        if not d.get("url"):
            raise PaymentError("Stripe n'a pas renvoyé d'adresse de paiement.")
        return d.get("id"), d["url"]

    def verify_webhook(self, raw: bytes, headers, tolerance=300):
        secret = setting("stripe.webhook_secret", "")
        if not secret:
            return False
        parts = dict(kv.split("=", 1) for kv in (headers.get("Stripe-Signature", "") or "").split(",") if "=" in kv)
        t = parts.get("t", "")
        sigs = [v for k, v in (kv.split("=", 1) for kv in (headers.get("Stripe-Signature", "") or "").split(",") if "=" in kv) if k == "v1"]
        if not t.isdigit() or abs(time.time() - int(t)) > tolerance:
            return False
        mac = hmac.new(secret.encode(), t.encode() + b"." + raw, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(mac, s) for s in sigs)

    def parse_event(self, ev):
        """-> (payment_id, statut, event_id, montant_en_centimes, devise)"""
        obj = (ev.get("data") or {}).get("object") or {}
        ref = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("payment_id") or ""
        pid = int(ref[4:]) if str(ref).startswith("AFD-") and str(ref)[4:].isdigit() else (int(ref) if str(ref).isdigit() else None)
        t = ev.get("type")
        status = None
        if t in ("checkout.session.completed", "checkout.session.async_payment_succeeded") and obj.get("payment_status") == "paid":
            status = "success"
        elif t in ("checkout.session.async_payment_failed", "checkout.session.expired"):
            status = "failed"
        return pid, status, ev.get("id"), obj.get("amount_total"), (obj.get("currency") or "").upper()

    def test_connection(self):
        key = setting("stripe.secret_key", "")
        auth = base64.b64encode(f"{key}:".encode()).decode()
        d = _http("GET", self.api + "/balance", {"Authorization": "Basic " + auth})
        return f"Stripe OK ({'clé de test' if self.is_test() else 'clé RÉELLE'}, livemode={d.get('livemode')})"


class PayPal:
    """PayPal Orders v2 : création de la commande, approbation chez PayPal, capture côté serveur au retour."""

    def _base(self):
        return "https://api-m.paypal.com" if setting("paypal.env", "sandbox") == "live" else "https://api-m.sandbox.paypal.com"

    def is_test(self):
        return setting("paypal.env", "sandbox") != "live"

    def _token(self):
        cid, sec = setting("paypal.client_id", ""), setting("paypal.client_secret", "")
        if not (cid and sec):
            raise PaymentError("PayPal n'est pas configuré.")
        auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
        d = _http("POST", self._base() + "/v1/oauth2/token", {"Authorization": "Basic " + auth, "Content-Type": "application/x-www-form-urlencoded"}, b"grant_type=client_credentials")
        if not d.get("access_token"):
            raise PaymentError("PayPal : jeton refusé.")
        return d["access_token"]

    def create(self, p):
        tok = self._token()
        base = current_app.config["BASE_URL"]
        body = {"intent": "CAPTURE",
                "purchase_units": [{"reference_id": f"AFD-{p['id']}", "custom_id": str(p["id"]), "description": f"AfroCoins x{p['coins']}" if p["coins"] else "AfroDate",
                                    "amount": {"currency_code": p["currency"], "value": f"{float(p['amount_local']):.2f}"}}],
                "payment_source": {"paypal": {"experience_context": {"return_url": f"{base}/pay/paypal/return?pid={p['id']}", "cancel_url": f"{base}/wallet",
                                                                     "user_action": "PAY_NOW", "shipping_preference": "NO_SHIPPING"}}}}
        d = _http("POST", self._base() + "/v2/checkout/orders", {"Authorization": "Bearer " + tok, "Content-Type": "application/json", "PayPal-Request-Id": f"afd-{p['id']}-{p['idem']}"},
                  json.dumps(body).encode())
        link = next((l["href"] for l in d.get("links", []) if l.get("rel") in ("payer-action", "approve")), None)
        if not (d.get("id") and link):
            raise PaymentError("PayPal n'a pas renvoyé d'adresse d'approbation.")
        return d["id"], link

    def capture(self, p):
        """Capture après retour du client. Retourne 'success' seulement si COMPLETED et montant/devise conformes."""
        tok = self._token()
        d = _http("POST", f"{self._base()}/v2/checkout/orders/{p['provider_ref']}/capture", {"Authorization": "Bearer " + tok, "Content-Type": "application/json"}, b"{}")
        if d.get("status") != "COMPLETED":
            return "pending", d
        caps = [c for u in d.get("purchase_units", []) for c in (u.get("payments") or {}).get("captures", [])]
        ok = any(c.get("status") == "COMPLETED" and c.get("amount", {}).get("currency_code") == p["currency"]
                 and abs(float(c["amount"]["value"]) - float(p["amount_local"])) < 0.01 for c in caps)
        return ("success" if ok else "failed"), d

    def verify_webhook(self, raw: bytes, headers, event):
        """Signature vérifiée par PayPal lui-même (verify-webhook-signature) avec l'ID du webhook (paypal.webhook_id)."""
        wid = setting("paypal.webhook_id", "")
        if not wid:
            return False
        body = {"auth_algo": headers.get("Paypal-Auth-Algo", ""), "cert_url": headers.get("Paypal-Cert-Url", ""),
                "transmission_id": headers.get("Paypal-Transmission-Id", ""), "transmission_sig": headers.get("Paypal-Transmission-Sig", ""),
                "transmission_time": headers.get("Paypal-Transmission-Time", ""), "webhook_id": wid, "webhook_event": event}
        if not all(body[k] for k in ("auth_algo", "cert_url", "transmission_id", "transmission_sig", "transmission_time")):
            return False
        try:
            d = _http("POST", self._base() + "/v1/notifications/verify-webhook-signature",
                      {"Authorization": "Bearer " + self._token(), "Content-Type": "application/json"}, json.dumps(body).encode())
        except PaymentError:
            return False
        return d.get("verification_status") == "SUCCESS"

    def parse_event(self, ev):
        """-> (payment_id, order_id, action, event_id, montant, devise). action : capture | success | failed | refunded | None"""
        res = ev.get("resource") or {}
        t = ev.get("event_type") or ""
        related = ((res.get("supplementary_data") or {}).get("related_ids") or {})
        if t.startswith("CHECKOUT.ORDER"):
            order_id = res.get("id")
            unit = (res.get("purchase_units") or [{}])[0]
            ref = unit.get("custom_id") or ""
            amt = unit.get("amount") or {}
        else:
            order_id = related.get("order_id")
            ref = res.get("custom_id") or ""
            amt = res.get("amount") or {}
        pid = int(ref) if str(ref).isdigit() else None
        action = {"CHECKOUT.ORDER.APPROVED": "capture", "PAYMENT.CAPTURE.COMPLETED": "success", "PAYMENT.CAPTURE.DENIED": "failed",
                  "PAYMENT.CAPTURE.REFUNDED": "refunded", "PAYMENT.CAPTURE.REVERSED": "refunded"}.get(t)
        if action == "success" and res.get("status") != "COMPLETED":
            action = None
        return pid, order_id, action, ev.get("id"), amt.get("value"), amt.get("currency_code")

    def test_connection(self):
        self._token()
        return f"PayPal OK (environnement {'RÉEL' if not self.is_test() else 'sandbox'})"



def _dig(data, path):
    cur = data
    for k in (path or "").split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


PROVIDERS = {"saaspay": SaaSPay(), "stripe": Stripe(), "paypal": PayPal()}
