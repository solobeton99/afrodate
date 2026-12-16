"""Sécurité des conversations : coordonnées bloquées avant réponse, signal d'arnaque répétée.
Option de secours : réglage `safety.contact_block` = 0 (désactive le blocage)."""
import re

from ..db import ex, now, q1, setting_int, val

_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s().-]?){8,15}(?!\d)")
_LINK = re.compile(r"(https?://|www\.|\b[\w-]+\.(?:com|net|org|me|io|co|fr|info|xyz|link)\b)", re.I)
_MAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_APP = re.compile(r"\b(whats\s?app|wa\.me|telegram|t\.me|snap(chat)?|insta(gram)?|signal|imo|viber|wechat|facebook|messenger)\b", re.I)


def contact_info(text):
    t = text or ""
    return bool(_PHONE.search(t) or _LINK.search(t) or _MAIL.search(t) or _APP.search(t))


def must_block_contact(me, other_id):
    """Vrai si le message ne peut pas contenir de coordonnées : tant que l'autre personne n'a pas répondu."""
    if setting_int("safety.contact_block", 1) != 1 or me["role"] in ("admin", "superadmin") or me["is_synthetic"]:
        return False
    return not q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=?", (other_id, me["id"]))


def register_scam_flag(uid):
    """Après N signaux d'arnaque en 30 jours : dossier prioritaire pour les modérateurs (une seule fois par 30 j)."""
    n = val("SELECT COUNT(*) FROM messages WHERE sender_id=? AND flagged=1 AND created_at>?", (uid, now(delta_days=-30)))
    if n >= setting_int("safety.scam_repeat", 3) and not q1("SELECT 1 FROM reports WHERE target_type='user' AND target_id=? AND reason='scam_repeat' AND created_at>?", (uid, now(delta_days=-30))):
        ex("INSERT INTO reports(reporter_id,target_type,target_id,reason,detail,created_at) VALUES(0,'user',?,?,?,?)",
           (uid, "scam_repeat", f"{n} messages suspects (argent) en 30 jours : vérifier ce profil", now()))
        ex("UPDATE users SET risk_score=COALESCE(risk_score,0)+30 WHERE id=?", (uid,))
        return True
    return False
