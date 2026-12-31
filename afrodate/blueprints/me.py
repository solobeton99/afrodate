import json
import os
import random
import secrets
from datetime import datetime

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for)
from werkzeug.security import check_password_hash

from ..db import audit, consent_log, ex, now, q, q1, setting, setting_int, val
from ..i18n import _
from ..security import (_fernet, client_ip, decrypt, encrypt, login_required, norm_phone, save_audio, save_image, sign_media, throttle)
from ..services import visits as visits_svc
from ..services import album as album_svc
from ..services import funnel, notify, tiers, wallet
from ..services import photos as photos_svc
from ..services.core import COMMUNITY_LABEL, age_of, compat_breakdown, compatibility, completion, grant_badge, is_online, refresh_badges, user_badges

bp = Blueprint("me", __name__)

from ..services.goals import GOALS as _G
GOALS = [(k, l) for k, l, _e in _G]
MARITAL = [("single", "Célibataire"), ("married", "Marié(e)"), ("divorced", "Divorcé(e)"), ("widowed", "Veuf(ve)"), ("separated", "Séparé(e)"), ("other", "Autre")]
EDU = [("secondary", "Secondaire"), ("bachelor", "Licence / Bac+3"), ("master", "Master / Bac+5"), ("doctorate", "Doctorat"), ("vocational", "Formation professionnelle")]
LANGS_SPOKEN = "Français,Anglais,Portugais,Espagnol,Arabe,Swahili,Lingala,Wolof,Bambara,Yoruba,Igbo,Hausa,Zoulou,Pidgin,Ewondo,Douala,Bassa"
CHALLENGES = ["Levez la main droite", "Touchez votre oreille gauche", "Faites un pouce levé", "Clignez deux fois des yeux", "Montrez deux doigts"]


@bp.route("/me")
@login_required
def dashboard():
    uid = g.user["id"]
    wallet.release_due(uid)
    sugg = suggestions(g.user, 4)
    stats = dict(
        likes=val("SELECT COUNT(*) FROM likes WHERE to_id=?", (uid,)),
        matches=val("SELECT COUNT(*) FROM likes a JOIN likes b ON a.from_id=b.to_id AND a.to_id=b.from_id WHERE a.from_id=?", (uid,)),
        visitors=visits_svc.count(g.user, 7),
    )
    pend_gifts = q("SELECT gs.*, g.emoji, g.name gname, u.display_name FROM gift_sends gs JOIN gifts g ON g.id=gs.gift_id JOIN users u ON u.id=gs.from_id WHERE gs.to_id=? AND gs.status='pending'", (uid,))
    pend_wa = q("SELECT w.*, u.display_name FROM wa_requests w JOIN users u ON u.id=w.requester_id WHERE w.owner_id=? AND w.status='pending'", (uid,))
    return render_template("me/dashboard.html", sugg=sugg, stats=stats, pend_gifts=pend_gifts, pend_wa=pend_wa, wallet=wallet.summary(uid))


@bp.route("/more")
@login_required
def more():
    """Menu secondaire : tous les modules, sans surcharger l'écran principal."""
    return render_template("me/more.html")


def visible_filter(viewer):
    """Clause SQL commune : profils découvrables par `viewer`."""
    return ("u.status='active' AND u.invisible=0 AND u.id!=? AND u.birthdate IS NOT NULL "
            "AND u.id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?) AND u.id NOT IN (SELECT user_id FROM blocks WHERE blocked_id=?) "
            "AND (u.email IS NULL OR u.email NOT LIKE '%@demo.afrodate.org' OR ? LIKE '%@demo.afrodate.org') "
            "AND COALESCE(u.is_synthetic,0)=?" + tiers.hidden_sql(), [viewer["id"]] * 3 + [viewer["email"] or "", viewer["is_synthetic"] or 0])


def gender_clause(viewer):
    clause, args = "", []
    if viewer["seeking"] in ("man", "woman"):
        clause += " AND u.gender=?"
        args.append(viewer["seeking"])
    if viewer["gender"]:
        clause += " AND (u.seeking='both' OR u.seeking=?)"
        args.append(viewer["gender"])
    return clause, args


def suggestions(viewer, n=6):
    base, a = visible_filter(viewer)
    gc, ga = gender_clause(viewer)
    rows = q(f"""SELECT u.* FROM users u WHERE {base}{gc} AND u.id NOT IN (SELECT to_id FROM likes WHERE from_id=?) AND u.id NOT IN (SELECT to_id FROM passes WHERE from_id=?)
                 ORDER BY u.id DESC LIMIT 200""", a + ga + [viewer["id"], viewer["id"]])
    scored = sorted(rows, key=lambda r: -(compatibility(viewer, r) + (8 if r["photo_verified"] else 0) + (5 if r["main_photo"] else -10)))
    return [(r, compatibility(viewer, r)) for r in scored[:n]]


# ------------------------------------------------------------- onboarding
# (clé, facultatif) — « birth » n'apparaît que pour les comptes créés avec Google
ONB = [("birth", False), ("you", False), ("place", False), ("photo", True), ("goals", True), ("bio", True), ("whatsapp", True), ("verify", True)]


def onb_steps(u):
    return [k for k, _o in ONB if k != "birth" or not u["birthdate"]]


def onb_next(u):
    """Première étape utile : on ne redemande jamais ce qui est déjà rempli."""
    if not u["birthdate"]:
        return "birth"
    if not u["gender"] or not u["seeking"]:
        return "you"
    if not u["country_res"]:
        return "place"
    if not u["main_photo"] and not val("SELECT COUNT(*) FROM photos WHERE user_id=? AND status='pending'", (u["id"],)):
        return "photo"
    if not (u["goals"] or "").strip(","):
        return "goals"
    if not u["bio"]:
        return "bio"
    return "whatsapp" if not u["wa_enc"] else "verify"


def _onb_save(u, step, f):
    """Enregistre une étape. Retourne un message d'erreur ou None."""
    uid = u["id"]
    if step == "birth":
        from .auth import account_completed, birth_error, read_birthdate
        birth = read_birthdate(f)
        err = birth_error(birth)
        if err:
            funnel.errors([err])
            return _("AfroDate est réservé aux personnes de 18 ans et plus.") if err == "underage" else _("Date de naissance invalide.")
        if not f.get("terms"):
            funnel.errors(["terms"])
            return _("Vous devez accepter les conditions générales.")
        ex("UPDATE users SET newsletter=?, birthdate=?, terms_at=? WHERE id=?", (1 if f.get("marketing") else 0, birth, now(), uid))
        account_completed(uid, u["email"], f, "google" if u["oauth_provider"] == "google" else "social")
    elif step == "you":
        if f.get("gender") not in ("man", "woman") or f.get("seeking") not in ("man", "woman", "both"):
            return _("Choisissez une réponse à chaque question.")
        ex("UPDATE users SET gender=?, seeking=? WHERE id=?", (f["gender"], f["seeking"], uid))
    elif step == "place":
        if not q1("SELECT 1 FROM countries WHERE code=? AND active=1", (f.get("country") or "",)):
            return _("Choisissez votre pays.")
        ex("UPDATE users SET country_res=?, country_origin=COALESCE(country_origin,?), city=COALESCE(NULLIF(?,''),city) WHERE id=?", (f["country"], f["country"], (f.get("city") or "").strip()[:60], uid))
    elif step == "photo":
        if not photos_svc.submit(uid, request.files.get("photo"), main=True):
            return _("Ajoutez une photo (JPG ou PNG, 8 Mo maximum) ou passez cette étape.")
    elif step == "goals":
        from ..services import goals as goals_svc
        if not goals_svc.clean(f.getlist("goals")):
            return _("Choisissez au moins un objectif ou passez cette étape.")
        goals_svc.save(uid, f.getlist("goals"))
    elif step == "bio":
        if not (f.get("bio") or "").strip():
            return _("Écrivez quelques mots ou passez cette étape.")
        ex("UPDATE users SET bio=? WHERE id=?", (f["bio"].strip()[:600], uid))
    elif step == "whatsapp":
        num = norm_phone(f.get("wa_number"))
        if not num:
            return _("Numéro WhatsApp invalide (format international, ex. +237...).")
        ex("UPDATE users SET wa_enc=?, wa_policy='private' WHERE id=?", (encrypt(num), uid))
    return None


def _onb_finish(uid):
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    if u["gender"] and u["seeking"] and u["country_res"] and not u["onboarded_at"]:
        ex("UPDATE users SET onboarded_at=? WHERE id=?", (now(), uid))
        funnel.once("onboarding_completed", uid)
    refresh_badges(uid)


@bp.route("/onboarding", methods=["GET", "POST"])
@login_required
def onboarding():
    """Profil complété petit à petit après la création du compte : une question par écran, étapes facultatives à passer."""
    from .auth import MONTHS
    from ..services import metaads, webstats
    u = g.user
    steps = onb_steps(u)
    optional = {k for k, o in ONB if o}
    step = request.values.get("step") or onb_next(u)
    if step not in steps or (not u["birthdate"] and step != "birth"):
        step = steps[0] if u["birthdate"] else "birth"
    error = None
    if request.method == "POST":
        skip = request.form.get("skip") and step in optional
        error = None if skip or step == "verify" else _onb_save(u, step, request.form)
        if not error:
            i = steps.index(step)
            nxt = steps[i + 1] if i + 1 < len(steps) else None
            if step == "place" or nxt is None:
                _onb_finish(u["id"])  # l'essentiel est là : le membre peut déjà découvrir et écrire
            if step == "birth":
                nxt = "you"
            if nxt:
                return redirect(url_for("me.onboarding", step=nxt))
            flash(_("Bravo, votre profil est prêt ! Découvrez les membres."), "ok")
            return redirect(url_for("discover.index"))
    else:
        funnel.once("onboarding_started", u["id"])
        g.fbq_event = metaads.pop_browser_event()  # une seule fois, juste après la création réelle du compte
    guess = u["country_res"] or webstats.country_of(request.headers, client_ip())
    y = datetime.utcnow().year
    i = steps.index(step)
    return render_template("me/onboarding.html", step=step, n=i + 1, total=len(steps), pct=int(100 * (i + 1) / (len(steps) + 1)), optional=step in optional, error=error, guess=guess, f=request.form,
                           months=MONTHS, years=range(y - 18, y - 100, -1), prev=steps[i - 1] if i and steps[i - 1] != "birth" else None), 400 if error else 200


def set_main_photo(uid, name):
    """Photo principale déjà validée (démo / import) : applique et référence dans la galerie."""
    apply_main_photo(uid, name)
    ex("INSERT INTO photos(user_id,file,private,created_at) VALUES(?,?,0,?)", (uid, name, now()))


def apply_main_photo(uid, name):
    """Fixe la photo principale (fichier déjà dans /public) et gère le renouvellement de la vérification photo."""
    from ..services import faceverify
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    new_hash = None
    try:
        with open(os.path.join(current_app.config["UPLOAD_DIR"], "public", name), "rb") as fh:
            new_hash = faceverify.dhash(fh.read())
    except Exception:  # noqa
        pass
    ex("UPDATE users SET main_photo=?, photo_hash=? WHERE id=?", (name, new_hash, uid))
    try:
        from ..services import profile_share
        profile_share.ensure_profile_post(uid)  # OUI Facebook déjà donné : la photo vient d'être approuvée -> file admin
    except Exception:  # noqa  (ne jamais bloquer l'approbation d'une photo)
        pass
    # renouvellement exigé seulement si la photo change significativement (empreinte perceptuelle)
    base = u["photo_hash"] if u else None
    if u and not base and u["main_photo"]:
        try:
            with open(os.path.join(current_app.config["UPLOAD_DIR"], "public", u["main_photo"]), "rb") as fh:
                base = faceverify.dhash(fh.read())
        except Exception:  # noqa
            pass
    if u and u["photo_verified"] and faceverify.distance(base, new_hash) > setting_int("verif.photo_change_threshold", 10):
        ex("UPDATE users SET photo_verified=0 WHERE id=?", (uid,))
        refresh_badges(uid)
        notify.send(uid, "security", name="Votre photo principale a changé de façon importante : renouvelez la vérification photo.", link="/me/verify")


# ------------------------------------------------------------------ profil
@bp.route("/me/profile", methods=["GET", "POST"])
@login_required
def profile_edit():
    u = g.user
    if request.method == "POST":
        f = request.form
        h = f.get("height")
        height = int(h) if (h or "").isdigit() and 120 <= int(h) <= 230 else None
        langs = ",".join(f.getlist("languages"))
        ex("""UPDATE users SET display_name=?, gender=?, seeking=?, country_origin=?, country_res=?, city=?, profession=?, education=?, marital=?, languages=?,
              religion=?, height=?, interests=?, bio=?, diaspora=?, video_url=?, community=?, distance_ok=?, travel_country=? WHERE id=?""",
           ((f.get("display_name") or u["display_name"]).strip()[:40], f.get("gender") or u["gender"], f.get("seeking") or u["seeking"],
            f.get("country_origin"), f.get("country_res"), (f.get("city") or "").strip()[:60], (f.get("profession") or "")[:80], f.get("education"),
            f.get("marital"), langs, (f.get("religion") or "")[:40], height, (f.get("interests") or "")[:300], (f.get("bio") or "")[:800],
            1 if f.get("diaspora") else 0, (f.get("video_url") or "")[:200] if (f.get("video_url") or "").startswith("https://") else None,
            f.get("community") if f.get("community") in COMMUNITY_LABEL else None, 1 if f.get("distance_ok") else 0,
            (f.get("travel_country") or None) if q1("SELECT 1 FROM countries WHERE code=?", (f.get("travel_country"),)) else None, u["id"]))
        from ..services import goals as goals_svc
        goals_svc.save(u["id"], f.getlist("goals"))
        sent = [photos_svc.submit(u["id"], request.files.get("photo"), main=True)]
        sent += [photos_svc.submit(u["id"], fl) for fl in request.files.getlist("gallery")[:6]]
        sent += [photos_svc.submit(u["id"], fl, private=True) for fl in request.files.getlist("private_album")[:10]]
        if any(sent):
            flash(_("Photos envoyées : elles seront visibles après approbation par un modérateur."), "ok")
        refresh_badges(u["id"])
        flash(_("Profil enregistré."), "ok")
        return redirect(url_for("me.profile_edit"))
    photos = q("SELECT * FROM photos WHERE user_id=? ORDER BY id DESC", (u["id"],))
    priv = [(p, sign_media(p["file"], u["id"]) if p["status"] == "ok" else "") for p in photos if p["private"]]
    return render_template("me/profile_edit.html", goals=GOALS, marital=MARITAL, edu=EDU, spoken=LANGS_SPOKEN.split(","), photos=[p for p in photos if not p["private"] and p["status"] == "ok"], priv=[(p, t) for p, t in priv if p["status"] == "ok"], waiting=[p for p in photos if p["status"] == "pending"], refused=[p for p in photos if p["status"] == "rejected"])


# ------------------------------------------------------------ mes photos (public / privées)
@bp.route("/me/photos")
@login_required
def my_photos():
    uid = g.user["id"]
    tab = "private" if request.args.get("tab") == "private" else "public"
    rows = q("SELECT * FROM photos WHERE user_id=? ORDER BY id DESC", (uid,))
    ok = [p for p in rows if p["status"] == "ok"]
    pub = [p for p in ok if not p["private"]]
    priv = [(p, sign_media(p["file"], uid)) for p in ok if p["private"]]
    return render_template("me/photos.html", tab=tab, pub=pub, priv=priv, main=g.user["main_photo"],
                           waiting=[p for p in rows if p["status"] == "pending"], refused=[p for p in rows if p["status"] == "rejected"][:5],
                           album_ok=album_svc.enabled(), cap_pub=photos_svc.cap(g.user, False), cap_priv=photos_svc.cap(g.user, True),
                           used_pub=photos_svc.used(uid, False), used_priv=photos_svc.used(uid, True))


@bp.route("/me/photos/upload", methods=["POST"])
@login_required
def my_photos_upload():
    private = request.form.get("kind") == "private"
    files = [f for f in request.files.getlist("photos") if f and f.filename][: (10 if private else 6)]
    cap = photos_svc.cap(g.user, private)
    if cap:
        room = max(0, cap - photos_svc.used(g.user["id"], private))
        if len(files) > room:
            files = files[:room]
            flash(_("Limite atteinte : %(n)s photos maximum dans cette catégorie. Supprimez-en pour en ajouter d'autres.", n=cap) if room == 0 else _("Seules les premières photos ont été prises : limite de %(n)s dans cette catégorie.", n=cap), "error")
    sent = [photos_svc.submit(g.user["id"], f, private=private) for f in files]
    if any(sent):
        flash(_("Photos envoyées : elles seront visibles après approbation par un modérateur."), "ok")
    elif files:
        flash(_("Aucune photo n'a pu être envoyée (format invalide ou trop de photos en attente)."), "error")
    return redirect(url_for("me.my_photos", tab="private" if private else "public"))


@bp.route("/me/photos/<int:pid>/main", methods=["POST"])
@login_required
def my_photos_main(pid):
    """Un clic : cette photo publique (déjà validée) devient la photo de profil."""
    p = q1("SELECT * FROM photos WHERE id=? AND user_id=? AND private=0 AND status='ok'", (pid, g.user["id"]))
    if not p:
        abort(404)
    apply_main_photo(g.user["id"], p["file"])
    ex("UPDATE photos SET is_main=0 WHERE user_id=?", (g.user["id"],))
    ex("UPDATE photos SET is_main=1 WHERE id=?", (pid,))
    refresh_badges(g.user["id"])
    flash(_("Photo de profil mise à jour."), "ok")
    return redirect(url_for("me.my_photos", tab="public"))


@bp.route("/me/photo/<int:pid>/delete", methods=["POST"])
@login_required
def photo_delete(pid):
    p = q1("SELECT * FROM photos WHERE id=? AND user_id=?", (pid, g.user["id"]))
    if p:
        ex("DELETE FROM photos WHERE id=?", (pid,))
        try:
            os.remove(os.path.join(current_app.config["UPLOAD_DIR"], photos_svc.location(p), p["file"]))
        except OSError:
            pass
        if g.user["main_photo"] == p["file"]:
            ex("UPDATE users SET main_photo=NULL WHERE id=?", (g.user["id"],))
    if request.form.get("back") == "photos":
        return redirect(url_for("me.my_photos", tab="private" if (p and p["private"]) else "public"))
    return redirect(url_for("me.profile_edit"))


@bp.route("/profile/<int:uid>")
@login_required
def profile(uid):
    u = q1("SELECT * FROM users WHERE id=? AND status IN ('active','paused')", (uid,))
    if not u or q1("SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (g.user["id"], uid, uid, g.user["id"])) or (u["is_synthetic"] or 0) != (g.user["is_synthetic"] or 0):
        abort(404)
    me_id = g.user["id"]
    if uid != me_id:
        if val("SELECT COUNT(*) FROM visits WHERE visitor_id=? AND visited_id=? AND created_at>?", (me_id, uid, now(delta_hours=-12))) == 0:
            ex("INSERT INTO visits(visitor_id,visited_id,created_at) VALUES(?,?,?)", (me_id, uid, now()))
    photos = q("SELECT * FROM photos WHERE user_id=? AND private=0 AND status='ok' ORDER BY id DESC", (uid,))
    acc = q1("SELECT status FROM album_access WHERE owner_id=? AND viewer_id=?", (uid, me_id))
    n_priv = val("SELECT COUNT(*) FROM photos WHERE user_id=? AND private=1 AND status='ok'", (uid,))
    priv = []
    if album_svc.has_access(uid, me_id):
        priv = [sign_media(p["file"], me_id) for p in q("SELECT * FROM photos WHERE user_id=? AND private=1 AND status='ok'", (uid,))]
    liked = bool(q1("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (me_id, uid)))
    liked_me = bool(q1("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (uid, me_id)))
    fav = bool(q1("SELECT 1 FROM favorites WHERE user_id=? AND fav_id=?", (me_id, uid)))
    following = bool(q1("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?", (me_id, uid)))
    wa = q1("SELECT * FROM wa_requests WHERE requester_id=? AND owner_id=? ORDER BY id DESC LIMIT 1", (me_id, uid))
    wa_number = None
    if wa and wa["status"] == "unlocked" and u["wa_enc"]:
        wa_number = decrypt(u["wa_enc"])  # jamais exposé sans déblocage explicite
    return render_template("profile.html", album_ok=album_svc.enabled(), album_bought=bool(q1("SELECT 1 FROM album_purchases WHERE owner_id=? AND viewer_id=?", (uid, me_id))), coin=wallet.coin_value_xaf(), u=u, photos=photos, priv=priv, n_priv=n_priv, acc=acc, liked=liked, liked_me=liked_me, fav=fav, following=following,
                           score=compatibility(g.user, u), cb=(compat_breakdown(g.user, u) if uid != me_id else None), wa=wa, wa_number=wa_number, badges=user_badges(uid), online=is_online(u), age=age_of(u["birthdate"]))


@bp.route("/profile/<int:uid>/album", methods=["POST"])
@login_required
def album_request(uid):
    act = request.form.get("act")
    if act == "request":
        ex("INSERT OR IGNORE INTO album_access(owner_id,viewer_id,status) VALUES(?,?,'pending')", (uid, g.user["id"]))
        notify.send(uid, "invite", name=g.user["display_name"] + " demande l'accès à votre album privé", link="/me/album")
    return redirect(url_for("me.profile", uid=uid))


@bp.route("/profile/<int:uid>/album/buy", methods=["POST"])
@login_required
def album_buy(uid):
    o = q1("SELECT * FROM users WHERE id=? AND status='active'", (uid,)) or abort(404)
    if uid == g.user["id"] or q1("SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (g.user["id"], uid, uid, g.user["id"])):
        abort(404)
    if not request.form.get("age18"):
        flash(_("Veuillez confirmer que vous avez 18 ans ou plus."), "error")
        return redirect(url_for("me.profile", uid=uid))
    try:
        album_svc.buy(g.user, o)
        flash(_("Album débloqué."), "ok")
    except wallet.InsufficientFunds:
        flash(_("AfroCoins insuffisants."), "error")
        return redirect("/wallet")
    except ValueError as e:
        flash(_(str(e)), "error")
    return redirect(url_for("me.profile", uid=uid))


@bp.route("/me/album/price", methods=["POST"])
@login_required
def album_price():
    try:
        price = max(0, int(request.form.get("price") or 0))
    except ValueError:
        price = 0
    if price:
        ok, why = album_svc.can_sell(g.user)
        lo, hi = album_svc.price_bounds()
        if not ok:
            flash(_(why), "error")
            return redirect(url_for("me.album_manage"))
        price = min(max(price, lo), hi)
    ex("UPDATE users SET album_price=? WHERE id=?", (price, g.user["id"]))
    flash(_("Prix de l'album enregistré.") if price else _("Album accessible uniquement sur autorisation."), "ok")
    return redirect(url_for("me.album_manage"))


@bp.route("/me/album", methods=["GET", "POST"])
@login_required
def album_manage():
    if request.method == "POST":
        ex("UPDATE album_access SET status=? WHERE owner_id=? AND viewer_id=?", ("granted" if request.form.get("act") == "grant" else "denied", g.user["id"], request.form.get("viewer", type=int)))
    rows = q("SELECT a.*, u.display_name FROM album_access a JOIN users u ON u.id=a.viewer_id WHERE a.owner_id=?", (g.user["id"],))
    ok, why = album_svc.can_sell(g.user)
    return render_template("me/album.html", rows=rows, can_sell=ok, why=why, bounds=album_svc.price_bounds(), n_ok=album_svc.approved_count(g.user["id"]), coin=wallet.coin_value_xaf(),
                           share=int(float(setting("album.creator_share", 0.7)) * 100), sold=val("SELECT COUNT(*) FROM album_purchases WHERE owner_id=?", (g.user["id"],)))


# --------------------------------------------------------------- vérifications
def _enc_image(file_storage):
    """Enregistre un document sensible chiffré (Fernet) dans /private/verif."""
    name = save_image(file_storage, subdir="tmp", max_side=1600)
    if not name:
        return None
    d = current_app.config["UPLOAD_DIR"]
    src = os.path.join(d, "tmp", name)
    os.makedirs(os.path.join(d, "verif"), exist_ok=True)
    with open(src, "rb") as fh:
        blob = _fernet().encrypt(fh.read())
    os.remove(src)
    with open(os.path.join(d, "verif", name + ".enc"), "wb") as fh:
        fh.write(blob)
    return name + ".enc"


def _save_video_public(fs):
    if not fs or fs.mimetype not in ("video/mp4", "video/webm"):
        return None
    data = fs.read()
    if not data or len(data) > 10 * 1024 * 1024:
        return None
    if not (data[4:8] == b"ftyp" or data[:4] == b"\x1aE\xdf\xa3"):  # signature MP4 / WebM
        return None
    name = secrets.token_hex(12) + (".mp4" if fs.mimetype == "video/mp4" else ".webm")
    d = os.path.join(current_app.config["UPLOAD_DIR"], "public")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "wb") as fh:
        fh.write(data)
    return name


def _auto_photo_check(u, vid, enc_name):
    """Analyse du selfie. Approbation automatique uniquement si le service spécialisé confirme ; sinon file de modération."""
    from ..services import faceverify
    d = current_app.config["UPLOAD_DIR"]
    try:
        with open(os.path.join(d, "verif", enc_name), "rb") as fh:
            selfie = _fernet().decrypt(fh.read())
        prof = None
        if u["main_photo"]:
            with open(os.path.join(d, "public", u["main_photo"]), "rb") as fh:
                prof = fh.read()
        note, ok = faceverify.analyze(selfie, prof)
    except Exception as e:  # noqa
        note, ok = f"analyse indisponible ({type(e).__name__}) : relecture humaine", False
    ex("UPDATE verifications SET auto_note=? WHERE id=?", (note[:400], vid))
    if ok:
        ex("UPDATE verifications SET status='approved', decided_at=?, note='Approbation automatique (service de vérification)' WHERE id=?", (now(), vid))
        ex("UPDATE users SET photo_verified=1 WHERE id=?", (u["id"],))
        refresh_badges(u["id"])
        notify.send(u["id"], "verif_ok", name="Photo vérifiée", link="/me/verify")
        audit(0, "verif.auto_approved", vid, "photo")
    return ok


@bp.route("/me/verify", methods=["GET", "POST"])
@login_required
def verify():
    u = g.user
    if request.method == "POST":
        throttle("verif", 6, 3600, per="user")
        kind = request.form.get("kind")
        if kind == "photo":
            if not u["main_photo"]:
                flash(_("Ajoutez d'abord une photo principale."), "error")
            else:
                f1 = _enc_image(request.files.get("selfie"))
                if not f1:
                    flash(_("Selfie invalide."), "error")
                else:
                    vid = ex("INSERT INTO verifications(user_id,kind,file1,challenge,status,created_at) VALUES(?,?,?,?,'pending',?)", (u["id"], "photo", f1, session.pop("challenge", ""), now()))
                    ok = _auto_photo_check(u, vid, f1)
                    flash(_("Photo vérifiée !") if ok else _("Demande envoyée : un modérateur va vérifier votre selfie."), "ok")
        elif kind == "identity":
            last = q1("SELECT status FROM verifications WHERE user_id=? AND kind='identity' ORDER BY id DESC LIMIT 1", (u["id"],))
            fl = request.files
            pick = lambda a, b: fl.get(a) if (fl.get(a) and fl.get(a).filename) else fl.get(b)  # noqa: E731  (téléversement ou photo prise)
            if u["identity_verified"] or (last and last["status"] == "pending"):
                flash(_("Une vérification est déjà en cours ou validée."), "error")
            else:
                files = [_enc_image(pick("front", "front_cam")), _enc_image(pick("back", "back_cam")), _enc_image(pick("selfie_id", "selfie_id_cam"))]
                if not all(files):
                    flash(_("Les 3 photos sont requises : recto, verso, et selfie avec la pièce d'identité."), "error")
                else:
                    ex("INSERT INTO verifications(user_id,kind,file1,file2,file3,status,created_at) VALUES(?,?,?,?,?,'pending',?)", (u["id"], "identity", files[0], files[1], files[2], now()))
                    flash(_("Demande envoyée. Vos documents sont chiffrés et supprimés après examen."), "ok")
        nxt = request.form.get("next")
        return redirect("/wallet?tab=verification" if nxt in ("wallet", "cash") else url_for("me.verify"))
    if "challenge" not in session:
        session["challenge"] = random.choice(CHALLENGES)
    vs = {r["kind"]: r for r in q("SELECT * FROM verifications WHERE user_id=? ORDER BY id", (u["id"],))}
    return render_template("me/verify.html", vs=vs, ident=vs.get("identity"), next="", challenge=session["challenge"], sms_on=current_app.config.get("SMS_PROVIDER", "log") != "log")


# ------------------------------------------------------------------ paramètres
NOTIF_KINDS = [(k, v[0]) for k, v in notify.KINDS.items()]


@bp.route("/settings")
def settings_alias():
    return redirect("/me/settings", 301)


@bp.route("/me/settings", methods=["GET", "POST"])
@login_required
def settings():
    u = g.user
    if request.method == "POST":
        f = request.form
        sec = f.get("section")
        if sec == "privacy":
            ex("UPDATE users SET invisible=?, show_online=?, show_last_seen=?, read_receipts=?, public_profile=?, show_visitors=? WHERE id=?",
               tuple(1 if f.get(k) else 0 for k in ("invisible", "show_online", "show_last_seen", "read_receipts", "public_profile", "show_visitors")) + (u["id"],))
        elif sec == "notif":
            prefs = {}
            for k, _t in NOTIF_KINDS:
                for ch in ("in", "mail", "push"):
                    prefs[f"{ch}_{k}"] = bool(f.get(f"{ch}_{k}"))
            ex("UPDATE users SET notif_prefs=? WHERE id=?", (json.dumps(prefs), u["id"]))
        elif sec == "news":
            ex("UPDATE users SET newsletter=? WHERE id=?", (1 if f.get("newsletter") else 0, u["id"]))
            if bool(f.get("newsletter")) != bool(u["newsletter"]):
                consent_log(u["id"], "marketing", bool(f.get("newsletter")), "paramètres")
            if f.get("has_social") and bool(f.get("social")) != (u["fb_optin"] == 1):
                from ..services import profile_share
                profile_share.set_optin(u["id"], bool(f.get("social")))
        elif sec == "display":
            ex("UPDATE users SET theme=?, lang=? WHERE id=?", (f.get("theme", "light"), f.get("lang", "fr"), u["id"]))
            session["lang"] = f.get("lang", "fr")
        elif sec == "whatsapp":
            num = norm_phone(f.get("wa_number")) if f.get("wa_number") else None
            pol = f.get("wa_policy", "private")
            if pol not in ("private", "free", "paid"):
                pol = "private"
            price = int(f.get("wa_price") or 0) if (f.get("wa_price") or "0").isdigit() else 0
            if pol == "paid" and (not u["identity_verified"] or not _flag("feature.wa_paid")):
                flash(_("Le partage payant exige une identité vérifiée."), "error")
                pol = "private"
            ex("UPDATE users SET wa_enc=?, wa_policy=?, wa_price=? WHERE id=?", (encrypt(num) if num else u["wa_enc"], pol, price, u["id"]))
        elif sec == "pause":
            ex("UPDATE users SET status=? WHERE id=?", ("paused" if u["status"] == "active" else "active", u["id"]))
        flash(_("Paramètres enregistrés."), "ok")
        return redirect(url_for("me.settings"))
    prefs = json.loads(u["notif_prefs"] or "{}")
    return render_template("me/settings.html", prefs=prefs, kinds=NOTIF_KINDS, wa_set=bool(u["wa_enc"]), default_mail={k: v[2] for k, v in notify.KINDS.items()})


def _flag(k):
    from ..db import flag
    return flag(k)


@bp.route("/me/export")
@login_required
def export_data():
    uid = g.user["id"]
    data = {"user": {k: g.user[k] for k in g.user.keys() if k not in ("password_hash", "totp_secret", "wa_enc", "reg_fp")}}
    for t, col in (("photos", "user_id"), ("likes", "from_id"), ("favorites", "user_id"), ("messages", "sender_id"), ("gift_sends", "from_id"), ("ledger", "user_id"), ("posts", "user_id")):
        data[t] = [dict(r) for r in q(f"SELECT * FROM {t} WHERE {col}=?", (uid,))]
    audit(uid, "data.export", uid)
    return Response(json.dumps(data, ensure_ascii=False, indent=2, default=str), mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=afrodate-mes-donnees.json"})


@bp.route("/me/delete", methods=["POST"])
@login_required
def delete_account():
    u = g.user
    if u["password_hash"] and not check_password_hash(u["password_hash"], request.form.get("password", "")):
        flash(_("Mot de passe incorrect."), "error")
        return redirect(url_for("me.settings"))
    uid = u["id"]
    for p in q("SELECT * FROM photos WHERE user_id=?", (uid,)):
        try:
            os.remove(os.path.join(current_app.config["UPLOAD_DIR"], photos_svc.location(p), p["file"]))
        except OSError:
            pass
    ex("DELETE FROM photos WHERE user_id=?", (uid,))
    ex("UPDATE messages SET body='', media=NULL, deleted_all=1 WHERE sender_id=?", (uid,))
    ex("UPDATE users SET status='deleted', deleted_at=?, display_name='Ancien membre', email=NULL, phone=NULL, bio=NULL, main_photo=NULL, wa_enc=NULL, password_hash=NULL, totp_secret=NULL, oauth_id=NULL, interests=NULL, public_profile=0 WHERE id=?", (now(), uid))
    ex("UPDATE user_sessions SET revoked=1 WHERE user_id=?", (uid,))
    audit(uid, "account.delete", uid)
    session.clear()
    flash(_("Votre compte a été supprimé."), "ok")
    return redirect(url_for("public.home"))


# ------------------------------------------------------------ divers pages
@bp.route("/notifications")
@login_required
def notifications():
    rows = q("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 60", (g.user["id"],))
    ex("UPDATE notifications SET `read`=1 WHERE user_id=?", (g.user["id"],))
    return render_template("me/notifications.html", rows=rows)


@bp.route("/push/subscribe", methods=["POST"])
@login_required
def push_subscribe():
    d = request.get_json(silent=True) or {}
    if d.get("endpoint"):
        ex("INSERT OR REPLACE INTO push_subs(user_id,endpoint,data) VALUES(?,?,?)", (g.user["id"], d["endpoint"], json.dumps(d)))
    return jsonify(ok=True)


@bp.route("/me/badges")
@login_required
def badges():
    owned = {b["id"] for b in user_badges(g.user["id"])}
    return render_template("me/badges.html", cats={c: q("SELECT * FROM badges WHERE category=? AND active=1 ORDER BY sort", (c,)) for c in ("premium", "generosity", "auto", "verification")},
                           owned=owned, coin=wallet.coin_value_xaf(), balance=wallet.coins(g.user["id"]))


@bp.route("/me/referral", methods=["GET", "POST"])
@login_required
def referral():
    u = g.user
    if request.method == "POST":
        code = (request.form.get("promo") or "").strip().upper()
        p = q1("SELECT * FROM promo_codes WHERE code=? AND active=1 AND uses<max_uses AND (expires_at IS NULL OR expires_at='' OR expires_at>?)", (code, now()))
        if not p or q1("SELECT 1 FROM promo_uses WHERE code=? AND user_id=?", (code, u["id"])):
            flash(_("Code invalide ou déjà utilisé."), "error")
        else:
            ex("INSERT INTO promo_uses(code,user_id) VALUES(?,?)", (code, u["id"]))
            ex("UPDATE promo_codes SET uses=uses+1 WHERE code=?", (code,))
            wallet.grant_promo(u["id"], p["coins"], "promo", 0, f"promo:{code}:{u['id']}", code)
            flash(_("{n} AfroCoins promotionnels ajoutés.", n=p["coins"]), "ok")
    from ..services import referral as referral_svc
    return render_template("me/referral.html", board=referral_svc.leaderboard(), d=referral_svc.dashboard(u["id"]), link=__import__("afrodate.services.shortlinks", fromlist=["x"]).shorten(f"{current_app.config['BASE_URL']}/register?ref={u['referral_code']}"))


def reward_referrals(uid):
    """Récompense le parrain après vérification (promo, plafonnée, jamais convertible)."""
    r = q1("SELECT * FROM referrals WHERE referred_id=? AND rewarded=0", (uid,))
    if not r:
        return
    n = val("SELECT COUNT(*) FROM referrals WHERE referrer_id=? AND rewarded=1", (r["referrer_id"],))
    if n >= setting_int("referral.cap", 20):
        return
    wallet.grant_promo(r["referrer_id"], setting_int("referral.bonus_coins", 50), "referral", r["id"], f"ref:{r['id']}", "Parrainage")
    ex("UPDATE referrals SET rewarded=1 WHERE id=?", (r["id"],))


@bp.route("/me/visitors")
@login_required
def visitors():
    me = g.user
    days = 7 if request.args.get("days") == "7" else 30
    page = max(1, request.args.get("page", 1, type=int))
    seen = me["visits_seen_at"] or ""
    rows = visits_svc.listing(me, days, 24, (page - 1) * 24)
    total = visits_svc.count(me, days)
    if page == 1:
        ex("UPDATE users SET visits_seen_at=? WHERE id=?", (now(), me["id"]))  # le badge « Nouveau » porte sur ce qui est arrivé depuis la dernière consultation
    return render_template("me/visitors.html", blur=tiers.tier(g.user) == tiers.NOPHOTO and not tiers.exempt(g.user), rows=rows, days=days, page=page, total=total, seen=seen, pages=(total + 23) // 24, ago=visits_svc.ago,
                           n7=visits_svc.count(me, 7), n30=visits_svc.count(me, 30), new=visits_svc.count(me, 30, seen) if seen else total)
