"""Règles de RÉCEPTION des cadeaux : anti-arnaque (comptes créés uniquement pour toucher des cadeaux).
Réglages admin : gifts.recv_require_email (1/0), gifts.recv_min_days (jours d'ancienneté), blocage par membre (users.gifts_blocked)."""
from datetime import datetime

from ..db import q1, setting_int


def rules():
    return {"require_email": setting_int("gifts.recv_require_email", 1), "min_days": setting_int("gifts.recv_min_days", 7),
            "email_bonus": setting_int("email.verify_bonus_coins", 10)}


def can_receive(u):
    """(ok, code, message pour le destinataire). code : blocked | email | age | ''."""
    if u["role"] != "user" or u["is_synthetic"]:
        return True, "", ""
    if u["gifts_blocked"]:
        return False, "blocked", "La réception de cadeaux est désactivée sur votre compte. Contactez l'assistance."
    r = rules()
    if r["require_email"]:
        has_email_ok = bool(u["email_verified"]) or (not u["email"] and bool(u["phone_verified"]))
        if not has_email_ok:
            return False, "email", "Confirmez votre e-mail pour pouvoir recevoir des cadeaux."
    if r["min_days"]:
        try:
            age = (datetime.utcnow() - datetime.strptime((u["created_at"] or "")[:19], "%Y-%m-%d %H:%M:%S")).days
        except ValueError:
            age = 9999
        if age < r["min_days"]:
            left = r["min_days"] - age
            return False, "age", f"Les cadeaux seront activés sur votre compte dans {left} jour(s)."
    return True, "", ""
