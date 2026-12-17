"""Posters publicitaires Facebook : image téléversée + texte + lien court UNIQUE par poster, publiés via Publiax."""
import io
import os
import random
import secrets
import textwrap

from flask import current_app
from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..db import audit, ex, now, q, q1, setting_int, val
from . import publiax, shortlinks

W, H = 1080, 1350
TEMPLATES = {"rose": (245, 27, 104), "gold": (232, 150, 60), "night": (120, 60, 200), "sunset": (255, 92, 60)}
HEADLINES = ["Trouvez l'amour sans frontières", "Ici, l'amour n'a pas de distance", "Votre histoire commence ici", "Rencontrez l'Afrique et sa diaspora", "L'amour vous attend, où que vous soyez",
             "Des rencontres vraies, sans frontières", "Et si c'était lui, ou elle ?", "Le cœur n'a pas de passeport", "Faites le premier pas aujourd'hui", "Votre moitié est peut-être à un clic"]
TAGLINES = ["Inscription 100 % gratuite", "Profils vérifiés, rencontres sérieuses", "Rejoignez des milliers de célibataires", "Gratuit, simple, sécurisé", "Créez votre profil en 3 minutes",
            "Afrique et diaspora réunies", "Discutez en toute sécurité", "Commencez gratuitement"]
CAPTIONS = ["Prêt(e) à rencontrer quelqu'un de spécial ? Créez votre profil gratuit :", "Votre prochaine belle histoire commence peut-être ici :", "Des célibataires d'Afrique et de la diaspora vous attendent :",
            "L'amour ne connaît pas les frontières. Rejoignez AfroDate :", "Inscription gratuite, rencontres sérieuses :", "Faites le premier pas, c'est gratuit :", "Rencontrez des personnes qui vous ressemblent :",
            "Un profil, une photo, et la rencontre peut commencer :"]
CTAS = ["Inscrivez-vous gratuitement", "Créez votre profil gratuit", "Rejoignez AfroDate", "Commencez maintenant"]


def _dir():
    d = os.path.join(current_app.config["UPLOAD_DIR"], "posters")
    os.makedirs(d, exist_ok=True)
    return d


# Police embarquée en premier : le cPanel de production n'a aucune police système (sinon Pillow retombe sur un texte minuscule).
FONT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts", "DejaVuSans-Bold.ttf")


def _font(size):
    for p in (FONT_FILE, "/usr/share/fonts/opentype/inter/Inter-Bold.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/Library/Fonts/Arial Bold.ttf"):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def pick_text():
    """Textes variés : évite les 15 derniers titres / légendes déjà utilisés (anti-répétition)."""
    used_h = {r["headline"] for r in q("SELECT headline FROM fb_posters ORDER BY id DESC LIMIT 15")}
    used_c = {r["caption"] for r in q("SELECT caption FROM fb_posters ORDER BY id DESC LIMIT 15")}
    hs = [h for h in HEADLINES if h not in used_h] or HEADLINES
    cs = [c for c in CAPTIONS if c not in used_c] or CAPTIONS
    return random.choice(hs), random.choice(TAGLINES), random.choice(cs)


def render(photo, headline, tagline, cta, link_label, template="rose"):
    """Poster 1080×1350 : photo plein cadre + dégradé + gros texte + bouton d'appel à l'action + lien."""
    acc = TEMPLATES.get(template, TEMPLATES["rose"])
    im = ImageOps.fit(photo.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, 0.4))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    for y in range(H):  # voile sombre en bas (texte lisible) et léger en haut (logo)
        a = int(235 * max(0, (y - H * 0.38) / (H * 0.62)) ** 1.3) + (int(120 * (1 - y / 190)) if y < 190 else 0)
        d.line([(0, y), (W, y)], fill=(25, 4, 14, min(a, 240)))
    im = Image.alpha_composite(im.convert("RGBA"), ov)
    d = ImageDraw.Draw(im)
    d.text((56, 44), "AfroDate", font=_font(60), fill="white")
    d.rounded_rectangle((56, 118, 56 + 8, 118 + 6), 3, fill=acc + (255,))
    y = 640
    for line in textwrap.wrap(headline, 19)[:3]:
        d.text((56, y), line, font=_font(92), fill="white", stroke_width=2, stroke_fill=(0, 0, 0, 140))
        y += 106
    y += 16
    for line in textwrap.wrap(tagline, 34)[:2]:
        d.text((56, y), line, font=_font(46), fill=(255, 226, 236, 255))
        y += 58
    by = H - 215
    d.rounded_rectangle((56, by, W - 56, by + 112), 56, fill=acc + (255,))
    f = _font(52)
    tw = d.textlength(cta, font=f)
    d.text(((W - tw) / 2, by + 26), cta, font=f, fill="white")
    f2 = _font(40)
    lw = d.textlength(link_label, font=f2)
    d.text(((W - lw) / 2, H - 80), link_label, font=f2, fill="white")
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue()


def unique_destination(dest, pid=None):
    """Destination différente à chaque poster (identifiant aléatoire) => lien court différent à chaque fois."""
    sep = "&" if "?" in dest else "?"
    return f"{dest}{sep}utm_source=facebook&utm_medium=poster&utm_campaign=poster{pid or ''}&c={secrets.token_hex(4)}"


def create(src_bytes, headline="", tagline="", caption="", dest="", template="rose", user_id=None):
    try:
        Image.MAX_IMAGE_PIXELS = 60_000_000
        photo = Image.open(io.BytesIO(src_bytes))
        photo.load()
    except Exception:
        raise ValueError("Image illisible (JPEG, PNG ou WebP).")
    if len(src_bytes) > 12 * 1024 * 1024:
        raise ValueError("Image trop lourde (12 Mo max).")
    h, t, c = pick_text()
    headline, tagline, caption = (headline or h).strip()[:90], (tagline or t).strip()[:90], (caption or c).strip()[:300]
    dest = (dest or "").strip() or current_app.config["BASE_URL"] + "/register"
    if not dest.startswith(("http://", "https://")):
        raise ValueError("Le lien de destination doit commencer par http:// ou https://")
    pid = ex("INSERT INTO fb_posters(headline,tagline,caption,dest_url,template,status,created_by,created_at) VALUES(?,?,?,?,?,'draft',?,?)", (headline, tagline, caption, dest, template, user_id, now()))
    link = shortlinks.shorten(unique_destination(dest, pid), user_id, force=True)  # lien neuf et unique pour CE poster
    label = link.replace("https://", "").replace("http://", "")
    name = f"poster_{pid}_{secrets.token_hex(4)}.jpg"
    with open(os.path.join(_dir(), name), "wb") as fh:
        fh.write(render(photo, headline, tagline, secrets.choice(CTAS), label, template))
    ex("UPDATE fb_posters SET poster=?, link=? WHERE id=?", (name, link, pid))
    audit(user_id, "poster.create", pid)
    return pid


def today_count():
    return val("SELECT COUNT(*) FROM fb_posters WHERE status IN ('published','uncertain') AND published_at>=?", (now()[:10] + " 00:00:00",)) or 0


def publish(pid, force=False, user_id=None):
    """Publie via Publiax. Plafond quotidien (anti-spam) sauf force=True. Jamais de renvoi automatique."""
    p = q1("SELECT * FROM fb_posters WHERE id=?", (pid,))
    if not p or not p["poster"]:
        raise ValueError("poster introuvable")
    if p["status"] in ("published", "uncertain") and not force:
        raise ValueError("Déjà envoyé à Publiax : vérifiez d'abord sur Facebook (ou utilisez « forcer »).")
    cap = setting_int("posters.max_per_day", 3)
    if not force and cap and today_count() >= cap:
        raise ValueError(f"Plafond de {cap} publications par jour atteint (anti-spam). Utilisez « forcer » pour passer outre.")
    image = f"{current_app.config['BASE_URL']}/media/poster/{p['poster']}"
    st, code, resp = publiax.send(f"{p['headline']} — {p['caption']}", p["link"], image)
    status = {"accepted": "published", "uncertain": "uncertain", "failed": "failed", "not_configured": "draft"}[st]
    ex("UPDATE fb_posters SET status=?, http_status=?, response=?, published_at=? WHERE id=?", (status, code, (resp or "")[:300], now() if st in ("accepted", "uncertain") else None, pid))
    audit(user_id, f"poster.publish.{st}", pid, f"http={code}")
    return {"status": status, "http": code, "detail": resp, "link": p["link"]}


def run_scheduled():
    """Appelé par les tâches planifiées : publie les posters programmés dont l'heure est passée (plafond quotidien respecté)."""
    n = 0
    for p in q("SELECT id FROM fb_posters WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at", (now(),)):
        try:
            publish(p["id"])
            n += 1
        except ValueError:
            break  # plafond atteint : les suivants attendent la prochaine exécution
    return n
