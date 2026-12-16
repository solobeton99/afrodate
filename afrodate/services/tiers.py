"""Paliers de confiance : sans photo → photo non vérifiée → vérifié.

Les limites se règlent dans Admin › Limites (settings `limits.*`) :
- `limits.enabled` : 1 = règles actives ; 0 = tout désactivé (option d'urgence / tests).
- 0 pour un plafond = illimité.
Les administrateurs ne sont jamais limités.
"""
from flask import current_app

from ..db import now, q, setting, setting_int, val

NOPHOTO, UNVERIFIED, VERIFIED = "nophoto", "unverified", "verified"
LABEL = {NOPHOTO: "Sans photo", UNVERIFIED: "Photo non vérifiée", VERIFIED: "Vérifié"}

# (clé, libellé, défaut palier sans photo, défaut palier non vérifié)
LIMITS = [("convos", "Nouvelles conversations par jour", 5, 20), ("likes", "Likes par jour", 10, 0), ("discover", "Profils affichés dans Découvrir (0 = illimité)", 10, 0)]


def enabled():
    return setting("limits.enabled", "0" if current_app.config.get("LIMITS_OFF_FOR_TESTS") else "1") == "1"


def tier(u):
    if not u["main_photo"]:
        return NOPHOTO
    if u["photo_verified"] or u["identity_verified"]:
        return VERIFIED
    return UNVERIFIED


def exempt(u):
    return (not enabled()) or u["role"] != "user" or bool(u["is_synthetic"])


def cap(u, key):
    t = tier(u)
    if exempt(u) or t == VERIFIED:
        return 0
    d = {k: (a, b) for k, _l, a, b in LIMITS}[key]
    return setting_int(f"limits.{key}.{t}", d[0] if t == NOPHOTO else d[1])


def today():
    return now()[:10] + " 00:00:00"


def convos_today(uid):
    """Conversations que `uid` a OUVERTES aujourd'hui (premier message de la paire, sans message préalable de l'autre)."""
    rows = q("SELECT recipient_id r, MIN(id) mid, MIN(created_at) first FROM messages WHERE sender_id=? GROUP BY recipient_id HAVING MIN(created_at)>=?", (uid, today()))
    n = 0
    for r in rows:
        if not val("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=? AND id<?", (r["r"], uid, r["mid"])):
            n += 1
    return n


def likes_today(uid):
    return val("SELECT COUNT(*) FROM likes WHERE from_id=? AND created_at>=?", (uid, today())) or 0


def quota(u):
    """État pour l'affichage : paliers + restes du jour."""
    t = tier(u)
    c, l = cap(u, "convos"), cap(u, "likes")
    return dict(tier=t, label=LABEL[t], convos_cap=c, convos_left=max(0, c - convos_today(u["id"])) if c else None,
                likes_cap=l, likes_left=max(0, l - likes_today(u["id"])) if l else None, active=not exempt(u) and t != VERIFIED)


def can_attach(u):
    """Photos / vocaux / vidéos en chat : réservé aux profils vérifiés."""
    return exempt(u) or tier(u) == VERIFIED


def can_use_verified_zone(u):
    """Événements, speed dating, salons, lives : réservés aux profils vérifiés."""
    return exempt(u) or tier(u) == VERIFIED


def hidden_sql():
    """Clause SQL : sans photo = invisible pour les autres (si règles actives)."""
    return " AND (u.main_photo IS NOT NULL AND u.main_photo<>'')" if enabled() else ""


def status():
    return dict(enabled=enabled(), limits={f"{k}.{t}": setting_int(f"limits.{k}.{t}", d) for k, _l, a, b in LIMITS for t, d in ((NOPHOTO, a), (UNVERIFIED, b))},
                counts={t: n for t, n in ((NOPHOTO, val("SELECT COUNT(*) FROM users WHERE role='user' AND status='active' AND COALESCE(is_synthetic,0)=0 AND (main_photo IS NULL OR main_photo='')") or 0),
                                          (VERIFIED, val("SELECT COUNT(*) FROM users WHERE role='user' AND status='active' AND COALESCE(is_synthetic,0)=0 AND main_photo<>'' AND (photo_verified=1 OR identity_verified=1)") or 0))})
