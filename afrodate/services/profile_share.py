"""Lien public de profil (/p/<code>) et publication Facebook du profil (opt-in du membre, validation admin)."""
import re
import secrets
from datetime import date, datetime

from flask import current_app

from ..db import ex, now, q1

PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}")


CONTACT_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+|(?:https?://|www\.)\S+|\b(?:wa\.me|t\.me)/\S+|@[\w.]{3,}", re.I)


def public_text(s):
    """Texte libre d'un membre montré à un visiteur non inscrit : téléphones, e-mails, liens et pseudos retirés."""
    return re.sub(r"[ \t]{2,}", " ", CONTACT_RE.sub("", PHONE_RE.sub("", s or ""))).strip()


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
    bio = public_text(u["bio"])[:240]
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
    from ..db import consent_log
    consent_log(uid, "social", yes, "membre")
    if yes:
        ex("UPDATE users SET fb_optin=1, public_profile=1 WHERE id=?", (uid,))
        return ensure_profile_post(uid)
    ex("UPDATE users SET fb_optin=0 WHERE id=?", (uid,))
    ex("DELETE FROM announcements WHERE user_id=? AND kind='profile' AND status IN ('draft','pending','approved','scheduled')", (uid,))
    return False


def admin_created(uid):
    """Profil créé par l'administrateur (création assistée) : c'est lui qui en décide, pas de consentement individuel à demander."""
    return bool(q1("SELECT 1 FROM audit_log WHERE action='user.create_assisted' AND target=?", (str(uid),)))


def schedule_profiles(ids, start=None, every_days=1, dry_run=False):
    """Programme la publication Facebook (via Publiax) des profils listés, un tous les `every_days` jours à partir de `start`.
    Garde-fous : seul un membre actif, avec photo, créé par l'admin OU ayant dit OUI à la publication (fb_optin=1) est programmé ; les autres sont
    listés avec la raison. Un profil déjà publié ou déjà programmé n'est jamais republié. Retourne {planned, skipped}."""
    from datetime import timedelta
    from ..db import parse_dt
    t0 = parse_dt(start.replace("T", " ")[:19] + (":00" if len(start.replace("T", " ")) == 16 else "")) if start else None
    t0 = t0 or datetime.utcnow() + timedelta(minutes=5)
    gap = max(float(every_days or 1), 0.01)
    planned, skipped, seen = [], [], set()
    slot = 0
    for raw in ids:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            skipped.append({"user_id": raw, "reason": "ID invalide"})
            continue
        if uid in seen:
            skipped.append({"user_id": uid, "reason": "doublon dans la liste"})
            continue
        seen.add(uid)
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        if not u:
            skipped.append({"user_id": uid, "reason": "membre introuvable"})
        elif u["status"] != "active":
            skipped.append({"user_id": uid, "reason": "compte non actif"})
        elif u["fb_optin"] != 1 and not admin_created(uid):
            skipped.append({"user_id": uid, "reason": "membre inscrit seul, sans accord de publication (seuls les profils créés par l'admin ou acceptés par le membre sont publiés)"})
        elif not u["main_photo"]:
            skipped.append({"user_id": uid, "reason": "pas de photo approuvée"})
        elif (dup := q1("SELECT status, scheduled_at, published_at FROM announcements WHERE user_id=? AND kind='profile' AND status IN ('scheduled','published') ORDER BY id DESC", (uid,))):
            skipped.append({"user_id": uid, "reason": ("déjà publié le " + str(dup["published_at"] or dup["scheduled_at"])[:16]) if dup["status"] == "published"
                            else "déjà programmé le " + str(dup["scheduled_at"])[:16]})
        else:
            when = (t0 + timedelta(days=gap * slot)).strftime("%Y-%m-%d %H:%M:%S")
            slot += 1
            planned.append({"user_id": uid, "name": u["display_name"], "scheduled_at": when})
            if dry_run:
                continue
            ex("UPDATE users SET public_profile=1 WHERE id=?", (uid,))  # le lien /p/<code> figure sur la publication
            a = q1("SELECT id FROM announcements WHERE user_id=? AND kind='profile' AND status IN ('draft','pending','approved') ORDER BY id DESC", (uid,))
            if a:
                ex("UPDATE announcements SET status='scheduled', consent=1, scheduled_at=?, body=?, image=? WHERE id=?", (when, profile_text(u), u["main_photo"], a["id"]))
            else:
                ex("INSERT INTO announcements(user_id,title,body,template,slug,status,consent,scheduled_at,image,kind,created_at) VALUES(?,?,?,?,?, 'scheduled', 1, ?, ?, 'profile', ?)",
                   (uid, f"{u['display_name']} sur AfroDate"[:80], profile_text(u), "rose", secrets.token_urlsafe(6), when, u["main_photo"], now()))
    return {"planned": planned, "skipped": skipped, "dry_run": bool(dry_run)}
