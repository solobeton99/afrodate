"""Paiements : abstraction multi-prestataires (sandbox interne + adaptateur SaaSPay configurable).

IMPORTANT : aucun endpoint SaaSPay n'est codé en dur. Les chemins, le gabarit de payload et les noms de
champs se saisissent dans Admin > Prestataires, d'après la documentation officielle du prestataire.
Les paiements réels restent bloqués tant que `payments.live_enabled` n'est pas activé explicitement."""
import hashlib
import hmac
import json
import secrets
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


def currency_for(country_code):
    c = q1("SELECT currency FROM countries WHERE code=?", (country_code,))
    return c["currency"] if c else "XAF"


def to_local(amount_xaf, cur):
    r = q1("SELECT per_xaf, decimals FROM currencies WHERE code=?", (cur,))
    rate = r["per_xaf"] if r else 1.0
    return round(amount_xaf * rate, (r["decimals"] if r else 0))


def providers_available(country_code):
    out = [("sandbox", "Mode test (sandbox)")] if mode() == "sandbox" else []
    if setting("saaspay.enabled", "0") == "1":
        c = q1("SELECT active, finance_enabled FROM countries WHERE code=?", (country_code,))
        if c and c["active"] and c["finance_enabled"]:
            out.append(("saaspay", "Mobile Money (SaaSPay)"))
    return out


def operators(country_code):
    raw = setting("saaspay.operators." + (country_code or ""), "") or setting("saaspay.operators.default", "Orange Money,MTN Mobile Money")
    return [o.strip() for o in raw.split(",") if o.strip()]


def validate_msisdn(msisdn):
    from ..security import norm_phone
    return norm_phone(msisdn)


def create(user, pack, provider, operator, msisdn, purpose="coins", ref_id=None, amount_xaf=None, coins=None):
    if provider == "sandbox" and mode() != "sandbox":
        raise PaymentError("Le mode test est désactivé.")
    if provider != "sandbox":
        if not live_allowed():
            raise PaymentError("Les paiements réels ne sont pas activés (validation requise).")
        if provider not in PROVIDERS:
            raise PaymentError("Prestataire inconnu.")
    amount_xaf = amount_xaf if amount_xaf is not None else pack["price_xaf"]
    coins = coins if coins is not None else (pack["coins"] + pack["bonus"] if pack else 0)
    cur = currency_for(user["country_res"])
    pid = ex("""INSERT INTO payments(user_id,purpose,ref_id,provider,operator,msisdn,amount_xaf,currency,amount_local,coins,status,mode,idem,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?, 'pending',?,?,?,?)""",
             (user["id"], purpose, ref_id, provider, operator, msisdn, amount_xaf, cur, to_local(amount_xaf, cur), coins,
              mode(), secrets.token_hex(12), now(), now()))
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
    audit(admin_id, "payment.refund", pid, f"coins repris={take}")
    return take


# ------------------------------------------------------------ adaptateur SaaSPay
class SaaSPay:
    def _cfg(self):
        base = setting("saaspay.base_url", "").rstrip("/")
        key = setting("saaspay.api_key", "")
        path = setting("saaspay.create_path", "")
        if not (base and key and path):
            raise PaymentError("SaaSPay n'est pas configuré (URL, clé API, chemin de création).")
        return base, key, path

    def create(self, p):
        base, key, path = self._cfg()
        tpl = setting("saaspay.payload_template", "")
        if not tpl:
            raise PaymentError("Gabarit de requête SaaSPay absent (voir documentation officielle).")
        repl = {"{amount_local}": p["amount_local"], "{amount_xaf}": p["amount_xaf"], "{currency}": p["currency"], "{msisdn}": p["msisdn"],
                "{operator}": p["operator"], "{reference}": f"AFD-{p['id']}",
                "{callback_url}": current_app.config["BASE_URL"] + "/webhooks/saaspay"}
        body = tpl
        for k, v in repl.items():
            body = body.replace(k, str(v).replace('"', ""))
        hdr = setting("saaspay.auth_header", "Authorization")
        pref = setting("saaspay.auth_prefix", "Bearer ")
        req = urllib.request.Request(base + path, data=body.encode(), method="POST",
                                     headers={"Content-Type": "application/json", hdr: pref + key})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode() or "{}")
        except Exception as e:
            raise PaymentError(f"Erreur prestataire : {e}")
        ref = _dig(data, setting("saaspay.response_ref_key", "reference"))
        redirect = _dig(data, setting("saaspay.response_redirect_key", "")) if setting("saaspay.response_redirect_key", "") else None
        return str(ref) if ref else None, redirect

    def verify_webhook(self, raw: bytes, headers):
        secret = setting("saaspay.webhook_secret", "")
        if not secret:
            return False
        sig = headers.get(setting("saaspay.signature_header", "X-Signature"), "")
        mac = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(mac, sig.replace("sha256=", "").lower())

    def parse_event(self, data):
        ref = _dig(data, setting("saaspay.event_ref_key", "reference"))
        st = str(_dig(data, setting("saaspay.event_status_key", "status")) or "").lower()
        ok = setting("saaspay.success_values", "success,successful,completed,paid").split(",")
        ko = setting("saaspay.failure_values", "failed,cancelled,canceled,expired,rejected").split(",")
        status = "success" if st in ok else "failed" if st in ko else None
        return str(ref) if ref else None, status, str(_dig(data, setting("saaspay.event_id_key", "id")) or ref)


def _dig(data, path):
    cur = data
    for k in (path or "").split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


PROVIDERS = {"saaspay": SaaSPay()}
