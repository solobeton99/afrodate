import io
import json
import os
import random
import re
import secrets
import textwrap
from datetime import date, datetime

import segno
from flask import Blueprint, Response, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from PIL import Image, ImageDraw, ImageFont

from ..services import astro, features, tiers
from ..services import profile_share
from ..db import audit, ex, flag, now, q, q1, setting, setting_int, val
from ..i18n import CODES, _
from ..security import login_required, save_image, scam_signal, throttle
from ..services import notify, payments, wallet
from ..services.core import AIError, ad_stats, ai_run, age_of

bp = Blueprint("community", __name__)

LINK_RE = re.compile(r"https?://|www\.", re.I)


def need_flag(k):
    if not flag(k):
        abort(404)


# ------------------------------------------------------------------ fil d'actu
@bp.route("/community")
@login_required
def feed():
    need_flag("feature.social")
    gid = request.args.get("group", type=int)
    me = g.user["id"]
    where, args = "p.kind='post' AND p.status='ok' AND u.status='active'", []
    if gid:
        where += " AND p.group_id=?"
        args.append(gid)
    only_follow = request.args.get("f") == "follow"
    if only_follow:
        where += " AND p.user_id IN (SELECT followed_id FROM follows WHERE follower_id=?)"
        args.append(me)
    posts = q(f"""SELECT p.*, (p.featured_until > '{now()}') featured, u.display_name, u.main_photo, u.id uid,
                  (SELECT COUNT(*) FROM post_likes WHERE post_id=p.id) likes, (SELECT COUNT(*) FROM comments WHERE post_id=p.id) ncom,
                  (SELECT 1 FROM post_likes WHERE post_id=p.id AND user_id=?) liked
                  FROM posts p JOIN users u ON u.id=p.user_id WHERE {where}
                  AND p.user_id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?) ORDER BY (p.featured_until > '{now()}') DESC, p.id DESC LIMIT 40""", [me] + args + [me])
    stories = q("SELECT p.*, u.display_name, u.main_photo FROM posts p JOIN users u ON u.id=p.user_id WHERE p.kind='story' AND p.status='ok' AND p.expires_at>? ORDER BY p.id DESC LIMIT 30", (now(),)) if flag("feature.stories") else []
    comments = {}
    for p in posts:
        comments[p["id"]] = q("SELECT c.*, u.display_name FROM comments c JOIN users u ON u.id=c.user_id WHERE c.post_id=? ORDER BY c.id LIMIT 5", (p["id"],))
    groups = q("SELECT gr.*, (SELECT COUNT(*) FROM group_members WHERE group_id=gr.id) n, (SELECT 1 FROM group_members WHERE group_id=gr.id AND user_id=?) joined FROM groups gr WHERE active=1 ORDER BY kind, name LIMIT 60", (me,))
    return render_template("community/feed.html", posts=posts, stories=stories, comments=comments, groups=groups, gid=gid, only_follow=only_follow)


@bp.route("/community/post", methods=["POST"])
@login_required
def post():
    need_flag("feature.social")
    throttle("post", 20, 3600, per="user")
    body = (request.form.get("body") or "").strip()[:1000]
    img = save_image(request.files.get("image"))
    if not body and not img:
        return redirect(url_for("community.feed"))
    kind = "story" if request.form.get("story") and flag("feature.stories") else "post"
    # modération préalable : liens ou signaux d'arnaque -> file d'attente
    status = "pending" if (LINK_RE.search(body) or scam_signal(body)) else "ok"
    gid = request.form.get("group", type=int)
    ex("INSERT INTO posts(user_id,group_id,body,image,kind,status,expires_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
       (g.user["id"], gid, body, img, kind, status, now(delta_hours=24) if kind == "story" else None, now()))
    flash(_("Publication envoyée en modération (lien détecté).") if status == "pending" else _("Publié."), "ok")
    return redirect(url_for("community.feed", group=gid) if gid else url_for("community.feed"))


@bp.route("/community/post/<int:pid>/like", methods=["POST"])
@login_required
def post_like(pid):
    if q1("SELECT 1 FROM post_likes WHERE post_id=? AND user_id=?", (pid, g.user["id"])):
        ex("DELETE FROM post_likes WHERE post_id=? AND user_id=?", (pid, g.user["id"]))
    else:
        ex("INSERT INTO post_likes(post_id,user_id) VALUES(?,?)", (pid, g.user["id"]))
    return redirect(request.referrer or url_for("community.feed"))


@bp.route("/community/post/<int:pid>/comment", methods=["POST"])
@login_required
def post_comment(pid):
    throttle("comment", 30, 3600, per="user")
    body = (request.form.get("body") or "").strip()[:500]
    if body and not LINK_RE.search(body) and not scam_signal(body) and q1("SELECT 1 FROM posts WHERE id=? AND status='ok'", (pid,)):
        ex("INSERT INTO comments(post_id,user_id,body,created_at) VALUES(?,?,?,?)", (pid, g.user["id"], body, now()))
    return redirect(request.referrer or url_for("community.feed"))


@bp.route("/community/post/<int:pid>/delete", methods=["POST"])
@login_required
def post_delete(pid):
    ex("DELETE FROM posts WHERE id=? AND user_id=?", (pid, g.user["id"]))
    return redirect(request.referrer or url_for("community.feed"))


@bp.route("/community/group/<int:gid>/join", methods=["POST"])
@login_required
def group_join(gid):
    if q1("SELECT 1 FROM group_members WHERE group_id=? AND user_id=?", (gid, g.user["id"])):
        ex("DELETE FROM group_members WHERE group_id=? AND user_id=?", (gid, g.user["id"]))
    else:
        ex("INSERT INTO group_members(group_id,user_id) VALUES(?,?)", (gid, g.user["id"]))
    return redirect(request.referrer or url_for("community.feed"))


# ---------------------------------------------------------------- événements
@bp.route("/events")
@login_required
def events():
    need_flag("feature.events")
    rows = q("""SELECT e.*, (SELECT COUNT(*) FROM event_rsvps WHERE event_id=e.id AND status='going') going,
                (SELECT 1 FROM event_rsvps WHERE event_id=e.id AND user_id=?) mine,
                (SELECT 1 FROM tickets t WHERE t.event_id=e.id AND t.user_id=? AND t.status='valid') has_ticket FROM events e
                WHERE e.status='approved' AND e.starts_at>=? AND ((e.public=1 AND e.invite_only=0) OR e.organizer_id=? OR e.id IN (SELECT event_id FROM event_rsvps WHERE user_id=?)
                OR e.id IN (SELECT event_id FROM event_invites WHERE user_id=?))
                """ + (" AND e.country=?" if request.args.get("country") else "") + (" AND LOWER(e.city) LIKE ?" if request.args.get("city") else "")
             + (" AND e.lang=?" if request.args.get("lang") else "") + " ORDER BY e.starts_at",
             [g.user["id"], g.user["id"], now(delta_days=-1), g.user["id"], g.user["id"], g.user["id"]]
             + ([request.args["country"]] if request.args.get("country") else []) + ([f"%{request.args['city'].lower()}%"] if request.args.get("city") else [])
             + ([request.args["lang"]] if request.args.get("lang") else []))
    return render_template("community/events.html", rows=rows, mine=q("SELECT * FROM events WHERE organizer_id=? ORDER BY id DESC", (g.user["id"],)))


@bp.route("/events/new", methods=["POST"])
@login_required
def event_new():
    need_flag("feature.events")
    f = request.form
    if not f.get("title") or not f.get("starts_at"):
        flash(_("Titre et date requis."), "error")
        return redirect(url_for("community.events"))
    link = f.get("pay_link") or ""
    ex("INSERT INTO events(organizer_id,title,descr,kind,city,country,starts_at,price_xaf,capacity,public,pay_link,lang,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'pending', ?)",
       (g.user["id"], f["title"][:100], (f.get("descr") or "")[:1500], f.get("kind", "meetup"), (f.get("city") or "")[:60], f.get("country"), f["starts_at"].replace("T", " ") + ":00" if len(f["starts_at"]) == 16 else f["starts_at"],
        f.get("price_xaf", type=int) or 0, f.get("capacity", type=int) or 0, 0 if f.get("private") else 1, link if link.startswith("https://") else None, f.get("lang") if f.get("lang") in CODES else None, now()))
    flash(_("Événement soumis : il sera publié après validation."), "ok")
    return redirect(url_for("community.events"))


@bp.route("/events/<int:eid>/rsvp", methods=["POST"])
@login_required
def event_rsvp(eid):
    e = q1("SELECT * FROM events WHERE id=? AND status='approved'", (eid,))
    if not e:
        abort(404)
    if q1("SELECT 1 FROM event_rsvps WHERE event_id=? AND user_id=?", (eid, g.user["id"])):
        ex("DELETE FROM event_rsvps WHERE event_id=? AND user_id=?", (eid, g.user["id"]))
    else:
        going = val("SELECT COUNT(*) FROM event_rsvps WHERE event_id=? AND status='going'", (eid,))
        if e["capacity"] and going >= e["capacity"]:
            flash(_("Événement complet."), "error")
        elif e["price_xaf"] and e["pay_link"]:
            return redirect(e["pay_link"])  # billetterie payante via lien de paiement externe (ex. Afroly)
        else:
            ex("INSERT INTO event_rsvps(event_id,user_id) VALUES(?,?)", (eid, g.user["id"]))
    return redirect(url_for("community.events"))


# ------------------------------------------------- compatibilité & divertissement
QUIZZES = {
    "personality": ("Quel est votre style relationnel ?", [
        ("Un samedi libre, vous préférez…", [("Une sortie entre amis", "social"), ("Un dîner à deux", "romantic"), ("Un projet personnel", "indep"), ("Un voyage improvisé", "adventure")]),
        ("Dans un couple, le plus important est…", [("La complicité", "romantic"), ("Le respect", "indep"), ("Le rire", "social"), ("Les projets communs", "adventure")]),
        ("Un désaccord : vous…", [("En parlez tout de suite", "social"), ("Prenez du recul", "indep"), ("Cherchez un geste tendre", "romantic"), ("Proposez de changer d'air", "adventure")]),
        ("Votre cadeau idéal :", [("Un moment partagé", "romantic"), ("Une expérience", "adventure"), ("Un objet utile", "indep"), ("Une fête surprise", "social")]),
    ], {"social": "Sociable — vous aimez partager et rire en couple.", "romantic": "Romantique — attentions et complicité vous comblent.",
        "indep": "Indépendant(e) — vous valorisez le respect et l'espace.", "adventure": "Aventurier(ère) — vous cherchez un(e) partenaire de découvertes."}),
    "love_language": ("Quel est votre langage de l'amour ?", [
        ("Ce qui me touche le plus :", [("Un « je t'aime » sincère", "words"), ("Un geste de service", "service"), ("Un câlin", "touch"), ("Du temps de qualité", "time")]),
        ("Je me sens aimé(e) quand…", [("On me complimente", "words"), ("On m'aide", "service"), ("On me prend la main", "touch"), ("On m'accorde toute son attention", "time")]),
        ("Pour montrer mon amour, je…", [("Écris des mots doux", "words"), ("Rends service", "service"), ("Suis câlin(e)", "touch"), ("Organise un moment à deux", "time")]),
    ], {"words": "Paroles valorisantes", "service": "Services rendus", "touch": "Contact physique tendre", "time": "Moments de qualité"}),
}
QUESTIONS_20 = ["Quel est votre souvenir d'enfance préféré ?", "Quelle valeur est non négociable pour vous ?", "Votre plat préféré de chez vous ?", "Où vous voyez-vous dans 5 ans ?",
                "Qu'est-ce qui vous fait rire aux éclats ?", "Quelle est votre plus grande fierté ?", "Quel pays rêvez-vous de visiter ?", "Votre idée d'un dimanche parfait ?",
                "Quelle qualité admirez-vous chez les autres ?", "Quel métier auriez-vous aimé faire ?", "Comment imaginez-vous votre famille idéale ?", "Votre musique du moment ?",
                "Quelle est votre plus belle rencontre ?", "Qu'est-ce qui vous rend confiant(e) ?", "Quelle langue aimeriez-vous parler ?", "Qu'est-ce qui vous inspire ?",
                "Votre fête traditionnelle préférée ?", "Quel conseil donneriez-vous à votre « moi » de 18 ans ?", "Que cherchez-vous vraiment ici ?", "Quelle est votre définition de l'amour ?"]
CITATIONS = ["« Aimer, ce n'est pas se regarder l'un l'autre, c'est regarder ensemble dans la même direction. » — A. de Saint-Exupéry", "« On ne voit bien qu'avec le cœur. » — A. de Saint-Exupéry",
             "« L'amour est la poésie des sens. » — H. de Balzac", "« Là où il y a de l'amour, il y a de la vie. » — Gandhi"]
DATE_IDEAS = ["Un café dans un lieu public animé", "Une balade en bord de mer ou de rivière", "Un marché artisanal", "Un cours de cuisine du pays", "Un concert en plein air", "Une visite de musée", "Un pique-nique au parc"]
SIGNS = [((1, 20), "Verseau", "air"), ((2, 19), "Poissons", "eau"), ((3, 21), "Bélier", "feu"), ((4, 20), "Taureau", "terre"), ((5, 21), "Gémeaux", "air"), ((6, 21), "Cancer", "eau"),
         ((7, 23), "Lion", "feu"), ((8, 23), "Vierge", "terre"), ((9, 23), "Balance", "air"), ((10, 23), "Scorpion", "eau"), ((11, 22), "Sagittaire", "feu"), ((12, 22), "Capricorne", "terre")]
DISCLAIMER = "Divertissement : l'astrologie et la numérologie ne sont pas des prédictions scientifiquement établies."


sign_of = astro.sign_of


def life_path(bd):
    n = sum(int(c) for c in (bd or "") if c.isdigit())
    while n > 9 and n not in (11, 22, 33):
        n = sum(int(c) for c in str(n))
    return n


NUM_TEXT = {1: "leader, indépendant(e)", 2: "diplomate, sensible", 3: "créatif(ve), expressif(ve)", 4: "fiable, structuré(e)", 5: "libre, aventurier(ère)", 6: "aimant(e), protecteur(trice)",
            7: "réfléchi(e), profond(e)", 8: "ambitieux(se), déterminé(e)", 9: "généreux(se), idéaliste", 11: "intuitif(ve), inspirant(e)", 22: "bâtisseur(se), visionnaire", 33: "bienveillant(e), guide"}
ELEM_COMPAT = {("feu", "feu"): 80, ("feu", "air"): 85, ("feu", "terre"): 55, ("feu", "eau"): 50, ("air", "air"): 75, ("air", "terre"): 50, ("air", "eau"): 55,
               ("terre", "terre"): 80, ("terre", "eau"): 85, ("eau", "eau"): 80}


@bp.route("/play")
@login_required
def play():
    need_flag("feature.quizzes")
    sg = sign_of(g.user["birthdate"])
    rng = random.Random(f"{date.today()}{sg[0] if sg else ''}")
    horo = None
    if sg:
        horo = f"{rng.choice(['Journée propice aux échanges sincères.', 'Prenez le temps d’écouter avant de répondre.', 'Une belle énergie vous accompagne dans vos rencontres.', 'Osez un premier message, avec bienveillance.'])} " \
               f"Élément {sg[1]} : {rng.choice(['restez authentique', 'avancez à votre rythme', 'privilégiez la franchise', 'cultivez la patience'])}."
    lp = life_path(g.user["birthdate"]) if g.user["birthdate"] else None
    return render_template("community/play.html", quizzes=QUIZZES, sg=sg, horo=horo, lp=lp, lp_text=NUM_TEXT.get(lp), citation=random.Random(str(date.today())).choice(CITATIONS),
                           ideas=DATE_IDEAS, q20=QUESTIONS_20, disclaimer=DISCLAIMER, codex=setting("codexastral.url", "https://codexastral.com"),
                           done=q("SELECT * FROM quiz_results WHERE user_id=? ORDER BY id DESC LIMIT 5", (g.user["id"],)))


@bp.route("/play/quiz/<name>", methods=["GET", "POST"])
@login_required
def quiz(name):
    need_flag("feature.quizzes")
    qz = QUIZZES.get(name) or abort(404)
    if request.method == "POST":
        tally = {}
        for i in range(len(qz[1])):
            v = request.form.get(f"q{i}")
            if v:
                tally[v] = tally.get(v, 0) + 1
        if not tally:
            return redirect(url_for("community.quiz", name=name))
        top = max(tally, key=tally.get)
        res = qz[2][top]
        ex("INSERT INTO quiz_results(user_id,quiz,result,created_at) VALUES(?,?,?,?)", (g.user["id"], name, res, now()))
        return render_template("community/quiz_result.html", title=qz[0], res=res)
    return render_template("community/quiz.html", name=name, qz=qz)


@bp.route("/play/compat/<int:uid>")
@login_required
def astro_compat(uid):
    need_flag("feature.quizzes")
    o = q1("SELECT * FROM users WHERE id=? AND status='active'", (uid,)) or abort(404)
    a, b = sign_of(g.user["birthdate"]), sign_of(o["birthdate"])
    if not a or not b:
        abort(404)
    if tiers.tier(g.user) == tiers.NOPHOTO and tiers.cap(g.user, "convos"):
        return render_template("community/need_photo.html", what=_("La compatibilité astrale"))
    ent = features.entitlement(g.user, "astro_full", uid)
    if ent["state"] == "locked":  # uniquement une fois le seuil de membres atteint (ou fonctionnalité « toujours payante »)
        return render_template("community/unlock.html", o=o, ent=ent, code="astro_full", back=request.path)
    key = tuple(sorted((a[1], b[1])))
    return render_template("community/astro_compat.html", o=o, a=a, b=b, score=ELEM_COMPAT.get(key, 60), disclaimer=DISCLAIMER, codex=setting("codexastral.url", "https://codexastral.com"))


@bp.route("/features/<code>/unlock/<int:target>", methods=["POST"])
@login_required
def feature_unlock(code, target):
    from ..services.wallet import InsufficientFunds
    if not features.get(code):
        abort(404)
    try:
        features.unlock(g.user, code, target)
        flash(_("Fonctionnalité débloquée."), "ok")
    except InsufficientFunds:
        flash(_("AfroCoins insuffisants."), "error")
        return redirect("/wallet")
    nxt = request.form.get("next") or "/me"
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/me")


# ------------------------------------------------------------------ IA
AI_PROMPTS = {"bio": "Infos du profil : {t}", "spell": "{t}", "opener": "Profil de la personne : {t}", "topics": "Contexte : {t}", "coach": "{t}", "letter": "{t}",
              "poem": "{t}", "card": "{t}", "gift": "{t}", "dates": "{t}", "announce": "{t}"}


@bp.route("/ai", methods=["GET"])
@login_required
def ai_page():
    need_flag("feature.ai")
    return render_template("community/ai.html", feats=q("SELECT * FROM ai_features WHERE enabled=1 AND code!='help'"))


@bp.route("/ai/<feature>", methods=["POST"])
@login_required
def ai_call(feature):
    need_flag("feature.ai")
    throttle("ai", 30, 3600, per="user")
    text = (request.form.get("text") or (request.get_json(silent=True) or {}).get("text") or "").strip()
    if feature not in AI_PROMPTS or not text:
        return jsonify(ok=False, error="Requête invalide"), 400
    try:
        out = ai_run(g.user, feature, AI_PROMPTS[feature].format(t=text), lang_hint={"fr": "français", "en": "English", "pt": "português", "pt-BR": "português brasileiro", "es": "español", "ar": "العربية", "sw": "Kiswahili"}.get(g.lang, "français"))
        return jsonify(ok=True, text=out)
    except AIError as e:
        return jsonify(ok=False, error=str(e)), 400


# ------------------------------------------------------ annonces sociales
TEMPLATES = {"rose": ((245, 27, 104), (67, 9, 31)), "gold": ((232, 180, 159), (67, 9, 31)), "night": ((67, 9, 31), (20, 5, 12)), "sunset": ((255, 92, 141), (255, 160, 90))}


def _font(size, bold=True):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/Library/Fonts/Arial Bold.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def make_poster(a, link):
    c1, c2 = TEMPLATES.get(a["template"], TEMPLATES["rose"])
    W, H = 1080, 1350
    im = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(im)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3)))
    d.text((60, 60), "AfroDate", font=_font(64), fill="white")
    d.text((60, 140), "100 % gratuit", font=_font(34, False), fill=(255, 255, 255))
    y = 330
    for line in textwrap.wrap(a["title"], 20)[:4]:
        d.text((60, y), line, font=_font(82), fill="white")
        y += 100
    y += 30
    for line in textwrap.wrap(a["body"], 38)[:9]:
        d.text((60, y), line, font=_font(40, False), fill="white")
        y += 54
    buf = io.BytesIO()
    segno.make(link, error="m").save(buf, kind="png", scale=8, border=2)
    qr = Image.open(buf).convert("RGB").resize((260, 260))
    im.paste(qr, (W - 320, H - 380))
    d.text((60, H - 300), "Scannez pour répondre", font=_font(34, False), fill="white")
    d.text((60, H - 230), link.replace("https://", "").replace("http://", ""), font=_font(30), fill="white")
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


@bp.route("/announcements", methods=["GET", "POST"])
@login_required
def announcements():
    need_flag("feature.announcements")
    if request.method == "POST":
        title, body = (request.form.get("title") or "").strip()[:80], (request.form.get("body") or "").strip()[:500]
        if not title or not body:
            flash(_("Titre et texte requis."), "error")
        elif re.search(r"\+?\d[\d\s().-]{7,}", body):
            flash(_("N'indiquez aucun numéro de téléphone dans une annonce publique."), "error")
        else:
            ex("INSERT INTO announcements(user_id,title,body,template,slug,status,created_at) VALUES(?,?,?,?,?, 'draft', ?)",
               (g.user["id"], title, body, request.form.get("template", "rose"), secrets.token_urlsafe(6), now()))
            flash(_("Annonce créée."), "ok")
        return redirect(url_for("community.announcements"))
    rows = q("SELECT * FROM announcements WHERE user_id=? ORDER BY id DESC", (g.user["id"],))
    return render_template("community/announcements.html", rows=rows, templates=list(TEMPLATES), base=current_app.config["BASE_URL"])


@bp.route("/me/fb-optin", methods=["POST"])
@login_required
def fb_optin():
    yes = request.form.get("answer") == "yes"
    queued = profile_share.set_optin(g.user["id"], yes)
    if yes:
        flash(_("Merci ! Votre profil est en file d'approbation pour la page Facebook d'AfroDate.") if queued else _("Merci ! Votre lien public est actif ; votre profil sera proposé à la publication dès que votre photo sera approuvée."), "ok")
    else:
        flash(_("D'accord, votre profil ne sera pas publié sur Facebook."), "ok")
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/") and not (request.form.get("next") or "").startswith("//") else "/me/share-profile")


@bp.route("/me/share-profile", methods=["GET", "POST"])
@login_required
def share_profile():
    """Le membre publie son profil sur la page Facebook d'AfroDate : consentement explicite, modération, puis publication."""
    u = g.user
    if not u["main_photo"]:
        flash(_("Ajoutez et faites approuver une photo de profil avant de publier votre profil."), "error")
        return redirect("/me/profile")
    if request.method == "POST":
        body = (request.form.get("body") or "").strip()[:500]
        if not body:
            flash(_("Le texte est requis."), "error")
        elif re.search(r"\+?\d[\d\s().-]{7,}", body) or re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", body):
            flash(_("N'indiquez aucun numéro de téléphone ni e-mail dans une annonce publique."), "error")
        elif not request.form.get("consent"):
            flash(_("Consentement explicite requis avant publication."), "error")
        else:
            title = f"{u['display_name']} sur AfroDate"[:80]
            ex("INSERT INTO announcements(user_id,title,body,template,slug,status,consent,image,kind,created_at) VALUES(?,?,?,?,?, 'pending', 1, ?, 'profile', ?)",
               (u["id"], title, body, "rose", secrets.token_urlsafe(6), u["main_photo"], now()))
            flash(_("Votre profil est envoyé en modération. Il sera publié sur la page Facebook d'AfroDate après validation."), "ok")
            return redirect(url_for("community.announcements"))
    mine = q("SELECT * FROM announcements WHERE user_id=? AND kind='profile' ORDER BY id DESC LIMIT 5", (u["id"],))
    link = profile_share.profile_url(u) if u["public_profile"] else ""
    return render_template("community/share_profile.html", text=profile_share.profile_text(u), mine=mine, fb=setting("social.facebook", ""), link=link, optin=u["fb_optin"])


@bp.route("/announcements/<int:aid>/<act>", methods=["POST"])
@login_required
def announcement_act(aid, act):
    a = q1("SELECT * FROM announcements WHERE id=? AND user_id=?", (aid, g.user["id"])) or abort(404)
    if act == "submit":
        if not request.form.get("consent"):
            flash(_("Consentement explicite requis avant publication."), "error")
        else:
            ex("UPDATE announcements SET status='pending', consent=1, scheduled_at=? WHERE id=?", ((request.form.get("when") or "").replace("T", " ") + ":00" if request.form.get("when") else None, aid))
            flash(_("Annonce envoyée en modération avant publication."), "ok")
    elif act in ("cancel", "delete"):
        ex("DELETE FROM announcements WHERE id=?" if act == "delete" else "UPDATE announcements SET status='draft', scheduled_at=NULL WHERE id=?", (aid,))
    elif act == "ai":
        try:
            body = ai_run(g.user, "announce", f"Titre : {a['title']}. Détails : {a['body']}")
            ex("UPDATE announcements SET body=? WHERE id=?", (body[:500], aid))
        except AIError as e:
            flash(str(e), "error")
    return redirect(url_for("community.announcements"))


@bp.route("/announcements/<int:aid>/poster.png")
@login_required
def poster(aid):
    a = q1("SELECT * FROM announcements WHERE id=? AND user_id=?", (aid, g.user["id"])) or abort(404)
    return Response(make_poster(a, f"{current_app.config['BASE_URL']}/a/{a['slug']}"), mimetype="image/png", headers={"Content-Disposition": f"inline; filename=annonce-{aid}.png"})


# ---------------------------------------------- régie publicitaire commerçants
@bp.route("/advertise", methods=["GET", "POST"])
@login_required
def advertise():
    need_flag("feature.merchant_ads")
    if request.method == "POST":
        f = request.form
        url = (f.get("url") or "").strip()
        if not url.startswith("https://") or not f.get("title") or not f.get("accept"):
            flash(_("Titre, lien https et acceptation de la charte requis."), "error")
            return redirect(url_for("community.advertise"))
        days = max(1, min(90, f.get("days", type=int) or 7))
        budget = max(1000, f.get("budget", type=int) or 5000)
        img = save_image(request.files.get("banner"), max_side=1200)
        cid = ex("""INSERT INTO campaigns(name,owner_type,owner_id,title,body,image,url,placements,countries,langs,starts_at,ends_at,freq_cap,weight,active,status,budget_xaf,utm_campaign,created_at)
                    VALUES(?,'merchant',?,?,?,?,?,?,?,?,?,?,3,1,1,'pending_payment',?,?,?)""",
                 (f["title"][:60], g.user["id"], f["title"][:80], (f.get("body") or "")[:160], img, url, "discover,feed,gifts", f.get("country") or "", f.get("lang") or "",
                  now(), now(delta_days=days), budget, f"m{g.user['id']}-{secrets.token_hex(2)}", now()))
        flash(_("Campagne créée : réglez-la pour l'envoyer en validation."), "ok")
        return redirect(url_for("community.advertise"))
    rows = q("SELECT * FROM campaigns WHERE owner_type='merchant' AND owner_id=? ORDER BY id DESC", (g.user["id"],))
    return render_template("community/advertise.html", rows=rows, stats=ad_stats(), provs=payments.providers_available(g.user["country_res"], g.user["id"]))


@bp.route("/advertise/<int:cid>/pay", methods=["POST"])
@login_required
def advertise_pay(cid):
    c = q1("SELECT * FROM campaigns WHERE id=? AND owner_id=? AND status='pending_payment'", (cid, g.user["id"])) or abort(404)
    prov = request.form.get("provider", "sandbox")
    if prov not in [p for p, _l in payments.providers_available(g.user["country_res"], g.user["id"])]:
        flash(_("Moyen de paiement indisponible."), "error")
        return redirect(url_for("community.advertise"))
    try:
        p, target = payments.create(g.user, None, prov, request.form.get("operator", ""), payments.validate_msisdn(request.form.get("msisdn")), purpose="ad_campaign", ref_id=cid, amount_xaf=c["budget_xaf"], coins=0)
    except payments.PaymentError as e:
        flash(str(e), "error")
        return redirect(url_for("community.advertise"))
    return redirect(target)


@bp.route("/advertise/<int:cid>/invoice")
@login_required
def invoice(cid):
    c = q1("SELECT * FROM campaigns WHERE id=? AND owner_id=?", (cid, g.user["id"])) or abort(404)
    p = q1("SELECT * FROM payments WHERE purpose='ad_campaign' AND ref_id=? AND status='success' ORDER BY id DESC", (cid,))
    if not p:
        abort(404)
    return render_template("community/invoice.html", c=c, p=p)
