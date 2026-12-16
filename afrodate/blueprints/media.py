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
    owner = q1("SELECT user_id FROM photos WHERE file=? AND private=1", (name,))
    if owner and owner["user_id"] != g.user["id"]:  # visiteur : filigrane à son nom sur chaque photo (dissuade les fuites)
        wm = _watermarked(os.path.join(current_app.config["UPLOAD_DIR"], "private", name), f"AfroDate · {g.user['display_name']} · #{g.user['id']}")
        if wm:
            r = current_app.response_class(wm, mimetype="image/jpeg")
            r.headers["Cache-Control"] = "private, no-store"
            r.headers["Content-Disposition"] = "inline"
            return r
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "private"), name, max_age=0)
    r.headers["Cache-Control"] = "private, no-store"
    return r


def _watermarked(path, text):
    try:
        import io
        from PIL import Image, ImageDraw, ImageFont
        im = Image.open(path).convert("RGBA")
        lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        size = max(14, im.size[0] // 22)
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:
            font = ImageFont.load_default()
        step = size * 4
        for y in range(-im.size[1], im.size[1] * 2, step):
            d.text((im.size[0] // 8 + (y // step % 2) * size * 3, y // 2 + im.size[1] // 4), text, fill=(255, 255, 255, 70), font=font)
        lay = lay.rotate(25, resample=Image.BICUBIC)
        out = Image.alpha_composite(im, lay).convert("RGB")
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=82)
        return buf.getvalue()
    except Exception:
        return None


@bp.route("/media/pending/<int:pid>")
def pending(pid):
    """Photo en attente d'approbation : visible uniquement par son auteur et les modérateurs."""
    p = q1("SELECT * FROM photos WHERE id=? AND status='pending'", (pid,))
    if not p or not g.user or not (g.user["id"] == p["user_id"] or has_perm(g.user, "moderation")):
        abort(404)
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "pending"), p["file"], max_age=0)
    r.headers["Cache-Control"] = "private, no-store"
    return r
