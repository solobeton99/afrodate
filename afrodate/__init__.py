import json
import json
import os
import secrets
from urllib.parse import urlparse

import click
from flask import Flask, flash, g, render_template, request, session, redirect, url_for
from markupsafe import Markup

from . import db as dbm


def _asset_version():
    """Empreinte du contenu de /static (css + js) : elle ne change que si un fichier change.
    Avant, elle valait l'heure de démarrage de chaque processus : les visiteurs retéléchargeaient tout à chaque redémarrage."""
    import hashlib
    h = hashlib.sha256()
    root = os.path.join(os.path.dirname(__file__), "static")
    for sub in ("css", "js"):
        for f in sorted(os.listdir(os.path.join(root, sub))):
            with open(os.path.join(root, sub, f), "rb") as fh:
                h.update(f.encode() + fh.read())
    return h.hexdigest()[:10]


_ASSET_V = _asset_version()
from .db import get_db, q, q1, ex, now, setting, flag, close_db, init_db
from .i18n import _, best_lang, CODES, RTL, LANGS, fmt_num
from .security import check_csrf, client_ip, csrf_token, has_perm, sha

_schema_ready = set()


def _load_dotenv(path):
    """Charge .env (CLE=valeur) sans dépendance ; les variables déjà définies par l'hébergeur restent prioritaires."""
    try:
        for line in open(path, encoding="utf8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                os.environ.setdefault(k.strip(), v)
    except OSError:
        pass


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _load_dotenv(os.path.join(root, ".env"))
    inst = os.path.join(root, "instance")
    os.makedirs(inst, exist_ok=True)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or "dev-insecure-change-me",
        DATABASE=os.environ.get("DATABASE") or os.path.join(inst, "afrodate.sqlite3"),
        UPLOAD_DIR=os.environ.get("UPLOAD_DIR") or os.path.join(inst, "uploads"),
        BASE_URL=os.environ.get("BASE_URL", "http://localhost:5000").rstrip("/"),
        OTP_ECHO=os.environ.get("OTP_ECHO", "0") == "1",
        DEV_LOGIN_KEY=os.environ.get("DEV_LOGIN_KEY", "") if len(os.environ.get("DEV_LOGIN_KEY", "")) >= 24 else "",
        DEV_LOGIN_ADMIN=os.environ.get("DEV_LOGIN_ADMIN", "0"),
        SMTP_HOST=os.environ.get("SMTP_HOST", ""), SMTP_PORT=int(os.environ.get("SMTP_PORT", "587") or 587),
        SMTP_USER=os.environ.get("SMTP_USER", ""), SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD", ""),
        SMTP_FROM=os.environ.get("SMTP_FROM", "AfroDate <no-reply@afrodate.org>"),
        GOOGLE_CLIENT_ID=os.environ.get("GOOGLE_CLIENT_ID", ""), GOOGLE_CLIENT_SECRET=os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        FACEBOOK_APP_ID=os.environ.get("FACEBOOK_APP_ID", ""), FACEBOOK_APP_SECRET=os.environ.get("FACEBOOK_APP_SECRET", ""),
        OPENROUTER_API_KEY=os.environ.get("OPENROUTER_API_KEY", ""), SMS_PROVIDER=os.environ.get("SMS_PROVIDER", "log"),
        VAPID_PUBLIC_KEY=os.environ.get("VAPID_PUBLIC_KEY", ""), VAPID_PRIVATE_KEY=os.environ.get("VAPID_PRIVATE_KEY", ""),
        FACE_PROVIDER=os.environ.get("FACE_PROVIDER", "manual"),
        APP_ENV=os.environ.get("APP_ENV", ""), SIMLAB_ENABLED=os.environ.get("SIMLAB_ENABLED", "0") == "1", SIMLAB_KEY=os.environ.get("SIMLAB_KEY", ""),
        MAX_CONTENT_LENGTH=12 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30,
    )
    from .dbmysql import settings_from_env
    app.config["MYSQL"] = settings_from_env(os.environ)
    if test_config:
        app.config.update(test_config)
    app.config["SESSION_COOKIE_SECURE"] = app.config["BASE_URL"].startswith("https")
    if app.config["SECRET_KEY"] == "dev-insecure-change-me" and app.config["BASE_URL"].startswith("https"):
        raise RuntimeError("SECRET_KEY doit être défini en production.")
    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    app.teardown_appcontext(close_db)

    from .blueprints import register_all
    from .simlab.guard import startup_check
    startup_check(app)
    register_all(app)
    _hooks(app)
    _cli(app)
    return app


def ensure_schema(app):
    key = app.config["DATABASE"]
    if key in _schema_ready:
        return
    init_db()
    from .seed import seed_reference, seed_social
    seed_reference()
    seed_social()
    _schema_ready.add(key)


def _device(ua):
    ua = ua or ""
    return "mobile" if ("Mobi" in ua or "Android" in ua) else "desktop"


def _browser(ua):
    from .services.funnel import browser_of
    return browser_of(ua)


IMP_BLOCKED = {"me.delete_account", "me.settings", "shop.withdraw", "shop.payout_account", "shop.buy", "shop.sandbox_pay"}


def _hooks(app):
    @app.before_request
    def _before():
        ensure_schema(app)
        g.user = None
        sid = session.get("sid")
        if sid:
            s = q1("SELECT * FROM user_sessions WHERE token=? AND revoked=0", (sid,))
            if s:
                u = q1("SELECT * FROM users WHERE id=?", (s["user_id"],))
                if u and u["status"] != "deleted":
                    g.user = u
                    if (s["last_seen"] or "") < now(delta_minutes=-1):
                        ex("UPDATE user_sessions SET last_seen=? WHERE token=?", (now(), sid))
                        ex("UPDATE users SET last_seen=? WHERE id=?", (now(), u["id"]))
            if not g.user:
                session.pop("sid", None)
        if request.args.get("lang") in CODES:
            session["lang"] = request.args["lang"]
            if g.user and g.user["lang"] != request.args["lang"]:
                ex("UPDATE users SET lang=? WHERE id=?", (request.args["lang"], g.user["id"]))
        g.lang = best_lang()
        g.dir = "rtl" if g.lang in RTL else "ltr"
        check_csrf()
        if session.get("imp_admin") and request.method == "POST":
            ep = request.endpoint or ""
            if ep in IMP_BLOCKED or (ep.startswith("auth.") and ep not in ("auth.impersonate_stop", "auth.logout")):
                flash("Action bloquée en mode « connecté comme ». Quittez ce compte d'abord.", "error")
                return redirect(request.referrer or "/me")
        if g.user and g.user["status"] == "suspended" and request.endpoint not in ("auth.appeal", "auth.logout", "static", "public.page", None) \
                and not (request.endpoint or "").startswith("media"):
            return redirect(url_for("auth.appeal"))

    @app.after_request
    def _after(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(self), geolocation=()")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
                                "script-src 'self'; connect-src 'self'; frame-src https://www.youtube-nocookie.com https://www.youtube.com https://player.twitch.tv https://www.facebook.com; frame-ancestors 'self'; form-action 'self'; base-uri 'self'")
        from .services import metaads as _ma
        if not (g.get("user") and not g.get("fbq_event")) and resp.mimetype == "text/html" and _ma.pixel_id():
            resp.headers["Content-Security-Policy"] = resp.headers["Content-Security-Policy"].replace("script-src 'self'", "script-src 'self' https://connect.facebook.net") \
                .replace("connect-src 'self'", "connect-src 'self' https://www.facebook.com https://connect.facebook.net")
        if resp.mimetype == "text/html" and (g.get("user") or request.path.startswith(("/register", "/login", "/onboarding", "/forgot", "/reset", "/auth/", "/me"))):
            resp.headers["Cache-Control"] = "private, no-store"  # inscription, connexion et espace membre : jamais une copie périmée ni partagée
        elif request.path.startswith("/static/") and request.args.get("v") and resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        try:
            p = request.path
            prefetch = "prefetch" in (request.headers.get("Sec-Purpose") or request.headers.get("Purpose") or "").lower()
            if request.method == "GET" and p != "/offline" and not prefetch and resp.status_code == 200 and resp.mimetype == "text/html" \
                    and not p.startswith(("/static", "/media", "/api", "/admin", "/poll", "/webhooks", "/ad/", "/sw.js")) and "/poll" not in p:
                vid = request.cookies.get("vid")
                new = False
                if not vid:
                    vid, new = secrets.token_hex(8), True
                    g.new_vid = vid
                from .services import webstats as _ws
                ref = _ws.host_of(request.referrer)
                src = request.args.get("utm_source") or (ref if ref and ref not in request.host else "direct")
                ua = request.headers.get("User-Agent", "")
                country = _ws.country_of(request.headers, client_ip())
                if not _is_bot(ua):
                    ex("INSERT INTO pageviews(path,vid,user_id,country,device,browser,source,utm,created_at,lang,os,ref_url,utmm) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (p[:200], vid, g.user["id"] if g.user else None, country, _device(ua), _browser(ua), src[:80], request.args.get("utm_campaign"), now(),
                        _ws.lang_of(request.headers.get("Accept-Language")), _ws.os_of(ua), None if src == "direct" else _ws.ref_url_of(request.referrer), (request.args.get("utm_medium") or "")[:30] or None))
                from .services import funnel as _fn
                _fn.attribution()
                if not g.user and p in ("/", "/register"):
                    _fn.record("homepage_view" if p == "/" else "register_page_view", vid=vid)
                if new:
                    resp.set_cookie("vid", vid, max_age=60 * 60 * 24 * 365, httponly=True, samesite="Lax", secure=app.config["SESSION_COOKIE_SECURE"])
        except Exception:
            pass
        return resp

    @app.errorhandler(404)
    def _404(e):
        return render_template("error.html", code=404, msg=_("Page introuvable.")), 404

    @app.errorhandler(403)
    def _403(e):
        return render_template("error.html", code=403, msg=_("Accès refusé.")), 403

    @app.errorhandler(429)
    def _429(e):
        return render_template("error.html", code=429, msg=_("Trop de tentatives. Réessayez dans quelques minutes.")), 429

    @app.errorhandler(400)
    def _400(e):
        return render_template("error.html", code=400, msg=getattr(e, "description", "Requête invalide")), 400

    @app.errorhandler(500)
    def _500(e):
        try:
            ex("INSERT INTO error_log(path,error,created_at) VALUES(?,?,?)", (request.path, repr(getattr(e, "original_exception", e))[:500], now()))
        except Exception:
            pass
        return render_template("error.html", code=500, msg=_("Erreur interne. Elle a été enregistrée.")), 500

    @app.context_processor
    def _ctx():
        unread_msg = unread_notif = nav_matches = 0
        if g.get("user"):
            unread_msg = q1("SELECT COUNT(*) c FROM messages WHERE recipient_id=? AND read_at IS NULL AND deleted_all=0", (g.user["id"],))["c"]
            nav_matches = q1("SELECT COUNT(*) c FROM likes a JOIN likes b ON a.from_id=b.to_id AND a.to_id=b.from_id WHERE a.from_id=?", (g.user["id"],))["c"]
            unread_notif = q1("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND `read`=0", (g.user["id"],))["c"]
        from .services.core import COMMUNITIES, COMMUNITY_LABEL
        return dict(COMMUNITIES=COMMUNITIES, COMMUNITY_LABEL=COMMUNITY_LABEL, _=_, t=_, csrf_token=csrf_token, cash_money=cash_money, cash_eur=cash_eur, pay_logo=__import__('afrodate.services.payments', fromlist=['x']).pay_logo, lang=g.get("lang", "fr"), dir=g.get("dir", "ltr"), LANGS=LANGS,
                    me=g.get("user"), ads_pixel=_ads_pixel, inapp=_inapp(), on_phone=bool(__import__("re").search(r"mobi|android|iphone|ipad", (request.headers.get("User-Agent") or "").lower())), asset_v=_ASSET_V, is_vip=bool(g.get("user") and g.user["premium_tier"] and g.user["premium_until"] and g.user["premium_until"] > now()), unread_msg=unread_msg, nav_matches=nav_matches, unread_notif=unread_notif, setting=setting, flag=flag,
                    has_perm=has_perm, ad_slot=_ad_slot, money=money, age_of=_age, fmt=fmt_num, site_name=setting("site.name", "AfroDate"),
                    base_url=app.config["BASE_URL"], completion=_completion, badges_of=_badges_of, qs_with=_qs_with, online=_online, boosted=_boosted, ustyle=_ustyle,
                    zodiac=_zodiac, flag_of=lambda c: __import__('afrodate.services.webstats', fromlist=['x']).flag(c), countries=lambda: q("SELECT * FROM countries WHERE active=1 ORDER BY name"), country_name=_country_name, OTP_ECHO=app.config["OTP_ECHO"])

    @app.template_global("goals_of")
    def _goals_of(u):
        from .services import goals as goals_svc
        return goals_svc.of(u)

    @app.template_global("goal_list")
    def _goal_list():
        from .services.goals import GOALS
        return GOALS

    @app.template_global("goal_keys")
    def _goal_keys(u):
        from .services import goals as goals_svc
        return goals_svc.keys_of(u)

    @app.template_global("profile_preview")
    def _profile_preview(u):
        from .services import profile_share
        return profile_share.profile_text(u)

    @app.template_filter("dt")
    def _dt(s):
        return (s or "")[:16].replace("T", " ")

    @app.template_filter("short")
    def _short_filter(url):
        from .services import shortlinks
        try:
            return shortlinks.shorten(url)
        except Exception:  # noqa
            return url

    @app.template_filter("nocontact")
    def _nocontact(s):
        from .services.profile_share import public_text
        return public_text(s)

    @app.template_filter("nl2br")
    def _nl2br(s):
        from markupsafe import escape
        return Markup("<br>".join(str(escape(s or "")).split("\n")))

    @app.template_filter("fromjson")
    def _fromjson(s):
        try:
            v = json.loads(s or "{}")
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}

    @app.template_filter("csvlist")
    def _csvlist(s):
        return [x.strip() for x in (s or "").split(",") if x.strip()]


def _inapp():
    from .services.funnel import inapp_of
    return inapp_of(request.headers.get("User-Agent"))


def _ads_pixel():
    """Contexte du Pixel Facebook pour la page en cours : None si non configuré ou dans l'espace membre."""
    from .services import metaads
    pid = metaads.pixel_id()
    ev = g.get("fbq_event")
    if not pid or (g.get("user") and not ev):
        return None
    return dict(id=pid, consent=metaads.consent(), event=ev)


def _zodiac(bd):
    from .services.astro import zodiac
    return zodiac(bd)


def _is_bot(ua):
    ua = (ua or "").lower()
    return any(b in ua for b in ("bot", "spider", "crawl", "slurp", "facebookexternalhit")) or not ua


def _age(b):
    from .services.core import age_of
    return age_of(b)


def _completion(u):
    from .services.core import completion
    return completion(u)


def _badges_of(uid):
    from .services.core import user_badges
    return user_badges(uid)


def _qs_with(**kw):
    from urllib.parse import urlencode
    from flask import request as _r
    d = _r.args.to_dict()
    d.update(kw)
    return urlencode(d)


def _ustyle(u):
    from .services.core import user_style
    return user_style(u)


def _online(u):
    from .services.core import is_online
    return is_online(u)


def _boosted(u):
    from .services.core import is_boosted
    return is_boosted(u)


def _country_name(code):
    r = q1("SELECT name FROM countries WHERE code=?", (code,)) if code else None
    return r["name"] if r else (code or "")


def money(xaf, cur=None):
    """Affiche un montant stocké en FCFA dans la devise demandée (taux indicatifs modifiables en admin)."""
    cur = cur or (g.user and q1("SELECT currency FROM countries WHERE code=?", (g.user["country_res"],)) and
                  q1("SELECT currency FROM countries WHERE code=?", (g.user["country_res"],))["currency"]) or "XAF"
    r = q1("SELECT symbol, per_xaf, decimals FROM currencies WHERE code=?", (cur,))
    if not r:
        return f"{fmt_num(xaf)} FCFA"
    v = xaf * r["per_xaf"]
    s = fmt_num(v) if r["decimals"] == 0 else f"{v:,.{r['decimals']}f}"
    return f"{s} {r['symbol']}"


def _eur_rate():
    try:
        return float(setting("fx.eur_xaf", "655")) or 655.0
    except ValueError:
        return 655.0


def cash_eur(xaf):
    return ("%.2f €" % ((xaf or 0) / _eur_rate())).replace(".", ",")


def cash_money(xaf):
    """AfroCash : FCFA + équivalent en euros (1 € = 655 FCFA, réglable : fx.eur_xaf)."""
    return f"{fmt_num(xaf or 0)} FCFA ≈ {cash_eur(xaf)}"


def _ad_slot(placement):
    """Rend un emplacement publicitaire (jamais sur la homepage). Enregistre l'impression."""
    from .services.core import pick_ad, ad_click_url
    if placement == "home":
        return ""
    seen = session.get("ad_seen", {})
    country = g.user["country_res"] if g.get("user") else request.headers.get("CF-IPCountry")
    c = pick_ad(placement, country, g.get("lang"), seen)
    if not c:
        return ""
    cid = secrets.token_hex(6)
    ex("INSERT INTO ad_events(campaign_id,kind,placement,country,click_id,created_at) VALUES(?,?,?,?,?,?)", (c["id"], "imp", placement, country, cid, now()))
    seen[str(c["id"])] = seen.get(str(c["id"]), 0) + 1
    session["ad_seen"] = seen
    return Markup(render_template("partials/ad.html", c=c, href=ad_click_url(c, placement, cid)))


def _cli(app):
    from .simlab.cli import register as _simlab_cli
    _simlab_cli(app)

    @app.cli.command("db-check")
    def db_check():
        """Affiche le moteur utilisé et vérifie la connexion."""
        from .db import q, is_mysql
        with app.app_context():
            n = len(q("SHOW TABLES")) if is_mysql() else len(q("SELECT name FROM sqlite_master WHERE type='table'"))
            click.echo(f"Moteur : {'MySQL/MariaDB' if is_mysql() else 'SQLite'} — {n} tables")

    @app.cli.command("init-db")
    def _init():
        ensure_schema(app)
        click.echo("Base initialisée.")

    @app.cli.command("create-admin")
    @click.argument("email")
    @click.argument("password")
    def _admin(email, password):
        from werkzeug.security import generate_password_hash
        ensure_schema(app)
        if q1("SELECT 1 FROM users WHERE email=?", (email.lower(),)):
            ex("UPDATE users SET role='admin' WHERE email=?", (email.lower(),))
        else:
            ex("INSERT INTO users(email,password_hash,display_name,role,email_verified,terms_at,referral_code,created_at,lang) VALUES(?,?,?,?,1,?,?,?,'fr')",
               (email.lower(), generate_password_hash(password), "Admin", "admin", now(), secrets.token_hex(4), now()))
        click.echo("Admin prêt.")

    @app.cli.command("create-demo")
    def _demo():
        """Crée le compte utilisateur de démo et l'admin de démo (utilisés par /dev-login/<user|admin>?key=...)."""
        from .blueprints.auth import ensure_demo_accounts
        ensure_schema(app)
        ensure_demo_accounts()
        click.echo("Comptes de démo prêts : demo@afrodate.org (user) et demo-admin@afrodate.org (admin).")

    @app.cli.command("assign-goals")
    @click.option("--force", is_flag=True, help="Refaire aussi pour les profils factices qui ont déjà des objectifs.")
    def _assign_goals(force):
        """Coche 1 à 3 objectifs au hasard sur les profils FACTICES (démo + simulation) sans objectifs. Ne touche jamais les vrais membres."""
        import random
        ensure_schema(app)
        from .db import q as _q
        from .services import goals as goals_svc
        rows = _q("SELECT id, goals FROM users WHERE (email LIKE '%@demo.afrodate.org' OR COALESCE(is_synthetic,0)=1) AND status!='deleted'")
        n = 0
        for r in rows:
            if (r["goals"] or "").strip(",") and not force:
                continue
            goals_svc.save(r["id"], random.sample(goals_svc.KEYS, random.randint(1, 3)))
            n += 1
        click.echo(f"{n} profils factices mis à jour (1 à 3 objectifs chacun).")

    @app.cli.command("purge-demo")
    def _purge():
        """Supprime tous les comptes de démo (femme, homme, admin, 10 profils factices). À lancer avant la mise en ligne."""
        from .blueprints.auth import purge_demo_accounts
        ensure_schema(app)
        click.echo(f"{purge_demo_accounts()} comptes de démo supprimés.")

    @app.cli.command("jobs")
    def _jobs():
        """À planifier (cron) toutes les 10 min : libération AfroCash, purge vérifications, stories, publications programmées."""
        ensure_schema(app)
        from .blueprints.admin import run_jobs
        click.echo(run_jobs())
