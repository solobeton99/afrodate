"""Réseau social avancé : forums, sondages, salons, lives, speed dating, témoignages, abonnements, billetterie."""
import re
import secrets
from datetime import datetime

import segno
from flask import Blueprint, Response, abort, flash, g, jsonify, redirect, render_template, request, url_for

from ..db import audit, ex, flag, now, parse_dt, q, q1, setting_int, val
from ..i18n import _
from ..security import has_perm, login_required, scam_signal, throttle
from ..services import notify, tiers, wallet

bp = Blueprint("social", __name__)
LINK_RE = re.compile(r"https?://|www\.", re.I)


def need(k):
    if not flag(k):
        abort(404)


def is_mod():
    return has_perm(g.user, "moderation")


def _clean(text, n):
    return (text or "").strip()[:n]


def _status_for(text):
    """Modération préalable : liens ou signaux d'arnaque -> en attente de relecture humaine."""
    return "pending" if (LINK_RE.search(text or "") or scam_signal(text)) else "ok"


def _blocked_ids(me):
    return [r[0] for r in q("SELECT blocked_id FROM blocks WHERE user_id=? UNION SELECT user_id FROM blocks WHERE blocked_id=?", (me, me))]


# ------------------------------------------------------------------ forums
@bp.before_request
def _verified_zone():
    """Événements (billets), speed dating, salons et lives : profils vérifiés uniquement (admins exemptés)."""
    p = request.path
    if p.startswith("/lives"):
        abort(404)  # pas de vidéo ni de direct dans AfroDate
    if g.get("user") and (p.startswith(("/rooms", "/lives", "/speed")) or (p.startswith("/events/") and p.endswith("/ticket"))) and not tiers.can_use_verified_zone(g.user):
        flash(_("Cette zone est réservée aux profils vérifiés. Faites vérifier votre photo pour y accéder."), "error")
        return redirect("/me/verify")


@bp.route("/forum")
@login_required
def forum():
    need("feature.forums")
    cats = q("""SELECT c.*, (SELECT COUNT(*) FROM forum_topics t WHERE t.cat_id=c.id AND t.status='ok') n,
                (SELECT MAX(last_at) FROM forum_topics t WHERE t.cat_id=c.id AND t.status='ok') last FROM forum_cats c WHERE c.active=1 ORDER BY c.sort, c.name""")
    return render_template("social/forum.html", cats=cats)


@bp.route("/forum/c/<int:cid>")
@login_required
def forum_cat(cid):
    need("feature.forums")
    cat = q1("SELECT * FROM forum_cats WHERE id=? AND active=1", (cid,)) or abort(404)
    me = g.user["id"]
    topics = q("""SELECT t.*, u.display_name, (SELECT COUNT(*) FROM forum_replies r WHERE r.topic_id=t.id AND r.status='ok') nrep
                  FROM forum_topics t JOIN users u ON u.id=t.user_id WHERE t.cat_id=? AND t.status='ok' AND t.user_id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?)
                  ORDER BY t.pinned DESC, t.last_at DESC LIMIT 60""", (cid, me))
    return render_template("social/forum_cat.html", cat=cat, topics=topics)


@bp.route("/forum/c/<int:cid>/new", methods=["POST"])
@login_required
def forum_new(cid):
    need("feature.forums")
    q1("SELECT 1 FROM forum_cats WHERE id=? AND active=1", (cid,)) or abort(404)
    throttle("forum", 10, 3600, per="user")
    title, body = _clean(request.form.get("title"), 120), _clean(request.form.get("body"), 3000)
    if len(title) < 3 or len(body) < 3:
        flash(_("Titre et message requis."), "error")
        return redirect(url_for("social.forum_cat", cid=cid))
    st = _status_for(title + " " + body)
    tid = ex("INSERT INTO forum_topics(cat_id,user_id,title,body,status,created_at,last_at) VALUES(?,?,?,?,?,?,?)", (cid, g.user["id"], title, body, st, now(), now()))
    flash(_("Sujet envoyé en modération (lien détecté).") if st == "pending" else _("Sujet publié."), "ok")
    return redirect(url_for("social.forum_topic", tid=tid) if st == "ok" else url_for("social.forum_cat", cid=cid))


@bp.route("/forum/t/<int:tid>", methods=["GET", "POST"])
@login_required
def forum_topic(tid):
    need("feature.forums")
    t = q1("SELECT t.*, u.display_name FROM forum_topics t JOIN users u ON u.id=t.user_id WHERE t.id=?", (tid,)) or abort(404)
    if t["status"] != "ok" and not (is_mod() or t["user_id"] == g.user["id"]):
        abort(404)
    if request.method == "POST":
        throttle("forum_reply", 30, 3600, per="user")
        if t["locked"]:
            flash(_("Ce sujet est verrouillé."), "error")
        else:
            body = _clean(request.form.get("body"), 2000)
            if body:
                st = _status_for(body)
                ex("INSERT INTO forum_replies(topic_id,user_id,body,status,created_at) VALUES(?,?,?,?,?)", (tid, g.user["id"], body, st, now()))
                if st == "ok":
                    ex("UPDATE forum_topics SET last_at=? WHERE id=?", (now(), tid))
                else:
                    flash(_("Réponse envoyée en modération (lien détecté)."), "info")
        return redirect(url_for("social.forum_topic", tid=tid))
    replies = q("SELECT r.*, u.display_name FROM forum_replies r JOIN users u ON u.id=r.user_id WHERE r.topic_id=? AND r.status='ok' AND r.user_id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?) ORDER BY r.id LIMIT 300",
                (tid, g.user["id"]))
    return render_template("social/forum_topic.html", t=t, replies=replies, mod=is_mod())


@bp.route("/forum/t/<int:tid>/mod", methods=["POST"])
@login_required
def forum_mod(tid):
    if not is_mod():
        abort(403)
    act = request.form.get("act")
    if act in ("pin", "unpin"):
        ex("UPDATE forum_topics SET pinned=? WHERE id=?", (1 if act == "pin" else 0, tid))
    elif act in ("lock", "unlock"):
        ex("UPDATE forum_topics SET locked=? WHERE id=?", (1 if act == "lock" else 0, tid))
    elif act == "hide":
        ex("UPDATE forum_topics SET status='hidden' WHERE id=?", (tid,))
    elif act == "approve":
        ex("UPDATE forum_topics SET status='ok' WHERE id=?", (tid,))
    audit(g.user["id"], "forum." + str(act), f"topic:{tid}")
    return redirect(request.referrer or url_for("social.forum"))


# ------------------------------------------------------------------ sondages
@bp.route("/polls", methods=["GET", "POST"])
@login_required
def polls():
    need("feature.polls")
    me = g.user["id"]
    if request.method == "POST":
        throttle("poll", 5, 3600, per="user")
        question = _clean(request.form.get("question"), 200)
        opts = [_clean(o, 80) for o in request.form.getlist("option") if _clean(o, 80)][:6]
        if len(question) < 5 or len(opts) < 2:
            flash(_("Une question et au moins 2 options sont requises."), "error")
            return redirect(url_for("social.polls"))
        st = _status_for(question + " " + " ".join(opts))
        days = min(max(request.form.get("days", type=int) or 7, 1), 30)
        gid = request.form.get("group", type=int)
        pid = ex("INSERT INTO polls(user_id,group_id,question,closes_at,status,created_at) VALUES(?,?,?,?,?,?)", (me, gid, question, now(delta_days=days), st, now()))
        for o in opts:
            ex("INSERT INTO poll_options(poll_id,label) VALUES(?,?)", (pid, o))
        flash(_("Sondage envoyé en modération (lien détecté).") if st == "pending" else _("Sondage publié."), "ok")
        return redirect(url_for("social.polls"))
    rows = q("SELECT p.*, u.display_name FROM polls p JOIN users u ON u.id=p.user_id WHERE p.status='ok' ORDER BY p.id DESC LIMIT 30")
    data = []
    for p in rows:
        opts = q("SELECT o.*, (SELECT COUNT(*) FROM poll_votes v WHERE v.option_id=o.id) n FROM poll_options o WHERE o.poll_id=? ORDER BY o.id", (p["id"],))
        total = sum(o["n"] for o in opts)
        mine = q1("SELECT option_id FROM poll_votes WHERE poll_id=? AND user_id=?", (p["id"], me))
        data.append(dict(p=p, opts=opts, total=total, mine=mine["option_id"] if mine else None, open=p["closes_at"] > now()))
    groups = q("SELECT gm.group_id id, g.name FROM group_members gm JOIN groups g ON g.id=gm.group_id WHERE gm.user_id=?", (me,))
    return render_template("social/polls.html", data=data, groups=groups)


@bp.route("/polls/<int:pid>/vote", methods=["POST"])
@login_required
def poll_vote(pid):
    need("feature.polls")
    p = q1("SELECT * FROM polls WHERE id=? AND status='ok'", (pid,)) or abort(404)
    oid = request.form.get("option", type=int)
    if p["closes_at"] <= now() or not q1("SELECT 1 FROM poll_options WHERE id=? AND poll_id=?", (oid, pid)):
        flash(_("Vote impossible."), "error")
    else:
        ex("INSERT INTO poll_votes(poll_id,user_id,option_id) VALUES(?,?,?) ON CONFLICT(poll_id,user_id) DO UPDATE SET option_id=excluded.option_id", (pid, g.user["id"], oid))
    return redirect(url_for("social.polls"))


@bp.route("/polls/<int:pid>/delete", methods=["POST"])
@login_required
def poll_delete(pid):
    p = q1("SELECT * FROM polls WHERE id=?", (pid,)) or abort(404)
    if p["user_id"] != g.user["id"] and not is_mod():
        abort(403)
    ex("DELETE FROM poll_votes WHERE poll_id=?", (pid,))
    ex("DELETE FROM poll_options WHERE poll_id=?", (pid,))
    ex("DELETE FROM polls WHERE id=?", (pid,))
    return redirect(url_for("social.polls"))


# ------------------------------------------------------------------ salons
def _room_msgs(rid, after=0):
    return q("""SELECT m.id, m.body, m.created_at, u.display_name, u.id uid FROM room_messages m JOIN users u ON u.id=m.user_id
                WHERE m.room_id=? AND m.status='ok' AND m.id>? AND m.user_id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?) ORDER BY m.id DESC LIMIT 60""", (rid, after, g.user["id"]))[::-1]


@bp.route("/rooms")
@login_required
def rooms():
    need("feature.rooms")
    rows = q("""SELECT r.*, (SELECT COUNT(DISTINCT user_id) FROM room_messages m WHERE m.room_id=r.id AND m.created_at>?) active_now FROM rooms r WHERE r.active=1 ORDER BY r.name""", (now(delta_minutes=-30),))
    return render_template("social/rooms.html", rooms=rows)


@bp.route("/rooms/<int:rid>", methods=["GET", "POST"])
@login_required
def room(rid):
    need("feature.rooms")
    r = q1("SELECT * FROM rooms WHERE id=? AND active=1", (rid,)) or abort(404)
    if request.method == "POST":
        return _room_post(r)
    msgs = _room_msgs(rid)
    return render_template("social/room.html", r=r, msgs=msgs, last=msgs[-1]["id"] if msgs else 0)


def _room_post(r):
    throttle("room", 60, 60, per="user")
    body = _clean(request.form.get("body") or (request.get_json(silent=True) or {}).get("body"), 400)
    last = q1("SELECT created_at FROM room_messages WHERE room_id=? AND user_id=? ORDER BY id DESC LIMIT 1", (r["id"], g.user["id"]))
    lt = parse_dt(last["created_at"]) if last else None
    if lt and (datetime.utcnow() - lt).total_seconds() < (r["slow_seconds"] or 0):
        return jsonify(ok=False, error=_("Mode lent : patientez quelques secondes.")), 429
    if not body:
        return jsonify(ok=False, error="vide"), 400
    # salons publics : aucun lien, aucune demande d'argent
    st = "hidden" if (LINK_RE.search(body) or scam_signal(body)) else "ok"
    ex("INSERT INTO room_messages(room_id,user_id,body,status,created_at) VALUES(?,?,?,?,?)", (r["id"], g.user["id"], body, st, now()))
    if st == "hidden":
        return jsonify(ok=False, error=_("Message refusé : liens et demandes d'argent interdits dans les salons.")), 400
    return jsonify(ok=True)


@bp.route("/rooms/<int:rid>/poll")
@login_required
def room_poll(rid):
    need("feature.rooms")
    q1("SELECT 1 FROM rooms WHERE id=? AND active=1", (rid,)) or abort(404)
    after = request.args.get("after", type=int) or 0
    return jsonify([dict(id=m["id"], uid=m["uid"], name=m["display_name"], body=m["body"], at=m["created_at"][11:16]) for m in _room_msgs(rid, after)])


# ------------------------------------------------------------------ lives
def _embed(url):
    """Seules les plateformes de diffusion autorisées sont intégrées (CSP frame-src)."""
    u = (url or "").strip()
    m = re.match(r"https://(?:www\.)?(?:youtube\.com/(?:watch\?v=|live/|embed/)|youtu\.be/)([\w-]{6,20})", u)
    if m:
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}"
    m = re.match(r"https://(?:www\.)?twitch\.tv/(\w+)$", u)
    if m:
        return f"https://player.twitch.tv/?channel={m.group(1)}&parent={request.host.split(':')[0]}"
    if u.startswith("https://www.facebook.com/plugins/video.php"):
        return u
    return None


@bp.route("/lives")
@login_required
def lives():
    need("feature.lives")
    rows = q("""SELECT l.*, u.display_name FROM lives l JOIN users u ON u.id=l.host_id WHERE l.status IN ('approved','live','ended') AND l.starts_at>? ORDER BY CASE l.status WHEN 'live' THEN 0 ELSE 1 END, l.starts_at""", (now(delta_days=-3),))
    mine = q("SELECT * FROM lives WHERE host_id=? ORDER BY id DESC LIMIT 10", (g.user["id"],))
    return render_template("social/lives.html", rows=rows, mine=mine)


@bp.route("/lives/new", methods=["POST"])
@login_required
def live_new():
    need("feature.lives")
    if not (g.user["photo_verified"] or g.user["identity_verified"] or is_mod()):
        flash(_("Pour animer un live, vérifiez d'abord votre photo."), "error")
        return redirect(url_for("social.lives"))
    throttle("live", 3, 86400, per="user")
    f = request.form
    url = _clean(f.get("stream_url"), 300)
    if url and not _embed(url):
        flash(_("Lien de diffusion non pris en charge (YouTube, Twitch ou Facebook Live)."), "error")
        return redirect(url_for("social.lives"))
    title = _clean(f.get("title"), 100)
    when = (f.get("starts_at") or "").replace("T", " ")
    if not title or len(when) < 16:
        flash(_("Titre et date requis."), "error")
        return redirect(url_for("social.lives"))
    ex("INSERT INTO lives(host_id,title,descr,starts_at,stream_url,status,created_at) VALUES(?,?,?,?,?, 'pending', ?)", (g.user["id"], title, _clean(f.get("descr"), 600), when[:16] + ":00", url, now()))
    flash(_("Live soumis : il sera publié après validation."), "ok")
    return redirect(url_for("social.lives"))


@bp.route("/lives/<int:lid>", methods=["GET", "POST"])
@login_required
def live(lid):
    need("feature.lives")
    l = q1("SELECT l.*, u.display_name FROM lives l JOIN users u ON u.id=l.host_id WHERE l.id=?", (lid,)) or abort(404)
    if l["status"] == "pending" and not (is_mod() or l["host_id"] == g.user["id"]):
        abort(404)
    if request.method == "POST":
        act = request.form.get("act")
        if l["host_id"] == g.user["id"] or is_mod():
            if act == "go" and l["status"] == "approved":
                ex("UPDATE lives SET status='live' WHERE id=?", (lid,))
            elif act == "end":
                ex("UPDATE lives SET status='ended' WHERE id=?", (lid,))
            elif act in ("approve", "reject") and is_mod():
                ex("UPDATE lives SET status=? WHERE id=?", ("approved" if act == "approve" else "rejected", lid))
                audit(g.user["id"], "live." + act, f"live:{lid}")
        if act == "chat":
            throttle("livechat", 40, 60, per="user")
            body = _clean(request.form.get("body"), 300)
            if body and l["status"] == "live" and not LINK_RE.search(body) and not scam_signal(body):
                ex("INSERT INTO live_messages(live_id,user_id,body,created_at) VALUES(?,?,?,?)", (lid, g.user["id"], body, now()))
        return redirect(url_for("social.live", lid=lid))
    msgs = q("SELECT m.*, u.display_name FROM live_messages m JOIN users u ON u.id=m.user_id WHERE live_id=? ORDER BY m.id DESC LIMIT 50", (lid,))[::-1]
    return render_template("social/live.html", l=l, embed=_embed(l["stream_url"]), msgs=msgs, mod=is_mod(), last=msgs[-1]["id"] if msgs else 0)


@bp.route("/lives/<int:lid>/poll")
@login_required
def live_poll(lid):
    need("feature.lives")
    after = request.args.get("after", type=int) or 0
    rows = q("SELECT m.id, m.body, m.created_at, u.display_name FROM live_messages m JOIN users u ON u.id=m.user_id WHERE live_id=? AND m.id>? ORDER BY m.id LIMIT 50", (lid, after))
    return jsonify([dict(id=m["id"], name=m["display_name"], body=m["body"], at=m["created_at"][11:16]) for m in rows])


# ------------------------------------------------------------------ speed dating
def _speed_state(s):
    """Phase déterminée par l'horloge : 'open' (avant), 'live' (manche n), 'ended'."""
    start = parse_dt(s["starts_at"])
    if s["status"] == "cancelled":
        return "cancelled", 0, 0
    if not start:
        return "open", 0, 0
    el = (datetime.utcnow() - start).total_seconds()
    total = s["round_seconds"] * s["rounds"]
    if el < 0:
        return "open", 0, int(-el)
    if el >= total:
        return "ended", 0, 0
    r = int(el // s["round_seconds"])
    return "live", r, int(s["round_seconds"] - el % s["round_seconds"])


def _speed_partner(sid, rnd, uid):
    """Rotation (méthode du cercle) : chaque homme rencontre chaque femme, une manche à la fois."""
    ents = q("SELECT u.id, u.gender FROM speed_entries e JOIN users u ON u.id=e.user_id WHERE e.session_id=? ORDER BY e.user_id", (sid,))
    a = [e["id"] for e in ents if e["gender"] == "man"]
    b = [e["id"] for e in ents if e["gender"] != "man"]
    n = max(len(a), len(b))
    if not n:
        return None
    if uid in a:
        j = (a.index(uid) + rnd) % n
        return b[j] if j < len(b) else None
    if uid in b:
        i = (b.index(uid) - rnd) % n
        return a[i] if i < len(a) else None
    return None


@bp.route("/speed")
@login_required
def speed():
    need("feature.speed_dating")
    rows = q("""SELECT s.*, (SELECT COUNT(*) FROM speed_entries e WHERE e.session_id=s.id) n, (SELECT 1 FROM speed_entries e WHERE e.session_id=s.id AND e.user_id=?) joined
                FROM speed_sessions s WHERE s.status!='cancelled' AND s.starts_at>?"""
             + (" AND s.country=?" if request.args.get("country") else "") + (" AND LOWER(s.city) LIKE ?" if request.args.get("city") else "")
             + (" AND s.lang=?" if request.args.get("lang") else "") + " ORDER BY s.starts_at",
             [g.user["id"], now(delta_days=-1)] + ([request.args["country"]] if request.args.get("country") else [])
             + ([f"%{request.args['city'].lower()}%"] if request.args.get("city") else []) + ([request.args["lang"]] if request.args.get("lang") else []))
    return render_template("social/speed.html", rows=[dict(s=s, state=_speed_state(s)[0]) for s in rows])


@bp.route("/speed/<int:sid>/join", methods=["POST"])
@login_required
def speed_join(sid):
    need("feature.speed_dating")
    s = q1("SELECT * FROM speed_sessions WHERE id=?", (sid,)) or abort(404)
    if _speed_state(s)[0] != "open":
        flash(_("Les inscriptions sont closes."), "error")
    elif q1("SELECT 1 FROM speed_entries WHERE session_id=? AND user_id=?", (sid, g.user["id"])):
        ex("DELETE FROM speed_entries WHERE session_id=? AND user_id=?", (sid, g.user["id"]))
    elif val("SELECT COUNT(*) FROM speed_entries WHERE session_id=?", (sid,)) >= s["capacity"]:
        flash(_("Session complète."), "error")
    elif not g.user["photo_verified"] and not g.user["identity_verified"] and setting_int("speed.require_verified", 1):
        flash(_("Le speed dating est réservé aux profils à photo vérifiée."), "error")
    else:
        ex("INSERT INTO speed_entries(session_id,user_id,joined_at) VALUES(?,?,?)", (sid, g.user["id"], now()))
        flash(_("Inscription confirmée."), "ok")
    return redirect(url_for("social.speed"))


@bp.route("/speed/<int:sid>")
@login_required
def speed_room(sid):
    need("feature.speed_dating")
    s = q1("SELECT * FROM speed_sessions WHERE id=?", (sid,)) or abort(404)
    me = g.user["id"]
    if not q1("SELECT 1 FROM speed_entries WHERE session_id=? AND user_id=?", (sid, me)):
        flash(_("Inscrivez-vous d'abord."), "error")
        return redirect(url_for("social.speed"))
    state, rnd, left = _speed_state(s)
    partner = _speed_partner(sid, rnd, me) if state == "live" else None
    p = q1("SELECT id, display_name, main_photo, birthdate, city, country_res, bio FROM users WHERE id=?", (partner,)) if partner else None
    msgs = q("SELECT * FROM speed_msgs WHERE session_id=? AND round=? AND ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?)) ORDER BY id", (sid, rnd, me, partner, partner, me)) if partner else []
    results = []
    if state == "ended":
        for c in q("SELECT to_id FROM speed_choices WHERE session_id=? AND from_id=? AND interested=1", (sid, me)):
            if q1("SELECT 1 FROM speed_choices WHERE session_id=? AND from_id=? AND to_id=? AND interested=1", (sid, c["to_id"], me)):
                results.append(q1("SELECT id, display_name, main_photo FROM users WHERE id=?", (c["to_id"],)))
    return render_template("social/speed_room.html", s=s, state=state, rnd=rnd, left=left, p=p, msgs=msgs, results=results, partner=partner)


@bp.route("/speed/<int:sid>/say", methods=["POST"])
@login_required
def speed_say(sid):
    need("feature.speed_dating")
    s = q1("SELECT * FROM speed_sessions WHERE id=?", (sid,)) or abort(404)
    state, rnd, _left = _speed_state(s)
    partner = _speed_partner(sid, rnd, g.user["id"]) if state == "live" else None
    body = _clean(request.form.get("body"), 300)
    if partner and body and not LINK_RE.search(body) and not scam_signal(body):
        throttle("speedmsg", 40, 60, per="user")
        ex("INSERT INTO speed_msgs(session_id,round,from_id,to_id,body,created_at) VALUES(?,?,?,?,?,?)", (sid, rnd, g.user["id"], partner, body, now()))
    return redirect(url_for("social.speed_room", sid=sid))


@bp.route("/speed/<int:sid>/choose", methods=["POST"])
@login_required
def speed_choose(sid):
    need("feature.speed_dating")
    s = q1("SELECT * FROM speed_sessions WHERE id=?", (sid,)) or abort(404)
    me = g.user["id"]
    to = request.form.get("to", type=int)
    state, rnd, _left = _speed_state(s)
    # on ne peut choisir qu'une personne réellement rencontrée pendant la session
    met = state in ("live", "ended") and any(_speed_partner(sid, r, me) == to for r in range(0, rnd + 1 if state == "live" else s["rounds"]))
    if met:
        yes = 1 if request.form.get("interested") == "1" else 0
        ex("INSERT INTO speed_choices(session_id,from_id,to_id,interested) VALUES(?,?,?,?) ON CONFLICT(session_id,from_id,to_id) DO UPDATE SET interested=excluded.interested", (sid, me, to, yes))
        if yes and q1("SELECT 1 FROM speed_choices WHERE session_id=? AND from_id=? AND to_id=? AND interested=1", (sid, to, me)):
            for a, b in ((me, to), (to, me)):
                ex("INSERT OR IGNORE INTO likes(from_id,to_id,created_at) VALUES(?,?,?)", (a, b, now()))
            notify.send(to, "match", name=g.user["display_name"], link=f"/messages/{me}")
            notify.send(me, "match", name=q1("SELECT display_name FROM users WHERE id=?", (to,))["display_name"], link=f"/messages/{to}")
            flash(_("C'est un match ! Vous pouvez maintenant discuter."), "ok")
    return redirect(url_for("social.speed_room", sid=sid))


# ------------------------------------------------------------------ témoignages
@bp.route("/testimonials", methods=["GET", "POST"])
def testimonials():
    need("feature.testimonials")
    if request.method == "POST":
        if not g.user:
            return redirect(url_for("auth.login"))
        throttle("testi", 2, 86400, per="user")
        body = _clean(request.form.get("body"), 1500)
        if len(body) < 40:
            flash(_("Racontez votre histoire en quelques phrases (40 caractères minimum)."), "error")
        else:
            ex("INSERT INTO testimonials(user_id,partner_name,body,since,status,created_at) VALUES(?,?,?,?, 'pending', ?)",
               (g.user["id"], _clean(request.form.get("partner_name"), 60), body, _clean(request.form.get("since"), 20), now()))
            flash(_("Merci ! Votre témoignage sera publié après vérification par notre équipe."), "ok")
        return redirect(url_for("social.testimonials"))
    rows = q("SELECT t.*, u.display_name FROM testimonials t JOIN users u ON u.id=t.user_id WHERE t.status='approved' ORDER BY t.id DESC LIMIT 40")
    return render_template("social/testimonials.html", rows=rows)


# ------------------------------------------------------------------ abonnements
@bp.route("/follow/<int:uid>", methods=["POST"])
@login_required
def follow(uid):
    me = g.user["id"]
    if uid == me or not q1("SELECT 1 FROM users WHERE id=? AND status='active'", (uid,)) or uid in _blocked_ids(me):
        abort(404)
    if q1("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?", (me, uid)):
        ex("DELETE FROM follows WHERE follower_id=? AND followed_id=?", (me, uid))
    else:
        ex("INSERT INTO follows(follower_id,followed_id) VALUES(?,?)", (me, uid))
    return redirect(request.referrer or url_for("me.profile", uid=uid))


# ------------------------------------------------------------------ billetterie
def _ticket_code():
    return "AFD-" + secrets.token_hex(4).upper()


def _event_official(e):
    o = q1("SELECT role FROM users WHERE id=?", (e["organizer_id"],))
    return bool(o and o["role"] in ("admin", "moderator"))


@bp.route("/events/<int:eid>/ticket", methods=["POST"])
@login_required
def ticket_buy(eid):
    """Réservation / billet. Gratuit : billet immédiat. Payant : AfroCoins (événements officiels) ou lien de paiement de l'organisateur."""
    need("feature.events")
    e = q1("SELECT * FROM events WHERE id=? AND status='approved'", (eid,)) or abort(404)
    me = g.user["id"]
    if e["invite_only"] and not q1("SELECT 1 FROM event_invites WHERE event_id=? AND user_id=?", (eid, me)) and e["organizer_id"] != me:
        abort(403)
    if q1("SELECT 1 FROM tickets WHERE event_id=? AND user_id=? AND status='valid'", (eid, me)):
        flash(_("Vous avez déjà un billet."), "info")
        return redirect(url_for("social.tickets"))
    sold = val("SELECT COALESCE(SUM(qty),0) FROM tickets WHERE event_id=? AND status='valid'", (eid,))
    if e["capacity"] and sold >= e["capacity"]:
        flash(_("Événement complet."), "error")
        return redirect(url_for("community.events"))
    price = e["price_xaf"] or 0
    paid = 0
    if price:
        if _event_official(e):
            import math
            coins = math.ceil(price / (wallet.coin_value_xaf() or 1))
            try:
                wallet.spend_coins(me, int(coins), "ticket", eid, f"ticket:{eid}:{me}", e["title"])
                paid = int(coins)
            except wallet.InsufficientFunds:
                flash(_("Solde AfroCoins insuffisant."), "error")
                return redirect(url_for("shop.wallet_page"))
        elif e["pay_link"]:
            return redirect(e["pay_link"])
        else:
            flash(_("Billetterie indisponible pour cet événement."), "error")
            return redirect(url_for("community.events"))
    ex("INSERT INTO tickets(event_id,user_id,qty,price_xaf,code,paid_coins,created_at) VALUES(?,?,1,?,?,?,?)", (eid, me, price, _ticket_code(), paid, now()))
    ex("INSERT OR IGNORE INTO event_rsvps(event_id,user_id) VALUES(?,?)", (eid, me))
    flash(_("Billet confirmé."), "ok")
    return redirect(url_for("social.tickets"))


@bp.route("/me/tickets")
@login_required
def tickets():
    need("feature.events")
    rows = q("SELECT t.*, e.title, e.starts_at, e.city FROM tickets t JOIN events e ON e.id=t.event_id WHERE t.user_id=? ORDER BY e.starts_at DESC", (g.user["id"],))
    return render_template("social/tickets.html", rows=rows)


@bp.route("/me/tickets/<code>/qr.svg")
@login_required
def ticket_qr(code):
    t = q1("SELECT * FROM tickets WHERE code=? AND user_id=?", (code, g.user["id"])) or abort(404)
    import io
    buf = io.BytesIO()
    segno.make(t["code"], error="m").save(buf, kind="svg", scale=6)
    return Response(buf.getvalue(), mimetype="image/svg+xml")


@bp.route("/events/<int:eid>/manage", methods=["GET", "POST"])
@login_required
def event_manage(eid):
    need("feature.events")
    e = q1("SELECT * FROM events WHERE id=?", (eid,)) or abort(404)
    if e["organizer_id"] != g.user["id"] and not is_mod():
        abort(403)
    if request.method == "POST":
        act = request.form.get("act")
        if act == "checkin":
            t = q1("SELECT * FROM tickets WHERE code=? AND event_id=?", ((request.form.get("code") or "").strip().upper(), eid))
            if not t or t["status"] != "valid":
                flash(_("Billet invalide."), "error")
            elif t["checked_in_at"]:
                flash(_("Billet déjà utilisé."), "error")
            else:
                ex("UPDATE tickets SET checked_in_at=? WHERE id=?", (now(), t["id"]))
                flash(_("Entrée validée."), "ok")
        elif act == "invite":
            for raw in re.split(r"[,\s]+", request.form.get("who", "")):
                u = q1("SELECT id FROM users WHERE (referral_code=? OR email=?) AND status='active'", (raw.strip(), raw.strip().lower())) if raw.strip() else None
                if u and u["id"] != g.user["id"]:
                    ex("INSERT OR IGNORE INTO event_invites(event_id,user_id,invited_by,created_at) VALUES(?,?,?,?)", (eid, u["id"], g.user["id"], now()))
                    notify.send(u["id"], "invite", name=e["title"], link="/events")
            flash(_("Invitations envoyées."), "ok")
        elif act == "invite_only":
            ex("UPDATE events SET invite_only=? WHERE id=?", (1 if request.form.get("v") == "1" else 0, eid))
        return redirect(url_for("social.event_manage", eid=eid))
    att = q("SELECT t.*, u.display_name FROM tickets t JOIN users u ON u.id=t.user_id WHERE t.event_id=? ORDER BY t.id", (eid,))
    inv = q("SELECT i.*, u.display_name FROM event_invites i JOIN users u ON u.id=i.user_id WHERE i.event_id=?", (eid,))
    return render_template("social/event_manage.html", e=e, att=att, inv=inv)
