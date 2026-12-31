"""Modération des photos de profil : TOUTE photo envoyée attend l'approbation d'un modérateur avant d'être visible.
Les fichiers en attente vivent dans /pending (jamais servi publiquement) et ne sont déplacés qu'à l'approbation."""
import os
import shutil

from flask import current_app

from ..db import ex, now, q, q1, val
from ..security import save_image
from . import notify

MAX_PENDING = 20


def _dir(sub):
    return os.path.join(current_app.config["UPLOAD_DIR"], sub)


def submit(uid, file_storage, private=False, main=False):
    """Enregistre la photo en attente. Retourne l'id ou None (fichier invalide / trop de photos en attente)."""
    if not file_storage or not file_storage.filename:
        return None
    if val("SELECT COUNT(*) FROM photos WHERE user_id=? AND status='pending'", (uid,)) >= MAX_PENDING:
        return None
    name = save_image(file_storage, subdir="pending")
    if not name:
        return None
    if main:  # une nouvelle photo principale remplace la précédente en attente
        for old in q("SELECT * FROM photos WHERE user_id=? AND status='pending' AND is_main=1", (uid,)):
            remove_files(old)
            ex("DELETE FROM photos WHERE id=?", (old["id"],))
    risk = 0
    try:
        from . import nsfw
        with open(os.path.join(_dir("pending"), name), "rb") as fh:
            risk = nsfw.score(fh.read())
    except Exception:  # noqa — la pré-analyse ne bloque jamais l'envoi
        risk = 0
    pid = ex("INSERT INTO photos(user_id,file,private,status,is_main,created_at,risk) VALUES(?,?,?,'pending',?,?,?)", (uid, name, 1 if private else 0, 1 if main else 0, now(), risk))
    from . import funnel
    funnel.once("first_photo_uploaded", uid)
    return pid


def location(p):
    """Sous-dossier où se trouve le fichier d'une photo selon son statut."""
    return "pending" if p["status"] == "pending" else ("private" if p["private"] else "public")


def remove_files(p):
    try:
        os.remove(os.path.join(_dir(location(p)), p["file"]))
    except OSError:
        pass


def approve(pid, reviewer_id=None):
    p = q1("SELECT * FROM photos WHERE id=? AND status='pending'", (pid,))
    if not p:
        raise ValueError("photo introuvable ou déjà traitée")
    dest = "private" if p["private"] else "public"
    os.makedirs(_dir(dest), exist_ok=True)
    shutil.move(os.path.join(_dir("pending"), p["file"]), os.path.join(_dir(dest), p["file"]))
    ex("UPDATE photos SET status='ok', decided_at=? WHERE id=?", (now(), pid))
    if p["is_main"] and not p["private"]:
        from ..blueprints.me import apply_main_photo
        apply_main_photo(p["user_id"], p["file"])
    from .core import refresh_badges
    refresh_badges(p["user_id"])
    notify.send(p["user_id"], "photo_ok", name="", link="/me/complete/media")
    return {"ok": True, "photo_id": pid}


def reject(pid, reason="", reviewer_id=None):
    p = q1("SELECT * FROM photos WHERE id=? AND status='pending'", (pid,))
    if not p:
        raise ValueError("photo introuvable ou déjà traitée")
    remove_files(p)
    ex("UPDATE photos SET status='rejected', reason=?, decided_at=? WHERE id=?", ((reason or "Photo non conforme aux règles")[:300], now(), pid))
    notify.send(p["user_id"], "photo_ko", name=(reason or "")[:120], link="/me/complete/media")
    return {"ok": True, "photo_id": pid}


def pending_count():
    return val("SELECT COUNT(*) FROM photos WHERE status='pending'")


def pending_list(limit=50):
    return q("SELECT p.*, u.display_name, u.album_price FROM photos p JOIN users u ON u.id=p.user_id WHERE p.status='pending' ORDER BY p.risk DESC, p.id LIMIT ?", (int(limit),))


def cap(u, private):
    """Plafond de photos (publiques ou privées) : gratuit = réglage admin (10 par défaut), VIP = réglage VIP ; 0 = illimité ; l'équipe n'est jamais limitée."""
    from ..db import setting_int
    if u["role"] != "user":
        return 0
    kind = "private" if private else "public"
    vip = bool(u["premium_tier"] and u["premium_until"] and u["premium_until"] > now())
    return setting_int(f"photos.max_{kind}_vip" if vip else f"photos.max_{kind}", 30 if vip else 10)


def used(uid, private):
    return val("SELECT COUNT(*) FROM photos WHERE user_id=? AND private=? AND status IN ('ok','pending')", (uid, 1 if private else 0)) or 0


def add_by_admin(uid, file_storage, private=False, main=False, reviewer_id=None):
    """Photo envoyée par un admin pour un membre (ex. reçue par WhatsApp) : approuvée tout de suite, sauf risque élevé.
    Retourne {'ok', 'photo_id', 'status'} ou lève ValueError."""
    pid = submit(uid, file_storage, private=private, main=main)
    if not pid:
        raise ValueError("Image invalide (JPEG/PNG/WebP, 8 Mo max) ou trop de photos en attente.")
    risk = val("SELECT risk FROM photos WHERE id=?", (pid,)) or 0
    if risk and risk >= 0.6:
        return {"ok": True, "photo_id": pid, "status": "pending", "note": "risque élevé : laissée en modération"}
    approve(pid, reviewer_id)
    return {"ok": True, "photo_id": pid, "status": "ok"}
