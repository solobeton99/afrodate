"""Relances automatiques (tâche horaire) : messages non lus, membres inactifs. Chaque membre reçoit au plus 1 relance / 3 jours
(`digest.min_days`) ; passe par notify.send donc respecte e-mail/push et les préférences. `force=True` ignore le délai (tests)."""
from ..db import ex, now, q, setting_int, val
from . import notify


def run(force=False):
    gap = setting_int("digest.min_days", 3)
    since = now(delta_days=-gap)
    sent = 0
    for u in q("SELECT * FROM users WHERE status='active' AND COALESCE(is_synthetic,0)=0 AND role='user'"):
        if not force and (u["digest_at"] or "") > since:
            continue
        unread = val("SELECT COUNT(*) FROM messages WHERE recipient_id=? AND read_at IS NULL AND deleted_all=0 AND created_at<? AND created_at>?", (u["id"], now(delta_hours=-2), now(delta_days=-7)))
        if unread:
            notify.send(u["id"], "digest_unread", f"Vous avez {unread} message{'s' if unread > 1 else ''} non lu{'s' if unread > 1 else ''}", "/messages")
        elif (u["last_seen"] or "") and u["last_seen"] < now(delta_days=-7) and u["last_seen"] > now(delta_days=-60):
            new = val("SELECT COUNT(*) FROM users WHERE status='active' AND created_at>? AND id!=?", (u["last_seen"], u["id"]))
            if new:
                notify.send(u["id"], "digest_inactive", f"{new} nouveau{'x' if new > 1 else ''} profil{'s' if new > 1 else ''} depuis votre dernière visite", "/discover")
            else:
                continue
        else:
            continue
        ex("UPDATE users SET digest_at=? WHERE id=?", (now(), u["id"]))
        sent += 1
    return sent
