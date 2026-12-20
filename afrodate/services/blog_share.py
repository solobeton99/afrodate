"""Publication quotidienne d'un article de blog sur Facebook (via Publiax) : illustration + titre + début de l'article + lien court
vers l'article complet. Un article par jour, jamais le même avant d'avoir fait le tour du blog.

Règles : toute publication passe par Publiax ; un envoi « incertain » (5xx / délai) n'est JAMAIS renvoyé automatiquement ;
`force=True` (bouton « Publier maintenant ») contourne l'heure et la limite d'un article par jour."""
import io
import os
import re

from flask import current_app

from ..db import audit, ex, now, q, q1, set_setting, setting, setting_int, val
from . import blogfmt, publiax, shortlinks

CTA = {"fr": "Lire l'article en entier :", "en": "Read the full article:"}
UTM = "?utm_source=facebook&utm_medium=social&utm_campaign=blog_daily"
DONE = ("published", "uncertain")


def enabled():
    return setting("blogshare.enabled", "1") != "0"


def hour():
    return min(max(setting_int("blogshare.hour", 18), 0), 23)


def set_config(enabled_=None, hour_=None):
    if enabled_ is not None:
        set_setting("blogshare.enabled", "1" if enabled_ else "0", descr="Publication quotidienne d'un article de blog sur Facebook")
    if hour_ is not None:
        set_setting("blogshare.hour", str(min(max(int(hour_), 0), 23)), descr="Heure (UTC) de la publication quotidienne du blog")


def teaser(body, limit=420):
    """Premier vrai paragraphe de l'article (sans titres ni mise en forme), coupé proprement à la fin d'une phrase."""
    for chunk in re.split(r"\n\s*\n", (body or "").strip()):
        c = chunk.strip()
        if not c or c.startswith(("#", "-", "*", ">", "|", "1.")) or len(c) < 40:
            continue
        c = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", c)
        c = re.sub(r"[*_`#]+", "", c)
        c = re.sub(r"\s+", " ", c).strip()
        if len(c) <= limit:
            return c
        cut = c[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        if end > limit * 0.5:
            return cut[:end + 1]
        return cut[:cut.rfind(" ")].rstrip(",;:") + "…"
    return ""


def _posts():
    """Un article par slug (version française de préférence), publiés uniquement."""
    best = {}
    for r in q("SELECT * FROM blog_posts WHERE published=1 ORDER BY id"):
        k = r["slug"]
        if k not in best or (r["lang"] == "fr" and best[k]["lang"] != "fr"):
            best[k] = r
    return list(best.values())


def queue(limit=None):
    """Ordre de passage : les articles jamais partagés d'abord, puis les moins récemment partagés."""
    last = {r["slug"]: (r["n"], r["last"]) for r in q("SELECT slug, COUNT(*) n, MAX(published_at) last FROM blog_shares WHERE status IN ('published','uncertain') GROUP BY slug")}
    rows = sorted(_posts(), key=lambda p: (last.get(p["slug"], (0, ""))[0], last.get(p["slug"], (0, ""))[1] or "", p["id"]))
    return rows[:limit] if limit else rows


def _overlay(im, title):
    """Bandeau sombre en bas de l'illustration avec le titre en GRAS (Facebook n'a pas de gras dans le texte d'une publication)."""
    from PIL import Image, ImageDraw
    from .fb_posters import FONT_FILE, _font
    w, h = im.size
    size = max(34, w // 20)
    f = _font(size)
    lines, cur = [], ""
    for word in title.split():  # retour à la ligne mesuré sur la police réelle : rien ne déborde
        if cur and f.getlength(cur + " " + word) > w - 2 * size:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    lines = (lines + [cur])[:4]
    lh = int(size * 1.25)
    band = lh * len(lines) + size * 2
    grad = Image.new("RGBA", (w, band + size), (0, 0, 0, 0))
    d = ImageDraw.Draw(grad)
    for y in range(grad.height):
        d.line([(0, y), (w, y)], fill=(20, 5, 15, int(235 * min(1, y / (size * 1.2)))))
    im = im.convert("RGBA")
    im.alpha_composite(grad, (0, h - grad.height))
    d = ImageDraw.Draw(im)
    y = h - band - size // 2 + size
    for ln in lines:
        d.text((size, y), ln, font=f, fill=(255, 255, 255, 255))
        y += lh
    d.text((size, h - int(size * 1.1)), "afrodate.org", font=_font(max(22, size // 2)), fill=(255, 140, 170, 255))
    return im.convert("RGB")


def image_url(p):
    """URL publique de l'illustration (JPEG : accepté partout par Facebook), créée à la demande depuis l'image de l'article."""
    from PIL import Image
    from ..blueprints.public import _blog_img
    img = _blog_img(p)
    base = current_app.config["BASE_URL"]
    if img.startswith("http"):
        return img
    src = os.path.join(current_app.static_folder, img.replace("/static/", "", 1))
    if not os.path.isfile(src):
        return base + img
    d = os.path.join(current_app.config["UPLOAD_DIR"], "posters")
    os.makedirs(d, exist_ok=True)
    name = f"poster_blog_v2_{re.sub(r'[^a-z0-9-]', '', p['slug'])[:60]}.jpg"
    out = os.path.join(d, name)
    if not os.path.isfile(out) or os.path.getmtime(out) < os.path.getmtime(src):
        im = Image.open(src).convert("RGB")
        im.thumbnail((1600, 1600))
        im = _overlay(im, p["title"])
        im.save(out, "JPEG", quality=88)
    return f"{base}/media/poster/{name}"


def build(p):
    lang = p["lang"] if p["lang"] in CTA else "fr"
    link = shortlinks.shorten(f"{current_app.config['BASE_URL']}/blog/{p['slug']}{UTM}", force=True)
    text = f"{p['title']}\n\n{teaser(p['body'])}\n\n{CTA[lang]}"
    return {"text": text, "link": link, "image": image_url(p), "lang": lang}


def today():
    return now()[:10]


def shared_today():
    return val("SELECT COUNT(*) FROM blog_shares WHERE day=? AND status IN ('published','uncertain')", (today(),)) or 0


def preview():
    qd = queue(1)
    return build(qd[0]) | {"slug": qd[0]["slug"], "title": qd[0]["title"]} if qd else None


def publish_next(force=False, user_id=None, slug=None):
    """Publie l'article suivant (ou `slug`). Sans force : seulement si l'heure est passée et rien n'a été publié aujourd'hui."""
    if not force:
        if not enabled():
            return {"status": "paused"}
        if int(now()[11:13]) < hour() or shared_today():
            return {"status": "not_due"}
        if (val("SELECT COUNT(*) FROM blog_shares WHERE day=? AND status='failed'", (today(),)) or 0) >= 3:
            return {"status": "too_many_failures"}
    posts = [p for p in _posts() if p["slug"] == slug] if slug else queue(1)
    if not posts:
        return {"status": "no_article"}
    p = posts[0]
    b = build(p)
    st, code, resp = publiax.send(b["text"], b["link"], b["image"])
    status = {"accepted": "published", "uncertain": "uncertain", "failed": "failed", "not_configured": "failed"}[st]
    ex("INSERT INTO blog_shares(slug,lang,title,link,status,http_status,response,day,published_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
       (p["slug"], p["lang"], p["title"], b["link"], status, code, (resp or "")[:300], today(), now() if status in DONE else None, now()))
    audit(user_id, f"blogshare.{st}", p["slug"], f"http={code}")
    return {"status": status, "http": code, "detail": resp, "slug": p["slug"], "title": p["title"], "link": b["link"], "image": b["image"]}


def run_daily():
    """Appelé par les tâches planifiées (toutes les 10 min) : publie l'article du jour à l'heure prévue."""
    r = publish_next()
    return r if r.get("slug") else None


def history(limit=60):
    return q("SELECT * FROM blog_shares ORDER BY id DESC LIMIT ?", (limit,))


def status():
    return {"actif": enabled(), "heure_utc": hour(), "publie_aujourdhui": bool(shared_today()), "articles_total": len(_posts()),
            "prochains": [{"slug": p["slug"], "titre": p["title"], "lang": p["lang"]} for p in queue(7)],
            "derniers": [{k: r[k] for k in ("slug", "status", "link", "published_at", "http_status")} for r in history(10)]}
