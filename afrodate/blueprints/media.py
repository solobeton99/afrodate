import os

from flask import Blueprint, abort, current_app, g, send_from_directory

from ..db import q1
from ..security import unsign_media

bp = Blueprint("media", __name__)


@bp.route("/media/p/<path:name>")
def public(name):
    if ".." in name or name.startswith("/"):
        abort(404)
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "public"), name, max_age=86400 * 7)
    return r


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
