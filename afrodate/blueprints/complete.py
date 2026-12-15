"""Compléter mon profil : hub, formulaires par catégorie, médias, récompenses."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import ex, now, q, q1, val
from ..i18n import _
from ..profilespec import INTERESTS, REWARDS, SECTIONS
from ..security import save_audio, save_image, sign_media
from ..services import profilecomplete as pc
from ..services import photos as photos_svc
from .me import _save_video_public
from ..security import login_required

bp = Blueprint("complete", __name__)

LABEL = {"about": "À propos de moi", "intentions": "Mes intentions amoureuses", "family": "Ma situation familiale", "lifestyle": "Mon style de vie",
         "interests": "Mes centres d'intérêt", "partner": "Mon partenaire idéal", "presentation": "Ma présentation", "media": "Mes photos et médias"}


def _next_key(key):
    ks = [s["key"] for s in SECTIONS]
    i = ks.index(key)
    return ks[i + 1] if i + 1 < len(ks) else None


@bp.route("/me/complete")
@login_required
def hub():
    u = g.user
    prog = dict(pc.all_progress(u))
    total = pc.overall(u)
    got = {r["ref_id"] for r in q("SELECT ref_id FROM ledger WHERE user_id=? AND ref_type='profile'", (u["id"],))}
    ladder = [dict(pct=p, amt=a, done=str(p) in {str(x) for x in got}, reached=total >= p) for p, a in REWARDS]
    nxt = next((s["key"] for s in SECTIONS if prog[s["key"]] < 100), None)
    return render_template("me/complete.html", sections=SECTIONS, prog=prog, total=total, ladder=ladder, nxt=nxt)


@bp.route("/me/complete/<key>", methods=["GET", "POST"])
@login_required
def section(key):
    s = pc.SEC.get(key)
    if not s:
        abort(404)
    u = g.user
    if request.method == "POST":
        if key == "media":
            _save_media(u)
        else:
            pc.save_section(u, key, request.form)
        got = pc.claim_rewards(u["id"])
        flash(_("Enregistré.") + (f" 🎉 +{got} AfroCoins" if got else ""), "ok")
        nk = _next_key(key) if request.form.get("go") == "next" else None
        return redirect(url_for("complete.section", key=nk) if nk else url_for("complete.hub"))
    x = pc.get_x(u)
    vals = {f["name"]: pc.read(u, f, x) for f in s["fields"]}
    suggestion = None
    if key == "presentation" and request.args.get("suggest"):
        suggestion = pc.suggest_intro(u)
    extra = {}
    if key == "media":
        photos = q("SELECT * FROM photos WHERE user_id=? ORDER BY id DESC", (u["id"],))
        extra = dict(photos=[p for p in photos if not p["private"] and p["status"] == "ok"], priv=[(p, sign_media(p["file"], u["id"])) for p in photos if p["private"] and p["status"] == "ok"],
                     waiting=[p for p in photos if p["status"] == "pending"], refused=[p for p in photos if p["status"] == "rejected"], items=pc.media_items(u))
    return render_template("me/complete_section.html", s=s, vals=vals, suggestion=suggestion, interests=INTERESTS, label=LABEL, pct=pc.section_progress(u, key), nxt=_next_key(key), **extra)


def _save_media(u):
    uid = u["id"]
    sent = [photos_svc.submit(uid, request.files.get("photo"), main=True)]
    n_pub = val("SELECT COUNT(*) FROM photos WHERE user_id=? AND private=0 AND status IN ('ok','pending')", (uid,))
    sent += [photos_svc.submit(uid, fl) for fl in request.files.getlist("gallery")[: max(0, 10 - n_pub)]]
    sent += [photos_svc.submit(uid, fl, private=True) for fl in request.files.getlist("private_album")[:10]]
    if any(sent):
        flash(_("Photos envoyées : elles seront visibles après approbation par un modérateur."), "ok")
    v = save_audio(request.files.get("voice"), subdir="public")
    if v:
        ex("UPDATE users SET voice_file=? WHERE id=?", (v, uid))
    vf = request.files.get("video")
    if vf and vf.filename:
        name = _save_video_public(vf)
        if name:
            ex("UPDATE users SET video_file=? WHERE id=?", (name, uid))
        else:
            flash(_("Vidéo invalide (MP4 ou WebM, 10 Mo maximum)."), "error")
