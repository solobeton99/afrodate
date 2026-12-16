import os

from flask import Blueprint, abort, current_app, g, send_from_directory

from ..db import q1
from ..security import has_perm
from ..security import unsign_media

bp = Blueprint("media", __name__)


@bp.route("/media/p/<path:name>")
def public(name):
    if ".." in name or name.startswith("/"):
        abort(404)
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "public"), name, max_age=86400 * 7)
    return r


@bp.route("/media/poster/<name>")
def poster(name):
    """Posters publicitaires finis (jamais les images d'origine) : Publiax/Facebook doivent pouvoir les télécharger."""
    if not name.startswith("poster_") or "/" in name or ".." in name:
        abort(404)
    return send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "posters"), name, max_age=86400)


@bp.route("/media/private/<token>")
def private(token):
    d = unsign_media(token)
    if not d or not g.user or d["u"] != g.user["id"]:
        abort(403)
    name = d["f"]
    if ".." in name or name.startswith("/"):
        abort(403)
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "private"), name, max_age=0)
    r.headers["Cache-Control"] = "private, no-store"
    return r


@bp.route("/media/pending/<int:pid>")
def pending(pid):
    """Photo en attente d'approbation : visible uniquement par son auteur et les modérateurs."""
    p = q1("SELECT * FROM photos WHERE id=? AND status='pending'", (pid,))
    if not p or not g.user or not (g.user["id"] == p["user_id"] or has_perm(g.user, "moderation")):
        abort(404)
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "pending"), p["file"], max_age=0)
    r.headers["Cache-Control"] = "private, no-store"
    return r
