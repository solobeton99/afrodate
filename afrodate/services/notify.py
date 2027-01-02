"""Notifications multicanal : interne, e-mail (SMTP ou boîte d'envoi), SMS (fournisseur à brancher), push (abonnements stockés)."""
import json
import smtplib
from email.message import EmailMessage

from flask import current_app, url_for

from ..db import ex, q, q1, now
from ..i18n import _

# kind -> (titre, corps, canal par défaut email?)
KINDS = {
    "message": ("Nouveau message", "{name} vous a écrit.", False),
    "like": ("Nouveau like", "Quelqu'un a aimé votre profil.", False),
    "match": ("Nouveau match !", "Vous avez un match avec {name}.", True),
    "gift": ("Nouveau cadeau", "{name} vous a envoyé un cadeau.", True),
    "wa_request": ("Demande WhatsApp", "{name} souhaite accéder à votre WhatsApp.", True),
    "wa_accepted": ("Demande acceptée", "{name} a accepté votre demande WhatsApp.", True),
    "verif_ok": ("Vérification approuvée", "Votre vérification « {name} » a été approuvée.", True),
    "verif_ko": ("Vérification refusée", "Votre vérification « {name} » a été refusée.", True),
    "recharge_ok": ("Recharge réussie", "Votre recharge de {name} AfroCoins est créditée.", True),
    "withdraw_req": ("Retrait demandé", "Votre demande de retrait de {name} FCFA est enregistrée.", True),
    "withdraw_ok": ("Retrait approuvé", "Votre retrait de {name} FCFA a été approuvé.", True),
    "withdraw_ko": ("Retrait refusé", "Votre retrait de {name} FCFA a été refusé.", True),
    "photo_ok": ("Photo approuvée", "Votre photo a été approuvée et est maintenant visible.", True),
    "photo_ko": ("Photo refusée", "Votre photo a été refusée (nudité et contenus inappropriés interdits). {name}", True),
    "referral_commission": ("Commission de parrainage", "Vous avez gagné {name} AfroCoins de commission grâce à un filleul.", False),
    "album_sold": ("Album débloqué", "{name} a débloqué votre album privé.", False),
    "badge": ("Badge obtenu", "Vous avez obtenu le badge « {name} ».", False),
    "visits": ("Visites de votre profil", "{name}", False),
    "digest_unread": ("Messages en attente", "{name}", True),
    "digest_inactive": ("Vous nous manquez", "{name}", True),
    "invite": ("Invitation", "{name} vous invite sur AfroDate.", False),
    "announce": ("Annonce", "{name}", False),
    "security": ("Alerte de sécurité", "{name}", True),
}


def _template(kind, lang, name):
    t = q1("SELECT subject, body FROM notif_templates WHERE kind=? AND lang=?", (kind, lang)) or \
        q1("SELECT subject, body FROM notif_templates WHERE kind=? AND lang='fr'", (kind,))
    title, body, _e = KINDS.get(kind, (kind, "{name}", False))
    if t:
        title, body = t["subject"], t["body"]
    return title, body.replace("{name}", str(name))


def send(uid, kind, name="", link=None, force_email=False):
    """Crée la notification interne et, selon les préférences, l'e-mail / push. Jamais de faux contenu."""
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    if not u or u["status"] == "deleted":
        return
    prefs = json.loads(u["notif_prefs"] or "{}")
    title, body = _template(kind, u["lang"] or "fr", name)
    if prefs.get(f"in_{kind}", True):
        ex("INSERT INTO notifications(user_id,kind,title,body,link,created_at) VALUES(?,?,?,?,?,?)", (uid, kind, title, body, link, now()))
    default_email = KINDS.get(kind, ("", "", False))[2]
    if u["email"] and (force_email or prefs.get(f"mail_{kind}", default_email)):
        send_email(u["email"], title, body + ("\n\n" + current_app.config["BASE_URL"] + link if link else ""))
    if prefs.get(f"push_{kind}", True):
        queue_push(uid, title, body, link)


def _short(text):
    try:
        from . import shortlinks
        return shortlinks.shorten_text(text)
    except Exception:  # noqa  (un raccourcisseur en panne ne doit jamais bloquer un envoi)
        return text


def smtp_cfg():
    """Réglages admin (smtp.*) prioritaires, sinon variables d'environnement."""
    from ..db import setting
    c = current_app.config
    return dict(host=setting("smtp.host", "") or c.get("SMTP_HOST", ""), port=int(setting("smtp.port", "") or c.get("SMTP_PORT") or 587),
                user=setting("smtp.user", "") or c.get("SMTP_USER", ""), password=setting("smtp.password", "") or c.get("SMTP_PASSWORD", ""),
                sender=setting("smtp.from", "") or c.get("SMTP_FROM", ""))


# Domaines qui n'existent pas : réservés aux essais (RFC 2606) ou à nos comptes de démonstration.
FAKE_DOMAINS = ("example.com", "example.org", "example.net", "demo.afrodate.org", "test", "invalid", "example", "localhost")
FAKE_ADDRESSES = ("demo@afrodate.org", "demo-admin@afrodate.org")


def undeliverable(to):
    """Vrai pour une adresse de test ou de démonstration : lui écrire revient toujours en erreur et abîme la réputation d'envoi."""
    to = str(to or "").strip().lower()
    domain = to.rpartition("@")[2]
    return to in FAKE_ADDRESSES or any(domain == d or domain.endswith("." + d) for d in FAKE_DOMAINS)


def send_email(to, subject, body, shorten=True, headers=None):
    if undeliverable(to):
        return ex("INSERT INTO outbox(channel,target,subject,body,status,created_at) VALUES('email',?,?,?,'skipped',?)", (to, subject, body, now()))
    if shorten:
        body = _short(body)  # jamais pour les liens contenant un jeton privé (tickets)
    oid = ex("INSERT INTO outbox(channel,target,subject,body,created_at) VALUES('email',?,?,?,?)", (to, subject, body, now()))
    cfg = smtp_cfg()
    host = cfg["host"]
    if not host:
        return oid  # sans SMTP : reste dans la boîte d'envoi (visible en admin)
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = cfg["sender"] or cfg["user"], to, subject
        for hk, hv in (headers or {}).items():
            m[hk] = hv
        m.set_content(body)
        with smtplib.SMTP(host, cfg["port"], timeout=15) as s:
            s.starttls()
            if cfg["user"]:
                s.login(cfg["user"], cfg["password"])
            s.send_message(m)
        ex("UPDATE outbox SET status='sent' WHERE id=?", (oid,))
    except Exception as e:  # noqa
        ex("UPDATE outbox SET status='error', error=? WHERE id=?", (str(e)[:300], oid))
    return oid


def send_sms(phone, text):
    """SMS_PROVIDER=log (défaut : boîte d'envoi) | twilio | http.
    twilio : TWILIO_SID, TWILIO_TOKEN, TWILIO_FROM. http : SMS_HTTP_URL (+ SMS_HTTP_KEY, POST JSON {to,text}).
    Aucun envoi réel sans clés ; l'état (queued/sent/error) est visible dans la boîte d'envoi admin."""
    cfg = current_app.config
    text = _short(text)
    prov = cfg["SMS_PROVIDER"]
    oid = ex("INSERT INTO outbox(channel,target,subject,body,status,created_at) VALUES('sms',?,?,?,?,?)",
             (phone, "", text, "queued" if prov == "log" else "pending", now()))
    if prov == "log":
        return oid
    import os
    import requests
    try:
        if prov == "twilio":
            sid, tok, frm = os.environ.get("TWILIO_SID"), os.environ.get("TWILIO_TOKEN"), os.environ.get("TWILIO_FROM")
            if not (sid and tok and frm):
                raise RuntimeError("clés Twilio manquantes")
            r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data={"To": phone, "From": frm, "Body": text}, auth=(sid, tok), timeout=15)
        elif prov == "http":
            url = os.environ.get("SMS_HTTP_URL")
            if not url:
                raise RuntimeError("SMS_HTTP_URL manquant")
            r = requests.post(url, json={"to": phone, "text": text}, headers={"Authorization": "Bearer " + os.environ.get("SMS_HTTP_KEY", "")}, timeout=15)
        else:
            raise RuntimeError("fournisseur SMS inconnu")
        r.raise_for_status()
        ex("UPDATE outbox SET status='sent' WHERE id=?", (oid,))
    except Exception as e:  # noqa
        ex("UPDATE outbox SET status='error', error=? WHERE id=?", (str(e)[:300], oid))
    return oid




def queue_push(uid, title, body, link):
    """Web push (VAPID). Sans clé VAPID_PRIVATE_KEY, sans abonnement ou sans pywebpush : rien n'est envoyé (aucun faux succès)."""
    key = current_app.config.get("VAPID_PRIVATE_KEY")
    if not key:
        return
    subs = q("SELECT * FROM push_subs WHERE user_id=?", (uid,))
    if not subs:
        return
    try:
        from pywebpush import webpush
    except ImportError:
        ex("INSERT INTO outbox(channel,target,subject,body,status,error,created_at) VALUES('push',?,?,?,'error','pywebpush non installé',?)", (str(uid), title, body, now()))
        return
    for sub in subs:
        try:
            webpush(subscription_info=json.loads(sub["data"]), data=json.dumps({"title": title, "body": body, "url": link or "/"}),
                    vapid_private_key=key, vapid_claims={"sub": "mailto:" + (current_app.config.get("SMTP_FROM") or "contact@afrodate.org")})
            ex("INSERT INTO outbox(channel,target,subject,body,status,created_at) VALUES('push',?,?,?,'sent',?)", (str(uid), title, body, now()))
        except Exception as e:  # noqa
            ex("INSERT INTO outbox(channel,target,subject,body,status,error,created_at) VALUES('push',?,?,?,'error',?,?)", (str(uid), title, body, str(e)[:200], now()))
            if "410" in str(e) or "404" in str(e):
                ex("DELETE FROM push_subs WHERE id=?", (sub["id"],))
