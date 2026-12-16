"""Visiteurs de profil : liste, compteurs cohérents, « nouveau », notification groupée (sans jamais nommer les personnes).

Règles de confidentialité : un membre qui a décoché « Apparaître dans la liste des visiteurs » n'est ni listé, ni compté, ni
mentionné dans les notifications. Les membres bloqués (dans un sens ou dans l'autre) et les comptes inactifs sont exclus.
"""
from ..db import now, q, q1, setting_int, val

VISIBLE = """v.visited_id=? AND v.created_at>? AND u.show_visitors=1 AND u.status='active' AND COALESCE(u.is_synthetic,0)=COALESCE(?,0)
 AND NOT EXISTS(SELECT 1 FROM blocks b WHERE (b.user_id=? AND b.blocked_id=u.id) OR (b.user_id=u.id AND b.blocked_id=?))"""


def _args(me, days):
    return [me["id"], now(delta_days=-days), me["is_synthetic"], me["id"], me["id"]]


def count(me, days=7, since=None):
    """Nombre de personnes distinctes visibles (même règle que la liste => le chiffre correspond toujours)."""
    extra, a = "", _args(me, days)
    if since:
        extra = " AND v.created_at>?"
        a.append(since)
    return val(f"SELECT COUNT(DISTINCT v.visitor_id) FROM visits v JOIN users u ON u.id=v.visitor_id WHERE {VISIBLE}{extra}", a) or 0


def listing(me, days=30, limit=24, offset=0):
    return q(f"SELECT u.*, MAX(v.created_at) at, COUNT(*) n FROM visits v JOIN users u ON u.id=v.visitor_id WHERE {VISIBLE} GROUP BY u.id ORDER BY at DESC LIMIT ? OFFSET ?",
             _args(me, days) + [limit, offset])


def ago(ts):
    """« il y a 2 h » à partir d'un horodatage UTC."""
    from datetime import datetime
    try:
        d = datetime.utcnow() - datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return ""
    m = int(d.total_seconds() // 60)
    if m < 1:
        return "à l'instant"
    if m < 60:
        return f"il y a {m} min"
    if m < 1440:
        return f"il y a {m // 60} h"
    return f"il y a {m // 1440} j"


def notify_new_visitors(force=False):
    """Tâche planifiée : « N personnes ont regardé votre profil », au plus une fois par 24 h et par membre, à partir de `visits.notify_min` (3)."""
    from . import notify
    n_sent, mini = 0, setting_int("visits.notify_min", 3)
    for u in q("SELECT * FROM users WHERE status='active' AND COALESCE(is_synthetic,0)=0 AND id IN (SELECT visited_id FROM visits WHERE created_at>?)", (now(delta_days=-1),)):
        last = u["visits_notified_at"] or ""
        if not force and last > now(delta_hours=-24):
            continue
        since = max(last, u["visits_seen_at"] or "", now(delta_days=-1))
        n = count(u, 1, since)
        if n >= mini or (force and n >= 1):
            notify.send(u["id"], "visits", f"{n} personne{'s' if n > 1 else ''} {'ont' if n > 1 else 'a'} regardé votre profil", "/me/visitors")
            from ..db import ex
            ex("UPDATE users SET visits_notified_at=? WHERE id=?", (now(), u["id"]))
            n_sent += 1
    return n_sent


def stats():
    """Chiffres globaux, sans aucun nom (usage MCP/admin)."""
    out = {}
    for d in (7, 30):
        since = now(delta_days=-d)
        out[f"{d}j"] = dict(visites=val("SELECT COUNT(*) FROM visits WHERE created_at>?", (since,)) or 0, visiteurs_distincts=val("SELECT COUNT(DISTINCT visitor_id) FROM visits WHERE created_at>?", (since,)) or 0,
                            profils_visites=val("SELECT COUNT(DISTINCT visited_id) FROM visits WHERE created_at>?", (since,)) or 0)
    out["membres_qui_se_cachent"] = val("SELECT COUNT(*) FROM users WHERE show_visitors=0 AND status='active' AND COALESCE(is_synthetic,0)=0") or 0
    out["notifications_visites_24h"] = val("SELECT COUNT(*) FROM notifications WHERE kind='visits' AND created_at>?", (now(delta_hours=-24),)) or 0
    return out
