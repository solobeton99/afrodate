import re
import json

from flask import Blueprint, Response, abort, g, jsonify, redirect, render_template, request, send_from_directory, url_for, current_app

from ..db import consent_log, ex, now, q, q1, setting, val
from ..i18n import CODES
from ..security import client_ip, rate_limit
from ..services.core import with_utm

bp = Blueprint("public", __name__)


@bp.route("/")
def home():
    from ..services import webstats
    here = webstats.country_of(request.headers, client_ip())
    quotes = q("""SELECT t.body, t.partner_name, t.since, u.display_name FROM testimonials t JOIN users u ON u.id=t.user_id
                  WHERE t.status='approved' AND COALESCE(u.is_synthetic,0)=0 AND COALESCE(u.email,'') NOT LIKE '%@demo.afrodate.org' ORDER BY t.id DESC LIMIT 3""")
    return render_template("home.html", members=public_members(6, here), quotes=quotes)


def public_members(n, country=None):
    """Vrais membres seulement, avec leur accord : profil public activé, photo approuvée par un modérateur. Les comptes de démonstration, de simulation
    et ceux créés par l'administrateur (sans accord personnel) sont exclus. Le pays du visiteur passe d'abord, puis les profils vérifiés."""
    return q("""SELECT u.* FROM users u WHERE u.public_profile=1 AND u.status='active' AND u.invisible=0 AND u.role='user' AND u.main_photo IS NOT NULL AND u.main_photo!=''
                AND u.birthdate IS NOT NULL AND COALESCE(u.is_synthetic,0)=0 AND COALESCE(u.email,'') NOT LIKE '%@demo.afrodate.org'
                AND (u.fb_optin=1 OR NOT EXISTS(SELECT 1 FROM audit_log a WHERE a.action='user.create_assisted' AND a.target=CAST(u.id AS CHAR)))
                ORDER BY CASE WHEN u.country_res=? THEN 0 ELSE 1 END, (u.photo_verified+u.identity_verified+u.phone_verified) DESC, u.id DESC LIMIT ?""", (country or "", n))


@bp.route("/apercu")
def preview():
    """Aperçu limité avant inscription : prénom, âge, ville, photo. Aimer ou écrire demande un compte gratuit."""
    if g.user:
        return redirect(url_for("discover.index"))
    from ..services import webstats
    resp = Response(render_template("preview.html", members=public_members(24, webstats.country_of(request.headers, client_ip()))))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


@bp.route("/t/e", methods=["POST"])
def track():
    """Trois évènements venant du navigateur (bouton touché, formulaire commencé, vraie coupure). Le nom seul est accepté : aucune donnée saisie."""
    from ..services import funnel
    o = request.headers.get("Origin")
    if o and o.split("//")[-1] != request.host:
        abort(403)
    ev = (request.form.get("e") or "")[:40]
    if ev not in funnel.CLIENT_EVENTS or not rate_limit(f"te:{request.cookies.get('vid') or client_ip()}", 60, 3600):
        return "", 204
    funnel.record(ev, detail=re.sub(r"[^a-z_]", "", (request.form.get("d") or "").lower())[:20] or None)
    return "", 204


@bp.route("/unsubscribe/<token>", methods=["GET", "POST"])
def unsubscribe(token):
    """Désinscription de la newsletter : le jeton signé fait office d'authentification (POST = un clic depuis le client mail)."""
    from ..services import newsletter
    uid = newsletter.unsub_uid(token)
    if not uid or not q1("SELECT id FROM users WHERE id=?", (uid,)):
        abort(404)
    if request.method == "POST":
        ex("UPDATE users SET newsletter=0 WHERE id=?", (uid,))
        consent_log(uid, "marketing", False, "lien e-mail")
        return render_template("unsubscribe.html", done=True, token=token)
    return render_template("unsubscribe.html", done=False, token=token)


@bp.route("/page/<slug>")
def page(slug):
    p = q1("SELECT * FROM pages WHERE slug=? AND lang=?", (slug, g.lang)) or q1("SELECT * FROM pages WHERE slug=? AND lang='fr'", (slug,))
    if not p:
        abort(404)
    return render_template("page.html", p=p)


@bp.route("/how")
def how():
    return redirect(url_for("public.page", slug="how"))


BLOG_PER_PAGE = 25


def _blog_img(p):
    """Image unique par article (<slug>.webp) si elle existe, sinon image du champ, sinon thème."""
    import os
    from flask import current_app
    from ..services import blogfmt
    slug = p["slug"]
    if re.fullmatch(r"[a-z0-9-]+", slug or "") and os.path.isfile(os.path.join(current_app.static_folder, "img", "blog", slug + ".webp")):
        return f"/static/img/blog/{slug}.webp"
    if "image" in p.keys() and p["image"]:
        return p["image"]
    return f"/static/img/blog/{blogfmt.theme_for(slug, p['title'])}.webp"


def _dedup_slug(rows, lang):
    """Un seul article par slug (langue demandée prioritaire), compatible SQLite et MariaDB."""
    best = {}
    for r in rows:
        k = r["slug"]
        if k not in best or (r["lang"] == lang and best[k]["lang"] != lang):
            best[k] = r
    return list(best.values())


@bp.route("/blog")
def blog():
    from ..services import blogfmt
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    allrows = _dedup_slug(q("SELECT * FROM blog_posts WHERE published=1 ORDER BY created_at DESC, id DESC"), g.lang)
    total = len(allrows)
    pages = max(1, -(-total // BLOG_PER_PAGE))
    page = min(page, pages)
    rows = allrows[(page - 1) * BLOG_PER_PAGE: page * BLOG_PER_PAGE]
    posts = [dict(p, img=_blog_img(p), mins=blogfmt.reading_minutes(p["body"])) for p in rows]
    return render_template("blog.html", posts=posts, page=page, pages=pages, total=total)


@bp.route("/blog/<slug>")
def blog_post(slug):
    from ..services import blogfmt
    p = q1("SELECT * FROM blog_posts WHERE slug=? AND lang=? AND published=1", (slug, g.lang)) or q1("SELECT * FROM blog_posts WHERE slug=? AND published=1", (slug,))
    if not p:
        abort(404)
    if p["lang"] in CODES:
        g.lang = p["lang"]  # l'interface (CTA, libellés) suit la langue de l'article
    blocks, mins = blogfmt.render(p["body"], p["title"])
    mid = len(blocks) // 2
    # le CTA du milieu s'insère avant un titre de section proche du milieu (sinon au milieu)
    for i in range(max(2, mid - 2), min(len(blocks), mid + 3)):
        if blocks[i].startswith("<h2"):
            mid = i
            break
    import random
    pool = _dedup_slug(q("SELECT slug,title,image,lang FROM blog_posts WHERE published=1 AND slug!=?", (slug,)), p["lang"])
    others = random.sample(pool, min(3, len(pool)))
    related = [dict(o, img=_blog_img(o)) for o in others]
    return render_template("blog_post.html", p=p, blocks=blocks, mid=mid if len(blocks) > 5 else -1, mins=mins, img=_blog_img(p), related=related)


@bp.route("/rencontres")
def seo_index():
    return render_template("seo_index.html", pages=q("SELECT * FROM seo_pages WHERE active=1 ORDER BY kind, title"))


@bp.route("/rencontres/<slug>")
def seo_page(slug):
    p = q1("SELECT * FROM seo_pages WHERE slug=? AND active=1", (slug,))
    if not p:
        abort(404)
    c = q1("SELECT * FROM countries WHERE slug=?", (slug,))
    # Chiffres réels uniquement ; masqués si zéro (pas de faux compteurs).
    n = val("SELECT COUNT(*) FROM users WHERE COALESCE(is_synthetic,0)=0 AND status='active' AND country_res=?", (c["code"],)) if c else 0
    return render_template("seo_page.html", p=p, n=n, others=q("SELECT slug,title FROM seo_pages WHERE active=1 AND slug!=? LIMIT 8", (slug,)))


@bp.route("/sitemap.xml")
def sitemap():
    base = current_app.config["BASE_URL"]
    urls = ["/", "/blog", "/rencontres", "/page/about", "/page/how", "/page/safety"]
    urls += [f"/rencontres/{r['slug']}" for r in q("SELECT slug FROM seo_pages WHERE active=1")]
    nb = val("SELECT COUNT(DISTINCT slug) FROM blog_posts WHERE published=1") or 0
    urls += [f"/blog?page={i}" for i in range(2, -(-nb // BLOG_PER_PAGE) + 1)]
    urls += [f"/blog/{r['slug']}" for r in q("SELECT DISTINCT slug FROM blog_posts WHERE published=1 ORDER BY slug")]
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">']
    for u in urls:
        out.append(f"<url><loc>{base}{u}</loc>")
        for c in CODES:
            out.append(f'<xhtml:link rel="alternate" hreflang="{c}" href="{base}{u}?lang={c}"/>')
        out.append("</url>")
    out.append("</urlset>")
    return Response("\n".join(out), mimetype="application/xml")


@bp.route("/robots.txt")
def robots():
    base = current_app.config["BASE_URL"]
    return Response(f"User-agent: *\nDisallow: /admin\nDisallow: /api\nDisallow: /messages\nDisallow: /me\nDisallow: /wallet\nDisallow: /profile/\nDisallow: /discover\nDisallow: /media\nAllow: /\nSitemap: {base}/sitemap.xml\n", mimetype="text/plain")


@bp.route("/manifest.webmanifest")
def manifest():
    return jsonify(name="AfroDate", short_name="AfroDate", start_url="/", display="standalone", background_color="#43091F", theme_color="#F51B68",
                   description="Rencontres africaines gratuites", icons=[{"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png"}, {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png"}])


@bp.route("/sw.js")
def sw():
    import os
    from .. import _ASSET_V
    with open(os.path.join(current_app.static_folder, "js", "sw.js"), encoding="utf8") as fh:
        r = Response(fh.read().replace("__V__", _ASSET_V), mimetype="application/javascript")
    r.headers["Service-Worker-Allowed"] = "/"
    r.headers["Cache-Control"] = "no-cache"
    return r


@bp.route("/installer")
def installer():
    """Page à partager (Facebook, WhatsApp…) : bouton d'installation (Android/Chrome) et étapes iPhone."""
    return render_template("install.html")


@bp.route("/app/installed", methods=["POST"])
def app_installed():
    """Signal envoyé une seule fois par appareil : `appinstalled` (Android/Chrome) ou premier lancement en mode appli (iPhone aussi)."""
    from ..security import throttle
    throttle("inst", 20, 3600)
    d = request.get_json(silent=True) or {}
    dev = str(d.get("dev") or "")[:40]
    if len(dev) < 8:
        return jsonify(ok=False), 400
    ua = (request.headers.get("User-Agent") or "").lower()
    plat = "ios" if ("iphone" in ua or "ipad" in ua) else ("android" if "android" in ua else "autre")
    ex("INSERT OR IGNORE INTO app_installs(dev,user_id,platform,how,created_at) VALUES(?,?,?,?,?)",
       (dev, g.user["id"] if g.get("user") else None, plat, "event" if d.get("how") == "event" else "standalone", now()))
    return jsonify(ok=True)


@bp.route("/offline")
def offline():
    """Page de secours affichée par le service worker. Volontairement identique pour tous : ni nom, ni photo, ni jeton, car elle est gardée dans le téléphone."""
    r = Response(render_template("offline.html"))
    r.headers["Cache-Control"] = "no-cache"
    return r


@bp.route("/health")
def health():
    return jsonify(ok=True)


@bp.route("/ad/<int:cid>/click")
def ad_click(cid):
    c = q1("SELECT * FROM campaigns WHERE id=?", (cid,))
    if not c:
        abort(404)
    pl, click_id = request.args.get("pl", ""), request.args.get("cid", "")
    if not q1("SELECT 1 FROM ad_events WHERE click_id=? AND kind='click'", (click_id,)):
        ex("INSERT INTO ad_events(campaign_id,kind,placement,country,click_id,created_at) VALUES(?,?,?,?,?,?)", (cid, "click", pl, g.user["country_res"] if g.user else None, click_id, now()))
    return redirect(with_utm(c["url"], c, pl, click_id))


@bp.route("/a/<slug>")
def announcement(slug):
    a = q1("SELECT a.*, u.display_name FROM announcements a JOIN users u ON u.id=a.user_id WHERE a.slug=? AND a.status='published'", (slug,))
    if not a:
        abort(404)
    return render_template("announcement.html", a=a)


@bp.route("/s/<code>")
def short_link(code):
    r = q1("SELECT * FROM short_links WHERE code=?", (code,))
    if not r:
        abort(404)
    ex("UPDATE short_links SET clicks=COALESCE(clicks,0)+1 WHERE id=?", (r["id"],))
    return redirect(r["url"], 302)


@bp.route("/p/<code>")
def public_profile(code):
    """Page publique d'un profil partageable : voir librement, s'inscrire pour aimer ou écrire. Jamais de contact ni de nom de famille."""
    from datetime import date, datetime
    from flask import session
    u = q1("SELECT * FROM users WHERE referral_code=? AND status='active' AND public_profile=1 AND invisible=0 AND COALESCE(is_synthetic,0)=0 AND main_photo IS NOT NULL AND main_photo!=''", (code,))
    if not u:
        abort(404)
    age = None
    try:
        b = datetime.strptime(u["birthdate"], "%Y-%m-%d").date()
        t = date.today()
        age = t.year - b.year - ((t.month, t.day) < (b.month, b.day))
    except (TypeError, ValueError):
        pass
    if not g.user:
        session["ref"] = code[:20]  # le parrainage suit : inscription via ce lien = filleul du membre
    resp = Response(render_template("public_profile.html", u=u, age=age, name=u["display_name"].split(" (")[0].split(" ")[0]))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp
