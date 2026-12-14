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
    "badge": ("Badge obtenu", "Vous avez obtenu le badge « {name} ».", False),
    "invite": ("Invitation", "{name} vous invite sur AfroDate.", False),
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


def send_email(to, subject, body):
    oid = ex("INSERT INTO outbox(channel,target,subject,body,created_at) VALUES('email',?,?,?,?)", (to, subject, body, now()))
    host = current_app.config.get("SMTP_HOST")
    if not host:
        return oid  # sans SMTP : reste dans la boîte d'envoi (visible en admin)
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = current_app.config["SMTP_FROM"], to, subject
        m.set_content(body)
        with smtplib.SMTP(host, current_app.config["SMTP_PORT"], timeout=15) as s:
            s.starttls()
            if current_app.config.get("SMTP_USER"):
                s.login(current_app.config["SMTP_USER"], current_app.config["SMTP_PASSWORD"])
            s.send_message(m)
        ex("UPDATE outbox SET status='sent' WHERE id=?", (oid,))
    except Exception as e:  # noqa
        ex("UPDATE outbox SET status='error', error=? WHERE id=?", (str(e)[:300], oid))
    return oid


def send_sms(phone, text):
    """Fournisseur SMS : SMS_PROVIDER=log (défaut) écrit dans la boîte d'envoi. Brancher un vrai fournisseur ici."""
    return ex("INSERT INTO outbox(channel,target,subject,body,status,created_at) VALUES('sms',?,?,?,?,?)",
              (phone, "", text, "queued" if current_app.config["SMS_PROVIDER"] == "log" else "pending-provider", now()))


def queue_push(uid, title, body, link):
    # Les abonnements sont stockés ; l'envoi réel nécessite les clés VAPID + pywebpush (voir docs).
    if not current_app.config.get("VAPID_PRIVATE_KEY"):
        return
    ex("INSERT INTO outbox(channel,target,subject,body,status,created_at) VALUES('push',?,?,?,'queued',?)", (str(uid), title, body, now()))
