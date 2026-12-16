"""Fonctionnalités premium : gratuites tant que le seuil de membres réels n'est pas atteint, puis payantes en AfroCoins.

Règles (décidées avec Alain) :
- Tant que le site compte moins de `premium.threshold` membres RÉELS actifs (1000 par défaut), tout est gratuit
  (sauf fonctionnalité réglée sur « toujours payante »).
- Dès le seuil atteint, l'activation est définitive (« collante ») ; elle se pilote aussi à la main (`premium.force` : auto / on / off).
- Une fois actif : les membres premium (badge actif) ont les fonctionnalités incluses si `vip_included`, les autres paient
  le prix en AfroCoins (FCFA ÷ valeur du coin) ; un déblocage payé est définitif pour la cible concernée (ex. une personne).
- Jamais de faux chiffres : le compteur n'inclut ni comptes fictifs/démo ni comptes suspendus.
"""
import math

from ..db import audit, ex, now, q1, set_setting, setting, setting_int, val
from . import wallet

MODES = {"threshold": "Gratuite jusqu'au seuil de membres", "always": "Toujours payante", "free": "Toujours gratuite"}


def real_users():
    return val("SELECT COUNT(*) FROM users WHERE role='user' AND status='active' AND COALESCE(is_synthetic,0)=0") or 0


def status():
    """État global : active (paiements en vigueur ?), compteur réel, seuil, activation."""
    force, thr, n = setting("premium.force", "auto"), max(1, setting_int("premium.threshold", 1000)), real_users()
    act = setting("premium.activated_at", "")
    if force == "on":
        active = True
    elif force == "off":
        active = False
    else:
        if not act and n >= thr:
            act = now()
            set_setting("premium.activated_at", act)
            audit(None, "premium.activated", str(n), f"seuil {thr} atteint")
        active = bool(act)
    return dict(active=active, force=force, users=n, threshold=thr, remaining=max(0, thr - n), activated_at=act or None)


def get(code):
    return q1("SELECT * FROM premium_features WHERE code=?", (code,))


def coins_for(price_xaf):
    return int(math.ceil(price_xaf / wallet.coin_value_xaf())) if price_xaf else 0


def is_vip(u):
    return bool(u["premium_tier"] and u["premium_until"] and u["premium_until"] > now())


def entitlement(u, code, target_id=0):
    """state ∈ free | included | unlocked | locked | disabled ; + prix en FCFA et en AfroCoins."""
    f = get(code)
    if not f:
        return dict(state="free", price_xaf=0, coins=0, label=code)
    out = dict(price_xaf=f["price_xaf"], coins=coins_for(f["price_xaf"]), label=f["label"])
    if not f["enabled"]:
        return dict(out, state="disabled")
    if f["mode"] == "free" or u["role"] != "user" or not f["price_xaf"]:
        return dict(out, state="free")
    if f["mode"] == "threshold" and not status()["active"]:
        return dict(out, state="free")
    if f["vip_included"] and is_vip(u):
        return dict(out, state="included")
    if q1("SELECT 1 FROM feature_unlocks WHERE user_id=? AND feature=? AND target_id=?", (u["id"], code, target_id)):
        return dict(out, state="unlocked")
    return dict(out, state="locked")


def allowed(u, code, target_id=0):
    return entitlement(u, code, target_id)["state"] in ("free", "included", "unlocked")


def unlock(u, code, target_id=0):
    """Débite les AfroCoins (idempotent) et enregistre le déblocage. Lève wallet.InsufficientFunds."""
    e = entitlement(u, code, target_id)
    if e["state"] != "locked":
        return e
    wallet.spend_coins(u["id"], e["coins"], "feature", target_id, f"feat:{u['id']}:{code}:{target_id}", e["label"])
    ex("INSERT OR IGNORE INTO feature_unlocks(user_id,feature,target_id,coins,created_at) VALUES(?,?,?,?,?)", (u["id"], code, target_id, e["coins"], now()))
    return dict(e, state="unlocked")
