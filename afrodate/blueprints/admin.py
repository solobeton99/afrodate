import csv
import io
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import urllib.request
from datetime import datetime

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for)

from ..db import audit, ex, flag, get_db, is_mysql, now, q, q1, set_setting, setting, setting_int, val, tx
from ..security import _fernet, decrypt, has_perm, needs, sha, EMAIL_RE
from ..services import notify, payments, wallet
from ..services.core import ad_stats, grant_badge, refresh_badges, revoke_badge, user_badges

bp = Blueprint("admin", __name__, url_prefix="/admin")

# ------------------------------------------------------------ CRUD générique
# champ: (nom, type) ; types: text,int,float,bool,area
MODELS = {
    "countries": dict(table="countries", pk="code", title="Pays", perm="admin", fields=[("code", "text"), ("name", "text"), ("slug", "text"), ("currency", "text"), ("dial", "text"), ("active", "bool"), ("finance_enabled", "bool"), ("diaspora", "bool")], list=["code", "name", "currency", "active", "finance_enabled"]),
    "currencies": dict(table="currencies", pk="code", title="Devises (taux indicatifs : 1 FCFA = n)", perm="finance", fields=[("code", "text"), ("symbol", "text"), ("per_xaf", "float"), ("decimals", "int"), ("active", "bool")], list=["code", "symbol", "per_xaf", "active"]),
    "packs": dict(table="packs", pk="id", title="Packs de recharge AfroCoins", perm="finance", fields=[("coins", "int"), ("price_xaf", "int"), ("bonus", "int"), ("active", "bool"), ("sort", "int")], list=["id", "coins", "price_xaf", "bonus", "active"]),
    "gifts": dict(table="gifts", pk="id", title="Cadeaux virtuels", perm="admin", fields=[("slug", "text"), ("name", "text"), ("descr", "text"), ("emoji", "text"), ("image", "text"), ("animation", "text"), ("price", "int"), ("convertible", "bool"), ("category", "text"), ("active", "bool"), ("avail_from", "text"), ("avail_to", "text"), ("translations", "area"), ("sort", "int")], list=["id", "emoji", "name", "price", "category", "active"]),
    "badges": dict(table="badges", pk="id", title="Badges (créer sans modifier le code)", perm="admin", fields=[("code", "text"), ("category", "text"), ("name", "text"), ("icon", "text"), ("color", "text"), ("price_xaf", "int"), ("duration_days", "int"), ("threshold_xaf", "int"), ("active", "bool"), ("descr", "text"), ("sort", "int")], list=["id", "icon", "name", "category", "price_xaf", "threshold_xaf", "active"]),
    "boosts": dict(table="boost_products", pk="id", title="Boosts et options premium", perm="admin", fields=[("code", "text"), ("name", "text"), ("price_coins", "int"), ("hours", "int"), ("scope", "text"), ("kind", "text"), ("active", "bool")], list=["id", "name", "price_coins", "hours", "scope", "kind", "active"]),
    "premium_features": dict(table="premium_features", pk="code", title="Fonctionnalités premium (prix)", perm="*", fields=[("code", "text"), ("label", "text"), ("price_coins", "int"), ("mode", "text"), ("vip_included", "bool"), ("enabled", "bool")], list=["code", "label", "price_coins", "mode", "vip_included", "enabled"]),
    "ai_features": dict(table="ai_features", pk="code", title="Fonctionnalités IA", perm="admin", fields=[("code", "text"), ("label", "text"), ("model", "text"), ("fallback_model", "text"), ("system_prompt", "area"), ("daily_free", "int"), ("coin_cost", "int"), ("enabled", "bool")], list=["code", "label", "model", "daily_free", "coin_cost", "enabled"]),
    "campaigns": dict(table="campaigns", pk="id", title="Campagnes publicitaires", perm="admin", fields=[("name", "text"), ("title", "text"), ("body", "text"), ("image", "text"), ("url", "text"), ("placements", "text"), ("countries", "text"), ("langs", "text"), ("starts_at", "text"), ("ends_at", "text"), ("freq_cap", "int"), ("weight", "int"), ("active", "bool"), ("status", "text"), ("budget_xaf", "int"), ("utm_campaign", "text")], list=["id", "name", "owner_type", "status", "active", "placements"]),
    "blog": dict(table="blog_posts", pk="id", title="Blog", perm="blog", fields=[("slug", "text"), ("lang", "text"), ("title", "text"), ("meta_descr", "text"), ("body", "area"), ("published", "bool")], list=["id", "slug", "lang", "title", "published"]),
    "seo": dict(table="seo_pages", pk="slug", title="Pages SEO pays / villes", perm="admin", fields=[("slug", "text"), ("kind", "text"), ("country", "text"), ("city", "text"), ("title", "text"), ("meta_descr", "text"), ("intro", "area"), ("body", "area"), ("active", "bool")], list=["slug", "title", "kind", "active"]),
    "pages": dict(table="pages", pk="slug,lang", title="Pages légales et statiques", perm="admin", fields=[("slug", "text"), ("lang", "text"), ("title", "text"), ("body", "area")], list=["slug", "lang", "title"]),
    "templates": dict(table="notif_templates", pk="kind,lang", title="Modèles de notifications ({name} = variable)", perm="admin", fields=[("kind", "text"), ("lang", "text"), ("subject", "text"), ("body", "area")], list=["kind", "lang", "subject"]),
    "promo": dict(table="promo_codes", pk="code", title="Codes promotionnels", perm="finance", fields=[("code", "text"), ("coins", "int"), ("max_uses", "int"), ("expires_at", "text"), ("active", "bool")], list=["code", "coins", "uses", "max_uses", "active"]),
    "groups": dict(table="groups", pk="id", title="Groupes", perm="admin", fields=[("name", "text"), ("kind", "text"), ("country", "text"), ("city", "text"), ("active", "bool")], list=["id", "name", "kind", "country", "active"]),
    "forum_cats": dict(table="forum_cats", pk="id", title="Forums — catégories", perm="admin", fields=[("name", "text"), ("descr", "text"), ("sort", "int"), ("active", "bool")], list=["id", "name", "sort", "active"]),
    "rooms": dict(table="rooms", pk="id", title="Salons de discussion", perm="admin", fields=[("name", "text"), ("topic", "text"), ("country", "text"), ("slow_seconds", "int"), ("active", "bool")], list=["id", "name", "country", "slow_seconds", "active"]),
    "lives": dict(table="lives", pk="id", title="Lives (validation)", perm="moderation", fields=[("title", "text"), ("descr", "text"), ("starts_at", "text"), ("stream_url", "text"), ("status", "text")], list=["id", "title", "starts_at", "status"]),
    "speed": dict(table="speed_sessions", pk="id", title="Speed dating — sessions", perm="admin", fields=[("title", "text"), ("descr", "text"), ("starts_at", "text"), ("round_seconds", "int"), ("rounds", "int"), ("capacity", "int"), ("city", "text"), ("country", "text"), ("lang", "text"), ("status", "text")], list=["id", "title", "starts_at", "rounds", "capacity", "status"]),
    "testimonials": dict(table="testimonials", pk="id", title="Témoignages de couples", perm="moderation", fields=[("partner_name", "text"), ("body", "area"), ("status", "text")], list=["id", "partner_name", "status", "created_at"]),
    "forum_topics": dict(table="forum_topics", pk="id", title="Forums — sujets à modérer", perm="moderation", fields=[("title", "text"), ("body", "area"), ("status", "text"), ("pinned", "bool"), ("locked", "bool")], list=["id", "title", "status", "pinned", "locked"]),
    "flags": dict(table="feature_flags", pk="k", title="Modules et fonctionnalités (activer / désactiver)", perm="admin", fields=[("k", "text"), ("enabled", "bool"), ("descr", "text")], list=["k", "enabled", "descr"]),
}


def _cast(t, v):
    if t == "bool":
        return 1 if v else 0
    if t == "int":
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0
    if t == "float":
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0
    return (v or "").strip() if t == "text" else (v or "")


def _model(name):
    m = MODELS.get(name) or abort(404)
    if not has_perm(g.user, m["perm"]):
        abort(403)
    return m


def _pkwhere(m, key):
    cols = m["pk"].split(",")
    vals = key.split("|")
    return " AND ".join(f"{c}=?" for c in cols), vals


def _pkval(m, row):
    return "|".join(str(row[c]) for c in m["pk"].split(","))


@bp.context_processor
def _nav():
    return {"MODELS_NAV": list(MODELS.items())}


@bp.before_request
def _gate():
    if not g.user:
        return redirect(url_for("auth.login", next=request.path))
    if g.user["role"] == "user":
        abort(403)


@bp.route("/")
@needs("users:read")
def dashboard():
    c = lambda s, a=(): val(s, a)
    d = dict(
        users=c("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND status!='deleted'"), new24=c("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND created_at>?", (now(delta_days=-1),)),
        active7=c("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND last_seen>?", (now(delta_days=-7),)), verified=c("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND (photo_verified=1 OR identity_verified=1)"),
        verif_pending=c("SELECT COUNT(*) FROM verifications WHERE status='pending'"), reports=c("SELECT COUNT(*) FROM reports WHERE status='open'"), appeals=c("SELECT COUNT(*) FROM appeals WHERE status='open'"),
        wd_pending=c("SELECT COUNT(*) FROM withdrawals WHERE status='pending'"), posts_pending=c("SELECT COUNT(*) FROM posts WHERE status='pending'"),
        events_pending=c("SELECT COUNT(*) FROM events WHERE status='pending'"), ann_pending=c("SELECT COUNT(*) FROM announcements WHERE status='pending'"),
        camp_pending=c("SELECT COUNT(*) FROM campaigns WHERE status IN ('paid','pending')"), payout_pending=c("SELECT COUNT(*) FROM payout_accounts WHERE verified=0"),
        errors=c("SELECT COUNT(*) FROM error_log WHERE created_at>?", (now(delta_days=-1),)), online=c("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND last_seen>?", (now(delta_minutes=-5),)),
    )
    return render_template("admin/dashboard.html", d=d, mode=payments.mode(), live=payments.live_allowed())


# ------------------------------------------------------------- CRUD générique
@bp.route("/m/<name>")
def model_list(name):
    m = _model(name)
    rows = q(f"SELECT * FROM {m['table']} ORDER BY {m['pk'].split(',')[0]} DESC LIMIT 300")
    if request.args.get("format") == "csv":
        return _csv(name, rows)
    return render_template("admin/model_list.html", name=name, m=m, rows=rows, pkval=lambda r: _pkval(m, r))


@bp.route("/m/<name>/new", methods=["GET", "POST"])
@bp.route("/m/<name>/<path:key>", methods=["GET", "POST"])
def model_edit(name, key=None):
    m = _model(name)
    row = None
    if key:
        w, a = _pkwhere(m, key)
        row = q1(f"SELECT * FROM {m['table']} WHERE {w}", a) or abort(404)
    if request.method == "POST":
        if request.form.get("_delete") and row:
            w, a = _pkwhere(m, key)
            ex(f"DELETE FROM {m['table']} WHERE {w}", a)
            audit(g.user["id"], f"{name}.delete", key)
            return redirect(url_for("admin.model_list", name=name))
        vals = {f: _cast(t, request.form.get(f)) for f, t in m["fields"] if f in request.form or t == "bool"}
        try:
            if row:
                sets = ", ".join(f"{k}=?" for k in vals)
                w, a = _pkwhere(m, key)
                ex(f"UPDATE {m['table']} SET {sets} WHERE {w}", list(vals.values()) + a)
            else:
                ex(f"INSERT INTO {m['table']}({','.join(vals)}) VALUES({','.join('?' * len(vals))})", list(vals.values()))
        except Exception as e:
            flash(f"Erreur : {e}", "error")
            return render_template("admin/model_form.html", name=name, m=m, row=request.form), 400
        audit(g.user["id"], f"{name}.{'update' if row else 'create'}", key or "", json.dumps(vals, ensure_ascii=False)[:500])
        flash("Enregistré.", "ok")
        return redirect(url_for("admin.model_list", name=name))
    return render_template("admin/model_form.html", name=name, m=m, row=row)


def _csv(name, rows):
    out = io.StringIO()
    w = csv.writer(out)
    if rows:
        w.writerow(rows[0].keys())
        for r in rows:
            w.writerow([r[k] for k in r.keys()])
    audit(g.user["id"], "export.csv", name)
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}.csv"})


# ---------------------------------------------------------------- utilisateurs
@bp.route("/users")
@needs("users:read")
def users():
    term = (request.args.get("q") or "").strip()
    sql, a = "SELECT * FROM users WHERE 1=1", []
    if request.args.get("synthetic") != "1":  # comptes du laboratoire masqués par défaut
        sql += " AND COALESCE(is_synthetic,0)=0"
    if term:
        sql += " AND (display_name LIKE ? OR email LIKE ? OR phone LIKE ? OR id=?)"
        a += [f"%{term}%", f"%{term}%", f"%{term}%", term if term.isdigit() else -1]
    if request.args.get("status"):
        sql += " AND status=?"
        a.append(request.args["status"])
    vf = request.args.get("v")
    vmap = {"phone": "phone_verified=1", "photo": "photo_verified=1", "identity": "identity_verified=1", "none": "phone_verified=0 AND photo_verified=0 AND identity_verified=0",
            "suspended": "status='suspended'", "premium": "premium_tier IS NOT NULL", "staff": "role!='user'"}
    if vf in vmap:
        sql += " AND " + vmap[vf]
    if request.args.get("country"):
        sql += " AND country_res=?"
        a.append(request.args["country"])
    if request.args.get("format") != "csv":
        total = val("SELECT COUNT(*) FROM (" + sql + ") t", a) or 0
        per = 25
        pages = max(1, -(-total // per))
        page = min(max(request.args.get("page", 1, type=int) or 1, 1), pages)
        rows = q(sql + " ORDER BY id DESC LIMIT ? OFFSET ?", a + [per, (page - 1) * per])
        qs = {k: v for k, v in request.args.items() if k != "page" and v}
        from urllib.parse import urlencode
        return render_template("admin/users.html", rows=rows, term=term, page=page, pages=pages, total=total,
                               pageurl=lambda n: "/admin/users?" + urlencode({**qs, "page": n}))
    rows = q(sql + " ORDER BY id DESC LIMIT 200", a)
    if request.args.get("format") == "csv":
        return _csv("users", [{k: r[k] for k in ("id", "display_name", "email", "country_res", "status", "role", "created_at")} for r in rows]) if False else _csv("users", rows)
    return render_template("admin/users.html", rows=rows, term=term)


@bp.route("/users/<int:uid>/impersonate", methods=["POST"])
@needs("*")
def impersonate(uid):
    """Se connecter comme un membre (support). Journalisé ; jamais vers un autre membre du staff."""
    u = q1("SELECT * FROM users WHERE id=?", (uid,)) or abort(404)
    if u["id"] == g.user["id"] or u["status"] == "deleted":
        flash("Compte indisponible.", "error")
        return redirect(url_for("admin.user_detail", uid=uid))
    if u["role"] != "user":
        flash("Impossible de se connecter comme un autre membre du staff.", "error")
        return redirect(url_for("admin.user_detail", uid=uid))
    admin_id, admin_sid = g.user["id"], session.get("sid")
    token = secrets.token_urlsafe(24)
    ex("INSERT INTO user_sessions(token,user_id,ua,ip,created_at,last_seen) VALUES(?,?,?,?,?,?)",
       (token, uid, "impersonation (admin #%s)" % admin_id, request.remote_addr or "", now(), now()))
    audit(admin_id, "user.impersonate", uid, request.form.get("reason", "")[:200])
    session.clear()
    session["sid"] = token
    session["imp_admin"] = admin_id
    session["imp_sid"] = admin_sid
    session.permanent = False
    return redirect("/me")


@bp.route("/users/new", methods=["GET", "POST"])
@needs("users:read")
def user_new():
    """Créer le profil d'un membre à sa place (il ne sait pas utiliser l'application)."""
    if not (has_perm(g.user, "moderation") or has_perm(g.user, "support")):
        abort(403)
    from ..services import assisted
    f = request.form
    done = None
    if request.method == "POST":
        try:
            done = assisted.create_member(g.user["id"], f, request.files.get("photo"))
        except ValueError as e:
            flash(str(e), "error")
            return render_template("admin/user_new.html", f=f, done=None), 400
        flash("Profil créé.", "ok")
    return render_template("admin/user_new.html", f=(f.__class__() if done else f), done=done)


@bp.route("/users/<int:uid>/message", methods=["GET", "POST"])
@needs("users:read")
def user_message(uid):
    """Écrire à un membre : message dans sa messagerie (il peut répondre) + notification, e-mail en option."""
    if not (has_perm(g.user, "moderation") or has_perm(g.user, "support")):
        abort(403)
    u = q1("SELECT * FROM users WHERE id=?", (uid,)) or abort(404)
    if u["status"] == "deleted" or u["id"] == g.user["id"]:
        flash("Compte indisponible.", "error")
        return redirect(url_for("admin.users"))
    if request.method == "POST":
        body = (request.form.get("body") or "").strip()[:1500]
        if not body:
            flash("Écrivez un message.", "error")
            return redirect(url_for("admin.user_message", uid=uid))
        ex("INSERT INTO messages(sender_id,recipient_id,body,kind,created_at) VALUES(?,?,?,'text',?)", (g.user["id"], uid, body, now()))
        notify.send(uid, "message", name=g.user["display_name"], link=f"/messages/{g.user['id']}", force_email=bool(request.form.get("email")))
        audit(g.user["id"], "user.message", uid, body[:100])
        flash("Message envoyé. Le membre peut vous répondre dans sa messagerie.", "ok")
        return redirect(url_for("admin.users"))
    return render_template("admin/user_message.html", u=u)


def _admin_delete_user(uid):
    """Supprime un compte (anonymisation, comme la suppression par le membre) : photos effacées, accès coupé."""
    import os
    from flask import current_app
    from ..services import photos as photos_svc
    for p in q("SELECT * FROM photos WHERE user_id=?", (uid,)):
        try:
            os.remove(os.path.join(current_app.config["UPLOAD_DIR"], photos_svc.location(p), p["file"]))
        except OSError:
            pass
    ex("DELETE FROM photos WHERE user_id=?", (uid,))
    ex("UPDATE messages SET body='', media=NULL, deleted_all=1 WHERE sender_id=?", (uid,))
    ex("UPDATE users SET status='deleted', deleted_at=?, display_name='Ancien membre', email=NULL, phone=NULL, bio=NULL, main_photo=NULL, wa_enc=NULL, password_hash=NULL, totp_secret=NULL, oauth_id=NULL, interests=NULL, public_profile=0 WHERE id=?", (now(), uid))
    ex("UPDATE user_sessions SET revoked=1 WHERE user_id=?", (uid,))


@bp.route("/users/<int:uid>", methods=["GET", "POST"])
@needs("users:read")
def user_detail(uid):
    u = q1("SELECT * FROM users WHERE id=?", (uid,)) or abort(404)
    if request.method == "POST":
        act = request.form.get("act")
        if act in ("suspend", "reactivate") and has_perm(g.user, "moderation"):
            ex("UPDATE users SET status=?, pause_reason=? WHERE id=?", ("suspended" if act == "suspend" else "active", request.form.get("reason", "")[:200], uid))
            if act == "suspend":
                ex("UPDATE user_sessions SET revoked=1 WHERE user_id=?", (uid,))
                notify.send(uid, "security", name="Votre compte a été suspendu. Vous pouvez faire appel depuis la page de connexion.")
            audit(g.user["id"], f"user.{act}", uid, request.form.get("reason", ""))
        elif act in ("gifts_block", "gifts_unblock") and has_perm(g.user, "moderation") and u["role"] == "user":
            ex("UPDATE users SET gifts_blocked=? WHERE id=?", (1 if act == "gifts_block" else 0, uid))
            audit(g.user["id"], "user." + act, uid, request.form.get("reason", "")[:100])
            flash("Réception de cadeaux bloquée." if act == "gifts_block" else "Réception de cadeaux rétablie.", "ok")
        elif act == "activate" and has_perm(g.user, "moderation") and u["status"] != "deleted":
            ex("UPDATE users SET status='active', pause_reason=NULL, email_verified=1, phone_verified=CASE WHEN phone IS NOT NULL THEN 1 ELSE phone_verified END WHERE id=?", (uid,))
            audit(g.user["id"], "user.activate", uid, "")
            flash("Membre activé.", "ok")
        elif act == "photo" and (has_perm(g.user, "moderation") or has_perm(g.user, "support")) and u["status"] != "deleted":
            from ..services import photos as photos_svc
            try:
                r = photos_svc.add_by_admin(uid, request.files.get("photo"), private=bool(request.form.get("private")), main=bool(request.form.get("main")) and not request.form.get("private"), reviewer_id=g.user["id"])
                audit(g.user["id"], "user.photo_added", uid, f"photo {r['photo_id']}")
                flash("Photo ajoutée." if r["status"] == "ok" else "Photo reçue, laissée en modération (" + r.get("note", "") + ").", "ok")
            except ValueError as e:
                flash(str(e), "error")
        elif act == "delete" and has_perm(g.user, "*") and u["role"] == "user" and uid != g.user["id"] and u["status"] != "deleted":
            _admin_delete_user(uid)
            audit(g.user["id"], "user.delete", uid, request.form.get("reason", ""))
        elif act == "role" and has_perm(g.user, "*") and request.form.get("role") in ("user", "moderator", "support", "finance", "admin"):
            ex("UPDATE users SET role=? WHERE id=?", (request.form["role"], uid))
            audit(g.user["id"], "user.role", uid, request.form["role"])
        elif act == "badge" and has_perm(g.user, "*"):
            (grant_badge if request.form.get("op") == "grant" else revoke_badge)(uid, request.form.get("code"))
            audit(g.user["id"], "user.badge", uid, request.form.get("code"))
        elif act == "promo" and has_perm(g.user, "finance"):
            n = request.form.get("coins", type=int) or 0
            if n:
                wallet.grant_promo(uid, n, "admin", g.user["id"], f"adm:{uid}:{secrets.token_hex(4)}", request.form.get("note", "")[:100])
                audit(g.user["id"], "user.promo_coins", uid, str(n))
        flash("Action effectuée.", "ok")
        if request.form.get("back") == "list":
            return redirect(url_for("admin.users"))
        return redirect(url_for("admin.user_detail", uid=uid))
    audit(g.user["id"], "user.view", uid)
    return render_template("admin/user_detail.html", u=u, w=wallet.summary(uid), badges=user_badges(uid), allb=q("SELECT code,name FROM badges ORDER BY category,sort"),
                           reps=q("SELECT * FROM reports WHERE target_type='user' AND target_id=? ORDER BY id DESC LIMIT 10", (uid,)), n_sessions=val("SELECT COUNT(*) FROM user_sessions WHERE user_id=? AND revoked=0", (uid,)))


# ------------------------------------------------------------------ photos à approuver
@bp.route("/photos")
@needs("moderation")
def photos_queue():
    from ..services import photos as ps
    return render_template("admin/photos.html", rows=ps.pending_list(60))


@bp.route("/photos/<int:pid>/decide", methods=["POST"])
@needs("moderation")
def photo_decide(pid):
    from ..services import photos as ps
    try:
        if request.form.get("act") == "approve":
            ps.approve(pid, g.user["id"])
        else:
            ps.reject(pid, (request.form.get("reason") or "").strip(), g.user["id"])
        audit(g.user["id"], "photo." + ("approved" if request.form.get("act") == "approve" else "rejected"), pid)
    except ValueError:
        pass
    return redirect(url_for("admin.photos_queue"))


# ------------------------------------------------------------------ modération
@bp.route("/moderation")
@needs("moderation")
def moderation():
    reps = q("SELECT r.*, u.display_name rname FROM reports r LEFT JOIN users u ON u.id=r.reporter_id WHERE r.status='open' AND r.target_type!='support' ORDER BY r.id")
    ctx = {}
    for r in reps:  # contexte limité au message signalé (pas d'accès indiscriminé aux conversations)
        if r["target_type"] == "message":
            m = q1("SELECT * FROM messages WHERE id=?", (r["target_id"],))
            ctx[r["id"]] = (m["body"] if m else "(supprimé)")
        elif r["target_type"] == "post":
            p = q1("SELECT * FROM posts WHERE id=?", (r["target_id"],))
            ctx[r["id"]] = (p["body"] if p else "(supprimé)")
    return render_template("admin/moderation.html", reps=reps, ctx=ctx, posts=q("SELECT p.*, u.display_name FROM posts p JOIN users u ON u.id=p.user_id WHERE p.status='pending'"),
                           appeals=q("SELECT a.*, u.display_name FROM appeals a JOIN users u ON u.id=a.user_id WHERE a.status='open'"),
                           support=q("SELECT r.*, u.display_name FROM reports r JOIN users u ON u.id=r.reporter_id WHERE r.target_type='support' AND r.status='open'"),
                           events=q("SELECT * FROM events WHERE status='pending'"), anns=q("SELECT a.*, u.display_name FROM announcements a JOIN users u ON u.id=a.user_id WHERE a.status='pending'"))


def decide_report(rid, act, actor_id=None):
    """Clôt un signalement ; utilisé par l'interface admin et par le MCP. Renvoie ce qui a réellement été fait."""
    r = q1("SELECT * FROM reports WHERE id=? AND target_type!='support'", (rid,))
    if not r:
        raise ValueError("signalement introuvable")
    target_user = None
    if r["target_type"] == "user":
        target_user = r["target_id"]
    elif r["target_type"] == "message":
        m = q1("SELECT sender_id FROM messages WHERE id=?", (r["target_id"],))
        target_user = m["sender_id"] if m else None
    elif r["target_type"] == "post":
        p = q1("SELECT user_id FROM posts WHERE id=?", (r["target_id"],))
        target_user = p["user_id"] if p else None
    if act == "suspend" and target_user:
        ex("UPDATE users SET status='suspended', pause_reason=? WHERE id=?", ("Signalement : " + (r["reason"] or ""), target_user))
        ex("UPDATE user_sessions SET revoked=1 WHERE user_id=?", (target_user,))
    elif act == "delete_content":
        if r["target_type"] == "message":
            ex("UPDATE messages SET deleted_all=1, body='' WHERE id=?", (r["target_id"],))
        elif r["target_type"] == "post":
            ex("DELETE FROM posts WHERE id=?", (r["target_id"],))
    elif act == "warn" and target_user:
        notify.send(target_user, "security", name="Avertissement de la modération : respectez les règles de la communauté.")
    ex("UPDATE reports SET status='closed', reviewer_id=?, decision=? WHERE id=?", (actor_id, act, rid))
    audit(actor_id, f"report.{act}", rid, f"{r['target_type']}#{r['target_id']}")
    return {"ok": True, "report_id": rid, "decision": act, "member_id": target_user}


@bp.route("/moderation/report/<int:rid>", methods=["POST"])
@needs("moderation")
def report_decide(rid):
    try:
        decide_report(rid, request.form.get("act"), g.user["id"])
    except ValueError:
        abort(404)
    return redirect(url_for("admin.moderation"))


@bp.route("/moderation/support/<int:rid>", methods=["POST"])
@needs("support")
def support_reply(rid):
    r = q1("SELECT * FROM reports WHERE id=? AND target_type='support'", (rid,)) or abort(404)
    txt = (request.form.get("reply") or "")[:1500]
    ex("UPDATE reports SET status='closed', reviewer_id=?, decision=? WHERE id=?", (g.user["id"], txt, rid))
    ex("INSERT INTO notifications(user_id,kind,title,body,link,created_at) VALUES(?,?,?,?,?,?)", (r["reporter_id"], "support", "Réponse du support", txt, "/support", now()))
    return redirect(url_for("admin.moderation"))


@bp.route("/moderation/post/<int:pid>/<act>", methods=["POST"])
@needs("moderation")
def post_decide(pid, act):
    if act == "approve":
        ex("UPDATE posts SET status='ok' WHERE id=?", (pid,))
    else:
        ex("DELETE FROM posts WHERE id=?", (pid,))
    audit(g.user["id"], f"post.{act}", pid)
    return redirect(url_for("admin.moderation"))


def decide_appeal(aid, act, actor_id=None):
    a = q1("SELECT * FROM appeals WHERE id=?", (aid,))
    if not a:
        raise ValueError("appel introuvable")
    ex("UPDATE appeals SET status=? WHERE id=?", ("accepted" if act == "accept" else "rejected", aid))
    if act == "accept":
        ex("UPDATE users SET status='active' WHERE id=?", (a["user_id"],))
    notify.send(a["user_id"], "security", name="Votre appel a été " + ("accepté : compte réactivé." if act == "accept" else "examiné et refusé."))
    audit(actor_id, f"appeal.{act}", aid)
    return {"ok": True, "member_id": a["user_id"], "decision": act}


@bp.route("/moderation/appeal/<int:aid>/<act>", methods=["POST"])
@needs("moderation")
def appeal_decide(aid, act):
    try:
        decide_appeal(aid, act, g.user["id"])
    except ValueError:
        abort(404)
    return redirect(url_for("admin.moderation"))


@bp.route("/moderation/event/<int:eid>/<act>", methods=["POST"])
@needs("moderation")
def event_decide(eid, act):
    ex("UPDATE events SET status=? WHERE id=?", ("approved" if act == "approve" else "rejected", eid))
    return redirect(url_for("admin.moderation"))


def decide_announcement(aid, act, actor_id=None):
    """Approuve (publie ou programme) ou refuse une annonce ; utilisé par l'interface admin et par le MCP."""
    a = q1("SELECT * FROM announcements WHERE id=?", (aid,))
    if not a:
        raise ValueError("annonce introuvable")
    published = None
    if act == "approve":
        if not a["consent"]:
            raise ValueError("pas de consentement du membre : publication impossible")
        sched = a["scheduled_at"] and a["scheduled_at"] > now()
        ex("UPDATE announcements SET status=?, published_at=? WHERE id=?", ("scheduled" if sched else "published", None if sched else now(), aid))
        if not sched:
            published = publish_announcement(aid)
    else:
        ex("UPDATE announcements SET status='draft' WHERE id=?", (aid,))
    audit(actor_id, f"announcement.{act}", aid)
    return {"ok": True, "status": q1("SELECT status FROM announcements WHERE id=?", (aid,))["status"], "sent_to_publiax": published}


@bp.route("/moderation/announcement/<int:aid>/<act>", methods=["POST"])
@needs("moderation")
def ann_decide(aid, act):
    q1("SELECT 1 FROM announcements WHERE id=?", (aid,)) or abort(404)
    try:
        r = decide_announcement(aid, act, g.user["id"])
        if act == "approve":
            if r["status"] == "scheduled":
                flash("Approuvée : programmée, elle partira à l'heure prévue.", "ok")
            elif r["sent_to_publiax"]:
                flash("✅ Approuvée et envoyée à Publiax. Vérifiez qu'elle est bien apparue sur la page Facebook.", "ok")
            else:
                err = q1("SELECT detail FROM audit_log WHERE action='publiax.error' AND target=? ORDER BY id DESC LIMIT 1", (str(aid),))
                flash("⚠️ Approuvée, mais l'envoi à Publiax n'a pas abouti" + (f" ({err['detail'][:120]})" if err else " (Publiax non configuré ?)") + ". Vérifiez sur Facebook avant de renvoyer.", "error")
        else:
            flash("Annonce refusée.", "ok")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.moderation"))


def publish_announcement(aid):
    """Publication via l'API Publiax configurée (consentement obligatoire, aucun numéro privé). Sans config : lien public seul."""
    a = q1("SELECT * FROM announcements WHERE id=? AND consent=1", (aid,))
    base, key, path, tpl = setting("publiax.api_url", ""), setting("publiax.api_key", ""), setting("publiax.publish_path", ""), setting("publiax.payload_template", "")
    if not (a and base and key and path and tpl):
        return False
    from ..services import shortlinks
    target = f"{current_app.config['BASE_URL']}/a/{a['slug']}"
    if a["kind"] == "profile":
        from ..services import profile_share
        owner = q1("SELECT * FROM users WHERE id=?", (a["user_id"],))
        if owner and owner["public_profile"]:
            target = profile_share.profile_url(owner)  # le lien du profil public figure sur la publication Facebook
    link = shortlinks.shorten(target, created_by=a["user_id"])
    image = f"{current_app.config['BASE_URL']}/media/p/{a['image']}" if a["image"] else ""
    if "{link}" not in tpl:
        tpl = tpl.replace("{text}", "{text}\\n{link}", 1)  # le lien doit toujours apparaître sur la publication
    body = (tpl.replace("{text}", json.dumps(f"{a['title']} — {a['body']}")[1:-1]).replace("{link}", link).replace("{image}", image)
            .replace("{destinations}", setting("publiax.destinations", "")))
    try:
        req = urllib.request.Request(base.rstrip("/") + path, data=body.encode(), method="POST", headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        audit(None, "publiax.error", aid, str(e)[:200])
        return False


# --------------------------------------------------------------- vérifications
@bp.route("/verifications")
@needs("verification")
def verifications():
    return render_template("admin/verifications.html", rows=q("SELECT v.*, u.display_name, u.main_photo FROM verifications v JOIN users u ON u.id=v.user_id WHERE v.status='pending' ORDER BY v.id"))


@bp.route("/verifications/<int:vid>/img/<int:n>")
@needs("verification")
def verif_img(vid, n):
    v = q1("SELECT * FROM verifications WHERE id=?", (vid,)) or abort(404)
    name = {1: v["file1"], 2: v["file2"], 3: v["file3"]}.get(n)
    if not name or v["purged"]:
        abort(404)
    audit(g.user["id"], "verif.view_document", vid, f"fichier {n} de l'utilisateur {v['user_id']}")  # chaque consultation est journalisée
    try:
        with open(os.path.join(current_app.config["UPLOAD_DIR"], "verif", os.path.basename(name)), "rb") as fh:
            data = _fernet().decrypt(fh.read())
    except (OSError, ValueError):
        abort(404)
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@bp.route("/verifications/<int:vid>/decide", methods=["POST"])
@needs("verification")
def verif_decide(vid):
    v = q1("SELECT * FROM verifications WHERE id=? AND status='pending'", (vid,)) or abort(404)
    act = request.form.get("act")
    if act == "approve":
        if v["kind"] == "identity" and not all(request.form.get(k) for k in ("majority", "coherence", "face", "validity")):
            flash("Cochez les quatre contrôles (majorité, cohérence, visage, validité) avant d'approuver.", "error")
            return redirect(url_for("admin.verifications"))
        ex("UPDATE users SET %s=1 WHERE id=?" % ("photo_verified" if v["kind"] == "photo" else "identity_verified"), (v["user_id"],))
        status, kind = "approved", "verif_ok"
        from .me import reward_referrals
        reward_referrals(v["user_id"])
    else:
        status, kind = "rejected", "verif_ko"
    ex("UPDATE verifications SET status=?, reviewer_id=?, note=?, decided_at=? WHERE id=?", (status, g.user["id"], (request.form.get("note") or "")[:300], now(), vid))
    refresh_badges(v["user_id"])
    notify.send(v["user_id"], kind, name="Photo vérifiée" if v["kind"] == "photo" else "Identité vérifiée", link="/me/verify")
    if setting_int("verif.retention_days", 7) == 0:
        purge_verification(vid)
    audit(g.user["id"], f"verif.{status}", vid, v["kind"])
    return redirect(url_for("admin.verifications"))


def purge_verification(vid):
    v = q1("SELECT * FROM verifications WHERE id=?", (vid,))
    for n in (v["file1"], v["file2"], v["file3"]):
        if n:
            try:
                os.remove(os.path.join(current_app.config["UPLOAD_DIR"], "verif", n))
            except OSError:
                pass
    ex("UPDATE verifications SET purged=1, file1=NULL, file2=NULL, file3=NULL WHERE id=?", (vid,))


# ------------------------------------------------------------ finance & retraits
@bp.route("/payments")
@needs("payments")
def payments_list():
    rows = q("SELECT p.*, u.display_name FROM payments p JOIN users u ON u.id=p.user_id ORDER BY p.id DESC LIMIT 200")
    if request.args.get("format") == "csv":
        return _csv("payments", rows)
    return render_template("admin/payments.html", rows=rows)


@bp.route("/payments/<int:pid>/refund", methods=["POST"])
@needs("payments")
def payment_refund(pid):
    try:
        n = payments.refund(pid, g.user["id"])
        flash(f"Remboursement enregistré ({n} AfroCoins repris). Le remboursement monétaire se fait chez le prestataire.", "ok")
    except payments.PaymentError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.payments_list"))


@bp.route("/payments/<int:pid>/check", methods=["POST"])
@needs("payments")
def payment_check(pid):
    p = q1("SELECT * FROM payments WHERE id=?", (pid,)) or abort(404)
    flash(f"Statut local : {p['status']} (réf. prestataire {p['provider_ref'] or '—'}). La vérification distante dépend de la documentation du prestataire.", "ok")
    return redirect(url_for("admin.payments_list"))


@bp.route("/withdrawals")
@needs("withdrawals")
def withdrawals():
    rows = q("""SELECT w.*, u.display_name, u.identity_verified, a.operator, a.msisdn, a.holder, a.verified FROM withdrawals w JOIN users u ON u.id=w.user_id
                LEFT JOIN payout_accounts a ON a.id=w.account_id ORDER BY w.status='pending' DESC, w.id DESC LIMIT 200""")
    accts = q("SELECT a.*, u.display_name FROM payout_accounts a JOIN users u ON u.id=a.user_id WHERE a.verified=0")
    return render_template("admin/withdrawals.html", rows=rows, accts=accts, enabled=flag("feature.withdrawals", False))


@bp.route("/withdrawals/<int:wid>/<act>", methods=["POST"])
@needs("withdrawals")
def withdrawal_decide(wid, act):
    w = q1("SELECT * FROM withdrawals WHERE id=? AND status='pending'", (wid,)) or abort(404)
    with tx() as db:
        if act == "approve":
            u = db.execute("SELECT identity_verified FROM users WHERE id=?", (w["user_id"],)).fetchone()
            ac = db.execute("SELECT verified FROM payout_accounts WHERE id=?", (w["account_id"],)).fetchone()
            if not (u and u["identity_verified"] and ac and ac["verified"]):
                flash("Identité ou compte Mobile Money non vérifié : approbation impossible.", "error")
                return redirect(url_for("admin.withdrawals"))
            wallet.credit(w["user_id"], "cash_blocked", -w["gross_xaf"], "withdraw", wid, f"wd:{wid}:ok-", "Retrait approuvé", db=db)
            wallet.credit(w["user_id"], "cash_withdrawn", w["gross_xaf"], "withdraw", wid, f"wd:{wid}:ok+", "Retrait approuvé", db=db)
            db.execute("UPDATE withdrawals SET status='approved', reviewer_id=?, decided_at=? WHERE id=?", (g.user["id"], now(), wid))
        else:
            wallet.credit(w["user_id"], "cash_blocked", -w["gross_xaf"], "withdraw", wid, f"wd:{wid}:ko-", "Retrait refusé", db=db)
            wallet.credit(w["user_id"], "cash_available", w["gross_xaf"], "withdraw", wid, f"wd:{wid}:ko+", "Retrait refusé", db=db)
            db.execute("UPDATE withdrawals SET status='rejected', reviewer_id=?, note=?, decided_at=? WHERE id=?", (g.user["id"], request.form.get("note", "")[:200], now(), wid))
    notify.send(w["user_id"], "withdraw_ok" if act == "approve" else "withdraw_ko", name=w["gross_xaf"], link="/wallet")
    audit(g.user["id"], f"withdrawal.{act}", wid, f"{w['gross_xaf']} FCFA")
    return redirect(url_for("admin.withdrawals"))


@bp.route("/payout-account/<int:aid>/<act>", methods=["POST"])
@needs("withdrawals")
def payout_decide(aid, act):
    if act == "verify":
        ex("UPDATE payout_accounts SET verified=1 WHERE id=?", (aid,))
    else:
        ex("DELETE FROM payout_accounts WHERE id=?", (aid,))
    audit(g.user["id"], f"payout_account.{act}", aid)
    return redirect(url_for("admin.withdrawals"))


def finance_figures():
    """Compte de résultat simplifié (page Finance et MCP)."""
    cv = wallet.coin_value_xaf()
    d30 = now(delta_days=-30)
    net_coins = lambda rt: -val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE bucket IN ('coins_bought','coins_promo') AND ref_type=?", (rt,))
    cash_by = lambda rt: val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE bucket='cash_pending' AND amount>0 AND ref_type=?", (rt,))
    recharges = val("SELECT COALESCE(SUM(amount_xaf),0) FROM payments WHERE status='success' AND purpose='coins'")
    rec30 = val("SELECT COALESCE(SUM(amount_xaf),0) FROM payments WHERE status='success' AND purpose='coins' AND created_at>?", (d30,))
    gifts_val = val("SELECT COALESCE(SUM(bought_part),0) FROM gift_sends WHERE status='accepted'") * cv + val("SELECT COALESCE(SUM(promo_part),0) FROM gift_sends WHERE status='accepted'") * 0
    rows = dict(
        recharges=recharges, recharges30=rec30,
        badges=int(net_coins("badge") * cv), boosts=int((net_coins("boost") + net_coins("superlike")) * cv),
        gifts=int(gifts_val - cash_by("gift")), wa=int(net_coins("wa") * cv - cash_by("wa")),
        commissions=val("SELECT COALESCE(SUM(commission_xaf),0) FROM withdrawals WHERE status='approved'"),
        ads=val("SELECT COALESCE(SUM(amount_xaf),0) FROM payments WHERE status='success' AND purpose='ad_campaign'"),
        fees=int(recharges * float(setting("payments.fee_pct", 0)) / 100),
        owed=val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE bucket IN ('cash_pending','cash_available','cash_blocked')"),
        wd_pending=val("SELECT COALESCE(SUM(gross_xaf),0) FROM withdrawals WHERE status='pending'"), wd_done=val("SELECT COALESCE(SUM(gross_xaf),0) FROM withdrawals WHERE status='approved'"),
        refunds=val("SELECT COALESCE(SUM(amount_xaf),0) FROM payments WHERE status='refunded'"), ai_tokens=val("SELECT COALESCE(SUM(tokens),0) FROM ai_usage"),
        coins_outstanding=val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE bucket IN ('coins_bought','coins_promo')"),
    )
    rows["net"] = rows["badges"] + rows["boosts"] + rows["gifts"] + rows["wa"] + rows["commissions"] + rows["ads"] - rows["fees"]
    # couverture : AfroCash dû ≤ encaissements nets des remboursements
    rows["coverage_ok"] = rows["owed"] + rows["wd_done"] <= max(0, rows["recharges"] - rows["refunds"])
    return rows


@bp.route("/finance")
@needs("finance")
def finance():
    rows = finance_figures()
    by_country = q("SELECT u.country_res c, COALESCE(SUM(p.amount_xaf),0) rec FROM payments p JOIN users u ON u.id=p.user_id WHERE p.status='success' AND p.purpose='coins' GROUP BY u.country_res ORDER BY rec DESC")
    return render_template("admin/finance.html", r=rows, by_country=by_country)


# ------------------------------------------------------------------- analytics
@bp.route("/analytics")
@needs("users:read")
def analytics():
    def vis(since):
        return val("SELECT COUNT(*) FROM pageviews WHERE created_at>?", (since,)), val("SELECT COUNT(DISTINCT vid) FROM pageviews WHERE created_at>?", (since,))
    periods = {"24 h": now(delta_days=-1), "7 jours": now(delta_days=-7), "30 jours": now(delta_days=-30)}
    aud = {k: vis(v) for k, v in periods.items()}
    top = lambda col: q(f"SELECT COALESCE({col},'inconnu') k, COUNT(*) n FROM pageviews WHERE created_at>? GROUP BY k ORDER BY n DESC LIMIT 8", (now(delta_days=-30),))
    daily = q("SELECT substr(created_at,1,10) d, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE created_at>? GROUP BY d ORDER BY d", (now(delta_days=-14),))
    signups30 = val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND created_at>?", (d30 := now(delta_days=-30),))
    uniq30 = aud["30 jours"][1]
    eng = dict(
        signups=signups30, completed=val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND main_photo IS NOT NULL AND bio IS NOT NULL AND bio!='' AND status='active'"),
        active=val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND last_seen>? AND status='active'", (now(delta_days=-7),)), verified=val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND (phone_verified=1 OR photo_verified=1 OR identity_verified=1)"),
        messages=val("SELECT COUNT(*) FROM messages WHERE created_at>?", (d30,)), matches=val("SELECT COUNT(*) FROM likes a JOIN likes b ON a.from_id=b.to_id AND a.to_id=b.from_id WHERE a.from_id<a.to_id"),
        gifts=val("SELECT COUNT(*) FROM gift_sends WHERE created_at>?", (d30,)), conv_visit=round(100 * signups30 / uniq30, 1) if uniq30 else 0,
        conv_active=round(100 * val("SELECT COUNT(DISTINCT u.id) FROM users u WHERE u.created_at>? AND (EXISTS(SELECT 1 FROM messages WHERE sender_id=u.id) OR EXISTS(SELECT 1 FROM likes WHERE from_id=u.id))", (d30,)) / signups30, 1) if signups30 else 0,
        feedback=val("SELECT COUNT(*) FROM reports WHERE target_type='support' AND created_at>?", (d30,)),
    )
    def retention(days):
        cohort = val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND created_at<=?", (now(delta_days=-days),))
        back = val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND created_at<=? AND last_seen>=DATE_ADD(created_at, INTERVAL ? DAY)", (now(delta_days=-days), days)) if is_mysql() else val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND created_at<=? AND last_seen>=datetime(created_at, ?)", (now(delta_days=-days), f"+{days} days"))
        return (round(100 * back / cohort, 1) if cohort else None), cohort
    ret = {f"J{d}": retention(d) for d in (1, 7, 30)}
    st = ad_stats()
    camps = []
    for c in q("SELECT * FROM campaigns ORDER BY id"):
        s = st.get(c["id"], {"imp": 0, "click": 0, "signup": 0, "shop": 0, "sale": 0, "value": 0, "ctr": 0})
        camps.append((c, s))
    af = {k: sum(s[k] for _c, s in camps) for k in ("imp", "click", "signup", "shop", "sale")}
    af_country = q("SELECT COALESCE(country,'inconnu') k, kind, COUNT(*) n FROM ad_events WHERE kind IN ('click','signup','shop','sale') GROUP BY k, kind ORDER BY n DESC LIMIT 30")
    if request.args.get("format") == "csv":
        return _csv("analytics-journalier", [{"jour": d["d"], "pages_vues": d["n"], "visiteurs_uniques": d["u"]} for d in daily])
    return render_template("admin/analytics.html", aud=aud, countries=top("country"), devices=top("device"), browsers=top("browser"), sources=top("source"), utms=top("utm"),
                           daily=daily, eng=eng, ret=ret, camps=camps, af=af, af_country=af_country,
                           online=val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND last_seen>?", (now(delta_minutes=-5),)))


@bp.route("/limits", methods=["GET", "POST"])
@needs("*")
def limits():
    """Paliers de confiance : plafonds par jour pour les profils sans photo / photo non vérifiée + interrupteur d'urgence."""
    from ..services import tiers
    if request.method == "POST":
        set_setting("limits.enabled", "1" if request.form.get("enabled") else "0")
        for k, _l, _a, _b in tiers.LIMITS:
            for t in (tiers.NOPHOTO, tiers.UNVERIFIED):
                v = request.form.get(f"{k}.{t}")
                if v is not None and v.strip().isdigit():
                    set_setting(f"limits.{k}.{t}", v.strip())
        for k in ("photos.max_public", "photos.max_private", "photos.max_public_vip", "photos.max_private_vip"):
            v = request.form.get(k)
            if v is not None and v.strip().isdigit():
                set_setting(k, v.strip())
        if request.form.get("gifts_form"):
            set_setting("gifts.recv_require_email", "1" if request.form.get("gifts_require_email") else "0")
            for k in ("gifts.recv_min_days", "email.verify_bonus_coins"):
                v = request.form.get(k)
                if v is not None and v.strip().isdigit():
                    set_setting(k, str(min(int(v.strip()), 365)))
        audit(g.user["id"], "limits.settings", "enabled" if request.form.get("enabled") else "disabled", "")
        flash("Limites enregistrées.", "ok")
        return redirect(url_for("admin.limits"))
    from ..db import setting_int as _si
    ph = {k: _si(k, 30 if k.endswith("_vip") else 10) for k in ("photos.max_public", "photos.max_private", "photos.max_public_vip", "photos.max_private_vip")}
    from ..services import giftrules
    return render_template("admin/limits.html", gr=giftrules.rules(), ph=ph, st=tiers.status(), limits=tiers.LIMITS, tiers_=(tiers.NOPHOTO, tiers.UNVERIFIED), labels=tiers.LABEL)


@bp.route("/premium", methods=["GET", "POST"])
@needs("*")
def premium():
    """Interrupteur central des fonctionnalités premium : seuil de membres réels, activation automatique ou forcée."""
    from ..services import features
    if request.method == "POST":
        force = request.form.get("force", "auto")
        if force not in ("auto", "on", "off"):
            force = "auto"
        set_setting("premium.force", force)
        try:
            set_setting("premium.threshold", str(max(1, int(request.form.get("threshold") or 1000))))
        except ValueError:
            pass
        if request.form.get("reset") == "1":
            set_setting("premium.activated_at", "")
        audit(g.user["id"], "premium.settings", force, request.form.get("threshold", ""))
        flash("Réglages premium enregistrés.", "ok")
        return redirect(url_for("admin.premium"))
    return render_template("admin/premium.html", st=features.status(), feats=q("SELECT * FROM premium_features ORDER BY code"), modes=features.MODES)


@bp.route("/health")
@needs("*")
def health():
    from ..services import health as h
    s = h.snapshot()
    return render_template("admin/health.html", s=s, advice=h.advice(s))


@bp.route("/funnel")
@needs("users:read")
def funnel_page():
    from ..services import funnel, metaads
    a = request.args
    r = funnel.report(a.get("days", 7), a.get("start", ""), a.get("end", ""), **{k: a.get(k, "") for k, _c in funnel.FILTERS})
    if a.get("format") == "csv":
        return _csv("entonnoir", [{"etape": s["label"], "visiteurs": s["visitors"], "pct_accueil": s["of_home"], "pct_etape_precedente": s["of_prev"], "perdus": s["lost"]} for s in r["steps"]])
    return render_template("admin/funnel.html", r=r, meta=metaads.status(), args=a)


@bp.route("/stats")
@needs("users:read")
def stats():
    from markupsafe import Markup
    from ..services import charts, webstats
    try:
        days, tz = int(request.args.get("days", 30)), max(-12, min(14, int(request.args.get("tz", setting_int("stats.tz", 0)))))
    except ValueError:
        days, tz = 30, 0
    country = (request.args.get("country") or "").strip().upper()[:2]
    source = (request.args.get("source") or "").strip()[:80]
    o = webstats.overview(days, country, source, tz)
    if request.args.get("format") == "csv":
        return _csv("statistiques-pays", [{"pays": c["name"], "code": c["code"], "visiteurs": c["visitors"], "pages_vues": c["views"], "part_pct": c["share"], "inscrits": c["signups"], "conversion_pct": c["conv"]} for c in o["countries"]])
    t = o["trend"]
    ch = dict(
        trend=charts.line(t["labels"], [("Visiteurs", t["visitors"], "#f51b68"), ("Pages vues", t["views"], "#43091f")]),
        hours=charts.bars([f"{h:02d}" for h in range(24)], o["hours"]), heat=charts.heatmap(o["heat"]),
        mediums=charts.donut([(k, v) for k, v in o["mediums"].items() if v]), devices=charts.donut(o["devices"]), browsers=charts.donut(o["browsers"]), systems=charts.donut(o["systems"]),
        languages=charts.donut(o["languages"]),
        countries=charts.hbars([(Markup(f'<a href="?days={days}&country={c["code"]}">{c["flag"]} {webstats.escape_name(c["name"])}</a>') if c["code"] else "🌐 Inconnu", c["visitors"], f'· {c["share"]} %') for c in o["countries"][:10]]),
        socials=charts.hbars([(n, v, "") for n, v in o["socials"]], color="#3b82f6"),
        sources=charts.hbars([((Markup(f'<a href="?days={days}&source={s["raw"]}">{webstats.escape_name(s["name"])}</a>') if s["raw"] else webstats.escape_name(s["name"])) + Markup(f'<br><span class="muted small">{s["medium"]}</span>'), s["visitors"], "") for s in o["sources"]], color="#1fa89a"),
        pages=charts.hbars([(webstats.escape_name(p["path"]), p["views"], f'· {p["visitors"]} visiteurs') for p in o["pages"]], color="#8b5cf6"),
        funnel=charts.hbars([(n, v, "") for n, v in o["funnel"]], color="#f59e0b"))
    return render_template("admin/stats.html", o=o, ch=ch, webstats=webstats)


# ------------------------------------------------------------------- réglages
KNOWN = [
    ("site.name", "Nom du site"), ("site.slogan", "Slogan"), ("legal.company", "Société"), ("legal.company_no", "N° d'entreprise"), ("legal.address", "Adresse légale"),
    ("legal.contact_email", "E-mail de contact"), ("social.facebook", "Facebook (URL)"), ("social.instagram", "Instagram (URL)"), ("social.x", "X (URL)"), ("social.telegram", "Telegram (URL)"), ("social.tiktok", "TikTok (URL)"),
    ("cash.coin_value_xaf", "Valeur d'un AfroCoin (FCFA)"), ("cash.creator_share", "Part reversée au destinataire (0-1)"), ("cash.hold_days", "Délai de disponibilité AfroCash (jours) — anti-fraude, 30 recommandé"), ("fraud.new_days", "Anti-fraude : un compte est « récent » pendant (jours)"), ("fraud.new_gift_cap_coins", "Anti-fraude : cadeaux max / destinataire / 24 h, compte récent (AfroCoins)"), ("fraud.suspend_on_chargeback", "Anti-fraude : suspendre l'acheteur si un paiement contesté est déjà dépensé (1/0)"), ("cash.pair_cap_xaf", "Plafond AfroCash / paire / 30 j (FCFA)"),
    ("withdraw.commission_pct", "Commission retrait (%)"), ("withdraw.min_xaf", "Retrait minimum (FCFA)"), ("payments.fee_pct", "Frais prestataire estimés (%)"),
    ("welcome.bonus_coins", "Bonus de bienvenue (AfroCoins promo)"), ("referral.bonus_coins", "Bonus de parrainage"), ("referral.commission_pct", "Parrainage : commission sur recharges des filleuls (%)"), ("referral.months", "Parrainage : durée de la commission (mois)"), ("referral.hold_days", "Parrainage : délai avant disponibilité (jours)"), ("referral.monthly_cap_xaf", "Parrainage : plafond de commission / parrain / 30 j (FCFA, 0 = aucun)"), ("album.enabled", "Albums privés payants actifs (1/0)"), ("album.creator_share", "Album : part du propriétaire (0-1)"), ("album.min_price", "Album : prix minimum (AfroCoins)"), ("album.max_price", "Album : prix maximum (AfroCoins)"), ("album.min_photos", "Album : photos approuvées minimum pour vendre"), ("referral.cap", "Plafond de parrainages récompensés"),
    ("msg.unanswered_cap", "Messages sans réponse autorisés (hors match)"), ("reg.max_per_device_day", "Inscriptions max / appareil / jour"), ("reg.max_per_ip_hour", "Essais d'inscription max / adresse IP / heure (partagée par un opérateur mobile)"), ("verif.retention_days", "Conservation des documents (jours, 0 = suppression immédiate)"),
    ("ai.monthly_budget_usd", "Budget IA mensuel (USD, 0 = illimité)"), ("ai.openrouter_key", "Clé OpenRouter (secret)"),
    ("codexastral.url", "URL CodexAstral (promo compatibilité)"),
    ("publiax.api_url", "Publiax : URL de l'API"), ("publiax.api_key", "Publiax : clé API (secret)"), ("publiax.publish_path", "Publiax : chemin de publication"),
    ("publiax.payload_template", "Publiax : gabarit JSON ({text} {link} {destinations})"), ("publiax.destinations", "Publiax : destinations (liste)"),
    ("stripe.enabled", "Stripe actif (1/0)"), ("stripe.secret_key", "Stripe : clé secrète sk_test_… / sk_live_… (secret)"),
    ("stripe.webhook_secret", "Stripe : secret webhook whsec_… (secret)"),
    ("paypal.enabled", "PayPal actif (1/0)"), ("paypal.env", "PayPal : environnement (sandbox ou live)"), ("paypal.client_id", "PayPal : Client ID"),
    ("paypal.client_secret", "PayPal : Client Secret (secret)"), ("paypal.webhook_id", "PayPal : ID du webhook (WEBHOOK ID, pour les capture/remboursements automatiques)"), ("payments.card_currency", "Devise Stripe/PayPal (USD, EUR, GBP, CAD)"),
    ("smtp.host", "E-mail (SMTP) : serveur (Gmail : smtp.gmail.com)"), ("smtp.port", "E-mail (SMTP) : port (587)"), ("smtp.user", "E-mail (SMTP) : identifiant (adresse Gmail)"),
    ("smtp.password", "E-mail (SMTP) : mot de passe d'application (secret)"), ("smtp.from", "E-mail : expéditeur (ex. AfroDate <ton@gmail.com>)"),
    ("google.client_id", "Google Login : ID client"), ("google.client_secret", "Google Login : code secret (secret)"),
    ("saaspay.enabled", "SaaSPay actif (1/0)"), ("saaspay.api_key", "SaaSPay : clé API sk_test_… / sk_live_… (secret, scope PAYIN)"),
    ("saaspay.webhook_secret", "SaaSPay : secret du webhook (signing_secret, secret)"), ("saaspay.base_url", "SaaSPay : URL de base (laisser vide = automatique selon la clé)"),
]
SECRET_KEYS = {"stripe.secret_key", "stripe.webhook_secret", "paypal.client_secret", "ai.openrouter_key", "publiax.api_key", "saaspay.api_key", "saaspay.webhook_secret", "smtp.password", "google.client_secret"}


@bp.route("/settings", methods=["GET", "POST"])
@needs("admin" if False else "*")
def settings_page():
    if request.method == "POST":
        for k, _l in KNOWN:
            if k not in request.form:
                continue
            v = request.form[k].strip()
            if k in SECRET_KEYS:
                if v:
                    set_setting(k, v, secret=True)
            else:
                set_setting(k, v)
        audit(g.user["id"], "settings.update", "", ",".join(k for k, _l in KNOWN if k in request.form and k not in SECRET_KEYS))
        flash("Réglages enregistrés.", "ok")
        return redirect(url_for("admin.settings_page"))
    vals = {k: ("" if k in SECRET_KEYS else setting(k, "")) for k, _l in KNOWN}
    has_secret = {k: bool(q1("SELECT v FROM settings WHERE k=? AND v IS NOT NULL AND v!=''", (k,))) for k in SECRET_KEYS}
    return render_template("admin/settings.html", known=KNOWN, vals=vals, secrets=SECRET_KEYS, has_secret=has_secret, mode=payments.mode(), live=setting("payments.live_enabled", "0"))


@bp.route("/smtp-test", methods=["POST"])
@needs("*")
def smtp_test():
    """Envoie réellement un e-mail de test (SMTP direct, erreur affichée) à l'adresse saisie."""
    import smtplib
    from email.message import EmailMessage
    from ..services.notify import smtp_cfg
    to = (request.form.get("to") or "").strip()
    c = smtp_cfg()
    try:
        if not EMAIL_RE.match(to):
            raise ValueError("Adresse de test invalide.")
        if not c["host"]:
            raise ValueError("Serveur SMTP non renseigné.")
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = c["sender"] or c["user"], to, "Test AfroDate : l'envoi d'e-mails fonctionne"
        m.set_content("Si vous lisez ceci, le SMTP d'AfroDate est correctement configuré.")
        with smtplib.SMTP(c["host"], c["port"], timeout=15) as s:
            s.starttls()
            if c["user"]:
                s.login(c["user"], c["password"])
            s.send_message(m)
        flash(f"E-mail de test envoyé à {to}.", "ok")
    except Exception as e:  # noqa
        flash(f"SMTP : échec ({str(e)[:200]})", "error")
    return redirect(url_for("admin.settings_page"))


@bp.route("/payments-mode", methods=["POST"])
@needs("*")
def payments_mode():
    mode = request.form.get("mode")
    if mode == "production":
        if request.form.get("confirm") != "ACTIVER":
            flash("Tapez ACTIVER pour confirmer. Vérifiez d'abord que le prestataire autorise les rencontres, cadeaux monétisables et retraits.", "error")
            return redirect(url_for("admin.settings_page"))
        set_setting("payments.live_enabled", "1")
    else:
        set_setting("payments.live_enabled", "0")
    set_setting("payments.mode", "production" if mode == "production" else "sandbox")
    audit(g.user["id"], "payments.mode", mode)
    flash(f"Mode paiements : {mode}.", "ok")
    return redirect(url_for("admin.settings_page"))


# ------------------------------------------------------------- API / système
@bp.route("/apikeys", methods=["GET", "POST"])
@needs("*")
def apikeys():
    newkey = None
    if request.method == "POST":
        if request.form.get("revoke"):
            ex("UPDATE api_keys SET active=0 WHERE id=?", (request.form.get("revoke", type=int),))
        else:
            newkey = "afd_" + secrets.token_urlsafe(32)
            scopes = ",".join(request.form.getlist("scopes")) or "read"
            ex("INSERT INTO api_keys(name,key_hash,scopes,created_at) VALUES(?,?,?,?)", ((request.form.get("name") or "clé")[:40], sha(newkey), scopes, now()))
            audit(g.user["id"], "apikey.create", request.form.get("name"), scopes)
    return render_template("admin/apikeys.html", rows=q("SELECT * FROM api_keys ORDER BY id DESC"), newkey=newkey)


INTEG_KEYS = [
    ("publiax.api_url", "URL de l'API Publiax", "https://…"), ("publiax.api_key", "Clé API Publiax", ""), ("publiax.publish_path", "Chemin de publication", "/…"),
    ("publiax.payload_template", "Gabarit JSON de publication", '{"text":"{text}\\n{link}","media":["{image}"],"destinations":{destinations}}'), ("publiax.destinations", "Destinations (ex. Facebook AfroDate)", '["…"]'),
    ("ai.openrouter_key", "Clé OpenRouter (IA)", ""), ("ai.default_model", "Modèle IA par défaut", "openai/gpt-4o-mini"), ("ai.monthly_budget_usd", "Budget IA mensuel (USD, 0 = illimité)", "0"),
    ("shortio.api_key", "Clé API Short.io (Secret API key)", ""), ("shortio.domain", "Domaine Short.io (ex. go.afrodate.org ou xxx.short.gy)", "go.afrodate.org"),
    ("meta.pixel_id", "Identifiant du Pixel Facebook (chiffres)", "123456789012345"), ("meta.capi_token", "Jeton d'accès de l'API Conversions", ""),
    ("meta.test_event_code", "Code de test Meta (vide en temps normal)", "TEST12345"), ("meta.api_version", "Version de l'API Meta", "v25.0"),
    ("shortlink.enabled", "Liens courts actifs (1/0)", "1"), ("shortlink.base", "Domaine des liens courts (vide = domaine du site)", "https://afrodate.org"),
]
INTEG_SECRET = {"meta.capi_token", "publiax.api_key", "ai.openrouter_key", "shortio.api_key"}


@bp.route("/integrations", methods=["GET", "POST"])
@needs("*")
def integrations():
    """Page unique : Publiax (réseaux sociaux), IA (OpenRouter) et liens courts."""
    if request.method == "POST":
        act = request.form.get("act", "save")
        if act == "save":
            for k, _l, _p in INTEG_KEYS:
                if k not in request.form:
                    continue
                v = request.form[k].strip()
                if k in INTEG_SECRET:
                    if v:
                        set_setting(k, v, secret=True)
                else:
                    set_setting(k, v)
            audit(g.user["id"], "integrations.update", "", ",".join(k for k, _l, _p in INTEG_KEYS if k in request.form and k not in INTEG_SECRET))
            flash("Intégrations enregistrées.", "ok")
        elif act == "short_new":
            from ..services import shortlinks
            try:
                flash("Lien créé : " + shortlinks.shorten((request.form.get("url") or "").strip(), g.user["id"], request.form.get("code")), "ok")
            except ValueError as e:
                flash(str(e), "error")
        elif act == "short_del":
            ex("DELETE FROM short_links WHERE id=?", (request.form.get("id", type=int),))
        return redirect(url_for("admin.integrations") + ("#" + request.form["anchor"] if request.form.get("anchor") else ""))
    vals = {k: ("" if k in INTEG_SECRET else setting(k, "")) for k, _l, _p in INTEG_KEYS}
    has_secret = {k: bool(q1("SELECT v FROM settings WHERE k=? AND v IS NOT NULL AND v!=''", (k,))) for k in INTEG_SECRET}
    ai_set = bool(has_secret["ai.openrouter_key"] or current_app.config.get("OPENROUTER_API_KEY"))
    return render_template("admin/integrations.html", keys=INTEG_KEYS, secrets=INTEG_SECRET, vals=vals, has_secret=has_secret, ai_set=ai_set,
                           links=q("SELECT * FROM short_links ORDER BY id DESC LIMIT 100"), base=current_app.config["BASE_URL"])


@bp.route("/integrations/test/<what>", methods=["POST"])
@needs("*")
def integrations_test(what):
    """Tests sans effet de bord : aucune publication, aucun message envoyé."""
    import urllib.error
    import urllib.request
    try:
        if what == "publiax":
            base, key, path = setting("publiax.api_url", ""), setting("publiax.api_key", ""), setting("publiax.publish_path", "")
            if not (base and key and path):
                raise ValueError("URL, clé et chemin de publication Publiax à renseigner.")
            # GET sur le chemin de publication : Publiax vérifie la clé et liste les pages autorisées, sans rien publier.
            req = urllib.request.Request(base.rstrip("/") + path, headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    code, raw = r.status, r.read()
            except urllib.error.HTTPError as e:
                code, raw = e.code, b""
            try:
                data = json.loads(raw.decode() or "{}")
            except ValueError:
                data = {}
            if code == 200 and isinstance(data, dict) and data.get("ok") is True and data.get("destinations"):
                pages = ", ".join(str(d.get("name") or d.get("id")) for d in data["destinations"])
                flash(f"Publiax : clé acceptée. Page(s) autorisée(s) : {pages}", "ok")
            elif code in (401, 403):
                flash(f"Publiax : clé refusée (HTTP {code}).", "error")
            elif code == 200 and isinstance(data, dict) and data.get("ok") is True:
                flash("Publiax : clé acceptée, mais sa page n'est plus connectée dans Publiax.", "error")
            else:
                flash(f"Publiax : réponse inattendue (HTTP {code}). Vérifiez l'URL et le chemin de publication (/api/v1/publish).", "error")
        elif what == "ai":
            key = setting("ai.openrouter_key", "") or current_app.config.get("OPENROUTER_API_KEY", "")
            if not key:
                raise ValueError("Clé OpenRouter à renseigner.")
            body = json.dumps({"model": setting("ai.default_model", "") or "openai/gpt-4o-mini", "messages": [{"role": "user", "content": "Réponds OK."}], "max_tokens": 5}).encode()
            req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=body, method="POST", headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                json.loads(r.read().decode())
            flash("IA : OpenRouter répond correctement.", "ok")
        elif what == "shortio":
            from ..services import shortlinks
            if not shortlinks.shortio_ready():
                raise ValueError("Clé API et domaine Short.io à renseigner.")
            out = shortlinks._shortio(current_app.config["BASE_URL"] + "/?t=test")
            flash(f"Short.io : lien créé — {out}", "ok")
        else:
            abort(404)
    except ValueError as e:
        flash(str(e), "error")
    except Exception as e:  # noqa
        flash(f"Test {what} échoué : {str(e)[:160]}", "error")
    audit(g.user["id"], "integrations.test", what)
    return redirect(url_for("admin.integrations"))



# --------------------------------------------------- file de publication des profils sur Facebook
def _parse_ids(txt):
    import re
    out = []
    for t in re.split(r"[\s,;]+", txt or ""):
        if t.isdigit() and int(t) not in out:
            out.append(int(t))
    return out[:200]


@bp.route("/profile-queue", methods=["GET", "POST"])
@needs("*")
def profile_queue():
    from datetime import datetime, timedelta

    from ..services import profile_share
    result = None
    if request.method == "POST":
        act = request.form.get("act")
        if act == "cancel":
            aid = request.form.get("aid", type=int)
            ex("UPDATE announcements SET status='draft', scheduled_at=NULL WHERE id=? AND kind='profile' AND status='scheduled'", (aid,))
            audit(g.user["id"], "profiles.unschedule", aid or 0)
            flash("Publication annulée : le profil n'est plus programmé.", "ok")
            return redirect(url_for("admin.profile_queue"))
        ids = _parse_ids(request.form.get("ids"))
        if not ids:
            flash("Collez au moins un ID de membre.", "error")
            return redirect(url_for("admin.profile_queue"))
        try:
            gap = float((request.form.get("every_days") or "1").replace(",", "."))
        except ValueError:
            gap = 1.0
        result = profile_share.schedule_profiles(ids, request.form.get("start") or None, gap, dry_run=(act != "schedule"))
        result["form"] = {"ids": " ".join(map(str, ids)), "start": request.form.get("start", ""), "every_days": request.form.get("every_days", "1")}
        if act == "schedule":
            audit(g.user["id"], "profiles.schedule", 0, f"{len(result['planned'])} programmés, {len(result['skipped'])} ignorés")
            flash(f"{len(result['planned'])} profil(s) programmé(s), {len(result['skipped'])} ignoré(s).", "ok" if result["planned"] else "error")
    sel = "SELECT a.*, u.display_name, u.main_photo, u.city, u.country_res FROM announcements a JOIN users u ON u.id=a.user_id WHERE a.kind='profile' AND a.status=? "
    upcoming = q(sel + "ORDER BY a.scheduled_at", ("scheduled",))
    done = q(sel + "ORDER BY a.published_at DESC LIMIT 200", ("published",))
    failed = {str(r["target"]) for r in q("SELECT DISTINCT target FROM audit_log WHERE action='publiax.error'")}
    last = max([r["scheduled_at"] for r in upcoming if r["scheduled_at"]] or [""])
    base = datetime.strptime(last[:16], "%Y-%m-%d %H:%M") if last else datetime.utcnow().replace(hour=8, minute=0, second=0, microsecond=0)
    next_start = (base + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    return render_template("admin/profile_queue.html", upcoming=upcoming, done=done, failed=failed, result=result, next_start=next_start)

# --------------------------------------------------- article de blog quotidien sur Facebook
@bp.route("/blog-share", methods=["GET", "POST"])
@needs("*")
def blog_share_admin():
    from ..services import blog_share
    if request.method == "POST":
        act = request.form.get("act")
        if act == "toggle":
            blog_share.set_config(enabled_=not blog_share.enabled())
            flash("Publication quotidienne " + ("activée." if blog_share.enabled() else "mise en pause."), "ok")
        elif act == "hour":
            blog_share.set_config(hour_=request.form.get("hour", type=int) or 0)
            flash("Heure enregistrée.", "ok")
        elif act == "now":
            r = blog_share.publish_next(force=True, user_id=g.user["id"], slug=(request.form.get("slug") or None))
            flash(f"Résultat : {r['status']}" + (f" — {r.get('title', '')}" if r.get("title") else "") + (" ⚠️ vérifiez sur Facebook avant de renvoyer." if r["status"] == "uncertain" else ""), "ok" if r["status"] == "published" else "error")
        return redirect(url_for("admin.blog_share_admin"))
    pv = None
    try:
        pv = blog_share.preview()
    except Exception as e:  # noqa
        flash(f"Aperçu indisponible : {str(e)[:100]}", "error")
    return render_template("admin/blog_share.html", on=blog_share.enabled(), hour=blog_share.hour(), upcoming=blog_share.queue(14), hist=blog_share.history(), pv=pv,
                           total=len(blog_share._posts()), done_today=blog_share.shared_today())


# --------------------------------------------------- posters publicitaires Facebook
@bp.route("/posters", methods=["GET", "POST"])
@needs("*")
def posters():
    from datetime import datetime, timedelta

    from ..services import fb_posters, publiax
    if request.method == "POST":
        files = [f for f in request.files.getlist("images") if f and f.filename][:20]
        if not files:
            flash("Choisissez au moins une image.", "error")
            return redirect(url_for("admin.posters"))
        mode, force = request.form.get("mode", "draft"), request.form.get("force") == "1"
        when = (request.form.get("when") or "").replace("T", " ")
        try:
            gap = max(1, int(request.form.get("gap_hours") or 24))
        except ValueError:
            gap = 24
        start = datetime.strptime(when[:16], "%Y-%m-%d %H:%M") if when else datetime.utcnow()
        ok = bad = 0
        for i, f in enumerate(files):
            try:
                pid = fb_posters.create(f.read(), request.form.get("headline", ""), request.form.get("tagline", ""), request.form.get("caption", ""), request.form.get("dest", ""),
                                        request.form.get("template", "rose"), g.user["id"])
                if mode == "now":
                    r = fb_posters.publish(pid, force=force, user_id=g.user["id"])
                    flash(f"Poster #{pid} : {_poster_msg(r)}", "ok" if r["status"] == "published" else "error")
                elif mode == "schedule":
                    ex("UPDATE fb_posters SET status='scheduled', scheduled_at=? WHERE id=?", ((start + timedelta(hours=gap * i)).strftime("%Y-%m-%d %H:%M:00"), pid))
                ok += 1
            except ValueError as e:
                bad += 1
                flash(str(e), "error")
        if ok and mode != "now":
            flash(f"{ok} poster(s) créé(s)" + (" et programmé(s)." if mode == "schedule" else " (brouillons à vérifier)."), "ok")
        return redirect(url_for("admin.posters"))
    rows = q("SELECT * FROM fb_posters ORDER BY id DESC LIMIT 60")
    clicks = {r["url"]: r["clicks"] for r in q("SELECT url, clicks FROM short_links")}
    return render_template("admin/posters.html", rows=rows, clicks=clicks, today=fb_posters.today_count(), cap=setting_int("posters.max_per_day", 3), tpls=list(fb_posters.TEMPLATES),
                           configured=publiax.configured(), base=current_app.config["BASE_URL"])


def _poster_msg(r):
    return {"published": "accepté par Publiax (HTTP %s) — à vérifier sur Facebook." % r["http"], "uncertain": "réponse incertaine de Publiax (HTTP %s) : la publication est peut-être partie, vérifiez sur Facebook AVANT de republier." % r["http"],
            "failed": "refusé par Publiax (HTTP %s) : %s" % (r["http"], (r["detail"] or "")[:120]), "draft": "Publiax non configuré (Admin › Intégrations)."}[r["status"]]


@bp.route("/posters/<int:pid>/<act>", methods=["POST"])
@needs("*")
def poster_act(pid, act):
    from ..services import fb_posters
    p = q1("SELECT * FROM fb_posters WHERE id=?", (pid,)) or abort(404)
    if act == "publish":
        try:
            r = fb_posters.publish(pid, force=request.form.get("force") == "1", user_id=g.user["id"])
            flash(f"Poster #{pid} : {_poster_msg(r)}", "ok" if r["status"] == "published" else "error")
        except ValueError as e:
            flash(str(e), "error")
    elif act == "cancel":
        ex("UPDATE fb_posters SET status='draft', scheduled_at=NULL WHERE id=? AND status='scheduled'", (pid,))
    elif act == "mark_published":
        ex("UPDATE fb_posters SET status='published' WHERE id=?", (pid,))
    elif act == "delete":
        ex("DELETE FROM fb_posters WHERE id=?", (pid,))
    audit(g.user["id"], f"poster.{act}", pid)
    return redirect(url_for("admin.posters"))


@bp.route("/audit")
@needs("*")
def audit_log():
    rows = q("SELECT a.*, u.display_name FROM audit_log a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 300")
    return render_template("admin/audit.html", rows=rows)


@bp.route("/system")
@needs("*")
def system():
    cfg = current_app.config
    checks = [("SECRET_KEY défini", cfg["SECRET_KEY"] != "dev-insecure-change-me"), ("HTTPS (BASE_URL)", cfg["BASE_URL"].startswith("https")), ("SMTP configuré", bool(cfg["SMTP_HOST"] or setting("smtp.host"))),
              ("OpenRouter configuré", bool(setting("ai.openrouter_key") or cfg["OPENROUTER_API_KEY"])), ("SaaSPay configuré", bool(setting("saaspay.base_url") and setting("saaspay.api_key"))),
              ("Google OAuth", bool(cfg["GOOGLE_CLIENT_ID"] or setting("google.client_id"))), ("Facebook OAuth", bool(cfg["FACEBOOK_APP_ID"])), ("Push VAPID", bool(cfg["VAPID_PRIVATE_KEY"])),
              ("Publiax configuré", bool(setting("publiax.api_url") and setting("publiax.api_key"))), ("Echo OTP désactivé (prod)", not cfg["OTP_ECHO"]), ("Paiements réels activés", payments.live_allowed())]
    backups = sorted(os.listdir(_backup_dir()), reverse=True)[:15]
    return render_template("admin/system.html", checks=checks, errors=q("SELECT * FROM error_log ORDER BY id DESC LIMIT 30"), outbox=q("SELECT * FROM outbox ORDER BY id DESC LIMIT 30"), backups=backups)


def _backup_dir():
    d = os.path.join(os.path.dirname(current_app.config["DATABASE"]), "backups")
    os.makedirs(d, exist_ok=True)
    return d


def make_backup():
    ext = "sql" if is_mysql() else "sqlite3"
    name = f"afrodate-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.{ext}"
    dst = os.path.join(_backup_dir(), name)
    if is_mysql():
        _dump_mysql(dst)
    else:
        src = sqlite3.connect(current_app.config["DATABASE"])
        out = sqlite3.connect(dst)
        src.backup(out)
        out.close()
        src.close()
    for old in sorted(os.listdir(_backup_dir()))[:-14]:
        os.remove(os.path.join(_backup_dir(), old))
    return dst


def _dump_mysql(dst):
    """Sauvegarde logique (INSERT) sans dépendre de mysqldump, restaurable avec : mysql base < fichier.sql"""
    db = get_db()
    with open(dst, "w", encoding="utf8") as f:
        f.write("SET FOREIGN_KEY_CHECKS=0;\nSET NAMES utf8mb4;\n")
        for t in [r[0] for r in db.execute("SHOW TABLES").fetchall()]:
            create = db.execute(f"SHOW CREATE TABLE `{t}`").fetchone()[1]
            f.write(f"DROP TABLE IF EXISTS `{t}`;\n{create};\n")
            cur = db.execute(f"SELECT * FROM `{t}`")
            while True:
                rows = cur._c.fetchmany(500)
                if not rows:
                    break
                cols = ",".join(f"`{c}`" for c in rows[0].keys())
                vals = []
                for r in rows:
                    vals.append("(" + ",".join(_sqlval(db, v) for v in r.values()) + ")")
                f.write(f"INSERT INTO `{t}`({cols}) VALUES\n" + ",\n".join(vals) + ";\n")
        f.write("SET FOREIGN_KEY_CHECKS=1;\n")


def _sqlval(db, v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, bytes):
        return "0x" + v.hex()
    return db.conn.escape(str(v))


@bp.route("/backup", methods=["POST"])
@needs("*")
def backup():
    p = make_backup()
    audit(g.user["id"], "backup.create", os.path.basename(p))
    flash("Sauvegarde créée : " + os.path.basename(p), "ok")
    return redirect(url_for("admin.system"))


@bp.route("/backup/<name>")
@needs("*")
def backup_dl(name):
    if "/" in name or ".." in name:
        abort(404)
    audit(g.user["id"], "backup.download", name)
    return send_file(os.path.join(_backup_dir(), name), as_attachment=True)


@bp.route("/jobs", methods=["POST"])
@needs("*")
def jobs():
    flash(run_jobs(), "ok")
    return redirect(url_for("admin.system"))


def run_jobs():
    out = []
    wallet.release_due()
    out.append("AfroCash libéré")
    try:
        from ..services import digest as _dg
        k = _dg.run()
        if k:
            out.append(f"{k} relance(s) envoyée(s)")
    except Exception as e:  # noqa
        out.append(f"relances : {str(e)[:80]}")
    days = setting_int("verif.retention_days", 7)
    n = 0
    for v in q("SELECT id FROM verifications WHERE status!='pending' AND purged=0 AND decided_at<?", (now(delta_days=-days),)):
        purge_verification(v["id"])
        n += 1
    out.append(f"{n} dossier(s) de vérification purgé(s)")
    ex("DELETE FROM posts WHERE kind='story' AND expires_at<?", (now(),))
    ex("DELETE FROM otp_codes WHERE expires_at<?", (now(delta_days=-1),))
    ex("DELETE FROM tokens WHERE expires_at<?", (now(delta_days=-7),))
    ex("DELETE FROM rate WHERE window_start<?", (int(datetime.utcnow().timestamp()) - 86400,))
    ex("UPDATE users SET premium_tier=NULL WHERE premium_until IS NOT NULL AND premium_until<?", (now(),))
    for a in q("SELECT * FROM announcements WHERE status='scheduled' AND scheduled_at<=?", (now(),)):
        ex("UPDATE announcements SET status='published', published_at=? WHERE id=?", (now(), a["id"]))
        publish_announcement(a["id"])
    try:
        from ..services import metaads
        k = metaads.flush()
        if k:
            out.append(f"{k} inscription(s) transmise(s) à Meta")
    except Exception as e:  # noqa
        out.append(f"Meta : {str(e)[:80]}")
    ex("DELETE FROM funnel_events WHERE created_at<?", (now(delta_days=-400),))
    try:
        from ..services import blog_share
        r = blog_share.run_daily()
        if r:
            out.append(f"article de blog Facebook : {r['status']} ({r['slug']})")
    except Exception as e:  # noqa
        out.append(f"blog FB : {str(e)[:80]}")
    try:
        from ..services import fb_posters
        k = fb_posters.run_scheduled()
        if k:
            out.append(f"{k} poster(s) Facebook publié(s)")
    except Exception as e:  # noqa
        out.append(f"posters : {str(e)[:80]}")
    try:
        from ..services import visits as _vs
        k = _vs.notify_new_visitors()
        if k:
            out.append(f"{k} notification(s) de visites")
    except Exception as e:  # noqa
        out.append(f"visites : {str(e)[:80]}")
    ex("UPDATE campaigns SET status='expired', active=0 WHERE ends_at<? AND ends_at!='' AND status='approved' AND owner_type='merchant'", (now(),))
    out.append("nettoyage terminé")
    # sauvegarde automatique quotidienne (la restauration est décrite et testée : docs/DEPLOY.md, tests/test_ops.py)
    try:
        last = sorted(os.listdir(_backup_dir()))[-1:]
        stale = not last or (datetime.utcnow() - datetime.utcfromtimestamp(os.path.getmtime(os.path.join(_backup_dir(), last[0])))).total_seconds() > 86400
        if stale and setting("backup.auto", "1") == "1":
            make_backup()
            out.append("sauvegarde créée")
    except OSError as e:
        out.append(f"sauvegarde impossible : {e}")
    # alertes admin : erreurs récentes, retraits en attente
    errs = val("SELECT COUNT(*) FROM error_log WHERE created_at>?", (now(delta_hours=-1),))
    if errs >= setting_int("alert.errors_per_hour", 20):
        for ad in q("SELECT id FROM users WHERE role='admin' AND status='active'"):
            notify.send(ad["id"], "security", f"{errs} erreurs serveur dans la dernière heure", "/admin/system")
        out.append("alerte erreurs envoyée")
    return "; ".join(out)


@bp.route("/broadcast", methods=["GET", "POST"])
@needs("*")
def broadcast():
    """Newsletter / annonce : notification interne (+ e-mail si l'option est cochée) aux membres actifs, filtrables par pays."""
    if request.method == "POST":
        subj, body = (request.form.get("subject") or "").strip()[:120], (request.form.get("body") or "").strip()[:2000]
        if not subj or not body:
            flash("Objet et message requis.", "error")
            return redirect(url_for("admin.broadcast"))
        sql, a = "SELECT id, email, email_verified, lang FROM users WHERE status='active' AND newsletter=1 AND role='user' AND COALESCE(is_synthetic,0)=0", []
        if request.form.get("country"):
            sql += " AND country_res=?"
            a.append(request.form["country"])
        n = 0
        for u in q(sql, a):
            ex("INSERT INTO notifications(user_id,kind,title,body,link,created_at) VALUES(?,?,?,?,?,?)", (u["id"], "announce", subj, body, "/notifications", now()))
            if request.form.get("email") and u["email"] and u["email_verified"]:
                from ..services import newsletter as _nl
                _nl.email_user(u, subj, body)
            n += 1
        audit(g.user["id"], "broadcast", f"{n} destinataires", subj)
        flash(f"Message diffusé à {n} membre(s) (ceux qui ont accepté les actualités).", "ok")
        return redirect(url_for("admin.broadcast"))
    return render_template("admin/broadcast.html", countries=q("SELECT DISTINCT country_res c FROM users WHERE country_res IS NOT NULL ORDER BY c"))


@bp.route("/campaigns/<int:cid>/<act>", methods=["POST"])
@needs("*")
def campaign_decide(cid, act):
    ex("UPDATE campaigns SET status=?, active=? WHERE id=?", ("approved" if act == "approve" else "rejected", 1 if act == "approve" else 0, cid))
    audit(g.user["id"], f"campaign.{act}", cid)
    return redirect(url_for("admin.model_list", name="campaigns"))


@bp.route("/campaigns-stats")
@needs("*")
def campaigns_stats():
    st = ad_stats()
    return render_template("admin/campaigns_stats.html", rows=[(c, st.get(c["id"], {"imp": 0, "click": 0, "ctr": 0, "signup": 0, "shop": 0, "sale": 0, "value": 0})) for c in q("SELECT * FROM campaigns ORDER BY id")])


@bp.route("/payments/test/<provider>", methods=["POST"])
@needs("*")
def payment_test(provider):
    """Teste la connexion au prestataire avec les clés enregistrées (aucun paiement, aucun débit)."""
    if provider not in payments.CARD_PROVIDERS + ("saaspay",):
        abort(404)
    try:
        msg = payments.PROVIDERS[provider].test_connection()
        flash(msg, "ok")
    except payments.PaymentError as e:
        flash(str(e), "error")
    audit(g.user["id"], "payments.test", provider)
    return redirect(url_for("admin.settings_page"))
