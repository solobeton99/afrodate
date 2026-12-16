"""Lien public de profil (/p/<code>) et publication Facebook du profil (opt-in du membre, validation admin)."""
import re
import secrets
from datetime import date, datetime

from flask import current_app

from ..db import ex, now, q1

PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}")


def profile_url(u):
    return f"{current_app.config['BASE_URL']}/p/{u['referral_code']}"


def profile_text(u):
    """Texte d'annonce : informations publiques déjà saisies par le membre, jamais de contact."""
    who = {"man": "Homme", "woman": "Femme"}.get(u["gender"], "Membre")
    seek = {"man": "un homme", "woman": "une femme", "both": "une belle rencontre"}.get(u["seeking"], "une belle rencontre")
    age = None
    try:
        b = datetime.strptime(u["birthdate"], "%Y-%m-%d").date()
        t = date.today()
        age = t.year - b.year - ((t.month, t.day) < (b.month, b.day))
    except (TypeError, ValueError):
        pass
    place = ", ".join(x for x in (u["city"], u["country_res"]) if x)
    head = f"{who}{', ' + str(age) + ' ans' if age else ''}{(' — ' + place) if place else ''}."
    bio = PHONE_RE.sub("", (u["bio"] or "").strip())[:240]
    return f"{head} Je cherche {seek}." + (f"\n\n{bio}" if bio else "")


def ensure_profile_post(uid):
    """Si le membre a dit OUI et possède une photo approuvée : crée la publication en file d'approbation admin (une seule)."""
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    if not u or u["fb_optin"] != 1 or u["status"] != "active" or not u["main_photo"]:
        return False
    if q1("SELECT 1 FROM announcements WHERE user_id=? AND kind='profile' AND status IN ('pending','approved','scheduled','published')", (uid,)):
        return False
    ex("INSERT INTO announcements(user_id,title,body,template,slug,status,consent,image,kind,created_at) VALUES(?,?,?,?,?, 'pending', 1, ?, 'profile', ?)",
       (uid, f"{u['display_name']} sur AfroDate"[:80], profile_text(u), "rose", secrets.token_urlsafe(6), u["main_photo"], now()))
    return True


def set_optin(uid, yes):
    """OUI : active le lien public + met le profil en file d'approbation. NON : retire les publications non encore publiées."""
    if yes:
        ex("UPDATE users SET fb_optin=1, public_profile=1 WHERE id=?", (uid,))
        return ensure_profile_post(uid)
    ex("UPDATE users SET fb_optin=0 WHERE id=?", (uid,))
    ex("DELETE FROM announcements WHERE user_id=? AND kind='profile' AND status IN ('draft','pending','approved','scheduled')", (uid,))
    return False
