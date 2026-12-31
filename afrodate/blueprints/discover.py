import json
from datetime import date, timedelta
from functools import wraps

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from ..db import ex, now, q, q1, val, setting_int
from ..i18n import _
from ..security import login_required, throttle
from ..services import notify, tiers, wallet
from ..services.core import compatibility, age_of, refresh_badges, is_online
from .me import gender_clause, suggestions, visible_filter

bp = Blueprint("discover", __name__)

PER_PAGE = 24


def needs_prefs(f):
    """Comptes créés avec le formulaire court : on demande d'abord « je suis / je recherche », sinon les profils proposés n'auraient aucun sens."""
    @wraps(f)
    def w(*a, **k):
        if g.user["role"] == "user" and (not g.user["gender"] or not g.user["seeking"]):
            return redirect(url_for("me.onboarding", step="you"))
        return f(*a, **k)
    return w


def search_users(viewer, a, page=1):
    base, args = visible_filter(viewer)
    gc, ga = gender_clause(viewer)
    sql, args = f"FROM users u WHERE {base}{gc}", args + ga

    def add(cond, *p):
        nonlocal sql, args
        sql += " AND " + cond
        args += list(p)

    if a.get("country"):
        add("u.country_res=?", a["country"])
    if a.get("travel"):  # mode voyage : résidents du pays visité + membres qui prévoient d'y aller
        add("(u.country_res=? OR u.travel_country=?)", a["travel"], a["travel"])
    if a.get("community"):
        add("u.community=?", a["community"])
    if a.get("distance") == "1":
        add("u.distance_ok=1")
    if a.get("q"):
        like = f"%{str(a['q']).strip().lower()[:60]}%"
        add("(LOWER(u.display_name) LIKE ? OR LOWER(u.city) LIKE ? OR LOWER(u.profession) LIKE ? OR LOWER(u.bio) LIKE ?)", like, like, like, like)
    if a.get("city"):
        add("LOWER(u.city) LIKE ?", f"%{a['city'].lower()}%")
    for key, lo in (("age_min", True), ("age_max", False)):
        v = a.get(key)
        if v and str(v).isdigit():
            years = int(v)
            d = date.today()
            try:
                cutoff = d.replace(year=d.year - years)
            except ValueError:
                cutoff = d.replace(year=d.year - years, day=28)
            add("u.birthdate <= ?" if lo else "u.birthdate >= ?", (cutoff if lo else cutoff.replace(year=cutoff.year - 1)).isoformat())
    if a.get("gender") in ("man", "woman"):
        add("u.gender=?", a["gender"])
    if a.get("profession"):
        add("LOWER(u.profession) LIKE ?", f"%{a['profession'].lower()}%")
    if a.get("religion"):
        add("LOWER(u.religion) LIKE ?", f"%{a['religion'].lower()}%")
    if a.get("language"):
        add("LOWER(u.languages) LIKE ?", f"%{a['language'].lower()}%")
    if a.get("interest"):
        add("LOWER(u.interests) LIKE ?", f"%{a['interest'].lower()}%")
    if a.get("goal"):
        add("(u.goals LIKE ? OR u.goal=?)", f"%,{a['goal']},%", a["goal"])
    if a.get("who"):
        add("LOWER(u.display_name) LIKE ?", f"%{a['who'].lower()[:40]}%")
    if a.get("near") == "1":  # proximité approximative : même ville, sinon même pays (aucune géolocalisation précise)
        if viewer["city"]:
            add("LOWER(u.city)=LOWER(?)", viewer["city"])
        elif viewer["country_res"]:
            add("u.country_res=?", viewer["country_res"])
    if a.get("online") == "1":
        add("u.show_online=1 AND u.last_seen>?", now(delta_minutes=-5))
    if a.get("new") == "1":
        add("u.created_at>?", now(delta_days=-7))
    if a.get("diaspora") == "1":
        add("u.diaspora=1")
    if a.get("verified") == "1":
        add("(u.photo_verified=1 OR u.identity_verified=1)")
    if a.get("popular") == "1":
        pass
    order = "u.id DESC"
    if a.get("popular") == "1":
        order = "(SELECT COUNT(*) FROM likes WHERE to_id=u.id) DESC, u.id DESC"
    boost = ("CASE WHEN u.boost_until>? AND (u.boost_scope='global' OR u.boost_scope IS NULL OR (u.boost_scope='city' AND u.city=?) OR (u.boost_scope='country' AND u.country_res=?) "
             "OR (u.boost_scope='diaspora' AND ?=1)) THEN 0 ELSE 1 END")
    total = val("SELECT COUNT(*) " + sql, args)
    rows = q(f"SELECT u.* {sql} ORDER BY {boost}, CASE WHEN u.photo_verified=1 OR u.identity_verified=1 THEN 0 ELSE 1 END, {order} LIMIT ? OFFSET ?",
             args + [now(), viewer["city"], viewer["country_res"], viewer["diaspora"], PER_PAGE, (page - 1) * PER_PAGE])
    return rows, total


@bp.route("/discover")
@login_required
@needs_prefs
def index():
    a = {k: v for k, v in request.args.items() if v}
    page = max(1, request.args.get("page", 1, type=int))
    dcap = tiers.cap(g.user, "discover")
    if dcap:  # sans photo : filtres de base seulement, une seule page limitée
        a = {k: v for k, v in a.items() if k in ("country", "mode", "gender")}
        page = 1
    if request.args.get("save") and request.args.get("name"):
        qs = {k: v for k, v in a.items() if k not in ("save", "name", "page")}
        ex("INSERT INTO saved_searches(user_id,name,query) VALUES(?,?,?)", (g.user["id"], request.args["name"][:40], json.dumps(qs)))
        flash(_("Recherche enregistrée."), "ok")
    rows, total = search_users(g.user, a, page)
    limited = bool(dcap and total > dcap)
    if dcap:
        rows, total = rows[:dcap], min(total, dcap)
    liked = {r["to_id"] for r in q("SELECT to_id FROM likes WHERE from_id=?", (g.user["id"],))}
    saved = q("SELECT * FROM saved_searches WHERE user_id=?", (g.user["id"],))
    return render_template("discover/index.html", rows=rows, total=total, a=a, page=page, pages=(total + PER_PAGE - 1) // PER_PAGE, liked=liked,
                           limited=limited, tier=tiers.tier(g.user), saved=[(s, json.loads(s["query"])) for s in saved], mode=a.get("mode", "grid"), score=lambda r: compatibility(g.user, r))


@bp.route("/discover/saved/<int:sid>/delete", methods=["POST"])
@login_required
def saved_delete(sid):
    ex("DELETE FROM saved_searches WHERE id=? AND user_id=?", (sid, g.user["id"]))
    return redirect(url_for("discover.index"))


@bp.route("/suggestions")
@login_required
@needs_prefs
def daily():
    return render_template("discover/suggestions.html", sugg=suggestions(g.user, 12))


@bp.route("/swipe")
@login_required
@needs_prefs
def swipe():
    return render_template("discover/swipe.html")


@bp.route("/swipe/next")
@login_required
def swipe_next():
    s = suggestions(g.user, 1)
    if not s:
        return jsonify(done=True)
    u, sc = s[0]
    return jsonify(id=u["id"], name=u["display_name"], age=age_of(u["birthdate"]), city=u["city"] or "", photo=("/media/p/" + u["main_photo"]) if u["main_photo"] else None,
                   score=sc, verified=bool(u["photo_verified"] or u["identity_verified"]), bio=(u["bio"] or "")[:140])


def _json_or_back(data, ok=True):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(data)
    if not data.get("ok", True) and data.get("error"):
        flash(data["error"], "error")
    return redirect(request.referrer or url_for("discover.index"))


@bp.route("/like/<int:uid>", methods=["POST"])
@login_required
def like(uid):
    me = g.user
    throttle("like", 120, 3600, per="user")
    t = q1("SELECT * FROM users WHERE id=? AND status='active'", (uid,))
    if not t or uid == me["id"] or q1("SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (me["id"], uid, uid, me["id"])) or (t["is_synthetic"] or 0) != (me["is_synthetic"] or 0):
        abort(404)
    kind = "super" if request.form.get("super") else "like"
    if request.form.get("undo"):
        ex("DELETE FROM likes WHERE from_id=? AND to_id=?", (me["id"], uid))
        return _json_or_back({"ok": True, "liked": False})
    if request.form.get("pass"):
        ex("INSERT OR IGNORE INTO passes(from_id,to_id) VALUES(?,?)", (me["id"], uid))
        return _json_or_back({"ok": True})
    already = q1("SELECT kind FROM likes WHERE from_id=? AND to_id=?", (me["id"], uid))
    lcap = tiers.cap(me, "likes")
    if not already and lcap and tiers.likes_today(me["id"]) >= lcap:
        return _json_or_back({"ok": False, "error": _("Limite de %(n)s likes par jour atteinte. Ajoutez une photo pour en envoyer davantage.") % {"n": lcap}, "upgrade": "/me/profile"})
    if kind == "super":
        p = q1("SELECT * FROM boost_products WHERE kind='superlike' AND active=1")
        if not p:
            return _json_or_back({"ok": False, "error": "Super Like indisponible"})
        try:
            wallet.spend_coins(me["id"], p["price_coins"], "superlike", uid, f"sl:{me['id']}:{uid}:{now()}")
        except wallet.InsufficientFunds:
            return _json_or_back({"ok": False, "error": _("AfroCoins insuffisants"), "recharge": True})
    if not already or kind == "super":
        ex("INSERT INTO likes(from_id,to_id,kind,created_at) VALUES(?,?,?,?) ON CONFLICT(from_id,to_id) DO UPDATE SET kind=excluded.kind", (me["id"], uid, kind, now()))
    mutual = bool(q1("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (uid, me["id"])))
    if not already:
        if mutual:
            notify.send(uid, "match", name=me["display_name"], link=f"/messages/{me['id']}")
            notify.send(me["id"], "match", name=t["display_name"], link=f"/messages/{uid}")
        else:
            notify.send(uid, "like", link="/me/likes" if False else "/matches")
    return _json_or_back({"ok": True, "liked": True, "match": mutual, "with": t["display_name"], "uid": uid})


@bp.route("/favorite/<int:uid>", methods=["POST"])
@login_required
def favorite(uid):
    if q1("SELECT 1 FROM favorites WHERE user_id=? AND fav_id=?", (g.user["id"], uid)):
        ex("DELETE FROM favorites WHERE user_id=? AND fav_id=?", (g.user["id"], uid))
    else:
        ex("INSERT INTO favorites(user_id,fav_id,created_at) VALUES(?,?,?)", (g.user["id"], uid, now()))
    return _json_or_back({"ok": True})


def _list_users(sql, args):
    return q(sql, args)


@bp.route("/matches")
@login_required
def matches():
    uid = g.user["id"]
    mutual = _list_users("""SELECT u.*, a.created_at liked_at FROM likes a JOIN likes b ON a.from_id=b.to_id AND a.to_id=b.from_id JOIN users u ON u.id=a.to_id
                            WHERE a.from_id=? AND u.status='active' ORDER BY a.created_at DESC""", (uid,))
    received = _list_users("""SELECT u.*, l.kind FROM likes l JOIN users u ON u.id=l.from_id WHERE l.to_id=? AND u.status='active'
                              AND u.id NOT IN (SELECT to_id FROM likes WHERE from_id=?) AND u.id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?) ORDER BY l.created_at DESC""", (uid, uid, uid))
    return render_template("discover/matches.html", mutual=mutual, received=received)


@bp.route("/favorites")
@login_required
def favorites():
    rows = _list_users("SELECT u.* FROM favorites f JOIN users u ON u.id=f.fav_id WHERE f.user_id=? AND u.status='active' ORDER BY f.created_at DESC", (g.user["id"],))
    return render_template("discover/favorites.html", rows=rows)


@bp.route("/block/<int:uid>", methods=["POST"])
@login_required
def block(uid):
    me = g.user["id"]
    if uid == me:
        abort(400)
    ex("INSERT OR IGNORE INTO blocks(user_id,blocked_id,created_at) VALUES(?,?,?)", (me, uid, now()))
    ex("DELETE FROM likes WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)", (me, uid, uid, me))
    ex("DELETE FROM favorites WHERE user_id=? AND fav_id=?", (me, uid))
    flash(_("Membre bloqué."), "ok")
    return redirect(url_for("discover.index"))


@bp.route("/unblock/<int:uid>", methods=["POST"])
@login_required
def unblock(uid):
    ex("DELETE FROM blocks WHERE user_id=? AND blocked_id=?", (g.user["id"], uid))
    return redirect(url_for("me.settings"))


@bp.route("/report", methods=["POST"])
@login_required
def report():
    throttle("report", 20, 3600, per="user")
    tt = request.form.get("type", "user")
    tid = request.form.get("id", type=int)
    if tt not in ("user", "message", "post") or not tid:
        abort(400)
    ex("INSERT INTO reports(reporter_id,target_type,target_id,reason,detail,created_at) VALUES(?,?,?,?,?,?)",
       (g.user["id"], tt, tid, (request.form.get("reason") or "autre")[:60], (request.form.get("detail") or "")[:2000], now()))
    if tt == "user":
        n = val("SELECT COUNT(DISTINCT reporter_id) FROM reports WHERE target_type='user' AND target_id=? AND status='open'", (tid,))
        ex("UPDATE users SET risk_score=CASE WHEN COALESCE(risk_score,0) > ? THEN risk_score ELSE ? END WHERE id=?", (n * 10, n * 10, tid))  # portable SQLite/MySQL (MAX(a,b) n'existe pas en MySQL)
    flash(_("Signalement transmis à la modération. Merci."), "ok")
    return redirect(request.referrer or url_for("me.dashboard"))
