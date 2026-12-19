"""Création de profil par un administrateur, pour un membre qui ne sait pas utiliser l'application."""
import secrets

from flask import current_app
from werkzeug.security import generate_password_hash

from ..db import audit, ex, now, q1, setting_int
from ..security import EMAIL_RE, encrypt, norm_phone, sha
from . import notify, wallet
from .core import age_of, refresh_badges


def create_member(admin_id, f, photo=None):
    """Crée un compte membre complet. Retourne {'id', 'password', 'login', 'reset_link'}.
    Lève ValueError (message en français) si une donnée est invalide."""
    name = (f.get("display_name") or "").strip()[:40]
    email = (f.get("email") or "").strip().lower() or None
    phone = norm_phone(f.get("phone")) if f.get("phone") else None
    if len(name) < 2:
        raise ValueError("Indiquez un prénom ou pseudo.")
    if not email and not phone:
        raise ValueError("Indiquez un e-mail ou un numéro de téléphone.")
    if email and not EMAIL_RE.match(email):
        raise ValueError("E-mail invalide.")
    if f.get("phone") and not phone:
        raise ValueError("Numéro invalide (format international, ex. +237...).")
    age = age_of(f.get("birthdate"))
    if age is None or age > 100:
        raise ValueError("Date de naissance invalide.")
    if age < 18:
        raise ValueError("Le membre doit avoir 18 ans ou plus.")
    if f.get("gender") not in ("man", "woman") or f.get("seeking") not in ("man", "woman", "both"):
        raise ValueError("Genre et préférence requis.")
    if not f.get("terms"):
        raise ValueError("Confirmez que le membre a accepté les conditions générales.")
    if email and q1("SELECT 1 FROM users WHERE email=?", (email,)) or phone and q1("SELECT 1 FROM users WHERE phone=?", (phone,)):
        raise ValueError("Ce compte existe déjà.")
    wa_raw = (f.get("wa_number") or "").strip()
    wa = norm_phone(wa_raw) if wa_raw else None
    if wa_raw and not wa:
        raise ValueError("Numéro WhatsApp invalide.")
    marital = f.get("marital") if f.get("marital") in ("single", "married", "other") else None
    pwd = (f.get("password") or "").strip() or secrets.token_urlsafe(6)
    if len(pwd) < 8:
        raise ValueError("Mot de passe : 8 caractères minimum.")
    country = (f.get("country") or "").strip() or None
    uid = ex("""INSERT INTO users(email,phone,password_hash,display_name,birthdate,gender,seeking,country_res,country_origin,city,marital,
                profession,bio,goal,interests,pref_age_min,pref_age_max,wa_enc,wa_policy,terms_at,referral_code,lang,created_at,last_seen,status,email_verified,phone_verified)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,18,99,?,'private',?,?,?,?,?,'active',1,?)""",
             (email, phone, generate_password_hash(pwd), name, f["birthdate"], f["gender"], f["seeking"], country, country,
              (f.get("city") or "").strip()[:60] or None, marital, (f.get("profession") or "").strip()[:80] or None,
              (f.get("bio") or "").strip()[:800] or None, f.get("goal") or None, (f.get("interests") or "").strip()[:300] or None,
              encrypt(wa) if wa else None, now(), secrets.token_hex(4), (f.get("lang") or "fr")[:5], now(), now(), 1 if phone else 0))
    from . import goals as goals_svc
    gl = f.getlist("goals") if hasattr(f, "getlist") else (f.get("goals") or f.get("goal"))
    goals_svc.save(uid, gl)
    if photo is not None:
        from . import photos as photos_svc
        try:
            photos_svc.add_by_admin(uid, photo, main=True, reviewer_id=admin_id)
        except ValueError:
            pass  # la photo pourra être ajoutée ensuite depuis la fiche du membre
    bonus = setting_int("welcome.bonus_coins", 0)
    if bonus:
        wallet.grant_promo(uid, bonus, "welcome", uid, f"welcome:{uid}", "Bonus de bienvenue")
    refresh_badges(uid)
    link = None
    if email:
        from ..blueprints.auth import make_token
        t = make_token(uid, "reset", hours=72)
        link = f"{current_app.config['BASE_URL']}/reset/{t}"
        if f.get("send_email"):
            notify.send_email(email, "Votre profil AfroDate a été créé",
                              f"Bonjour {name}, votre profil AfroDate a été créé par notre équipe à votre demande. "
                              f"Choisissez votre mot de passe ici (lien valable 72 h) : {link}")
    audit(admin_id, "user.create_assisted", uid, (email or phone or "")[:80])
    return {"id": uid, "password": pwd, "login": email or phone, "reset_link": link}
