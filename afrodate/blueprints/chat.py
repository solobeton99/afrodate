import os
import secrets

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, send_from_directory, url_for

from ..db import ex, now, parse_dt, q, q1, setting_int, val
from ..i18n import _
from ..services import safety
from ..security import login_required, save_audio, save_image, scam_signal, throttle
from ..services import funnel, notify, tiers
from ..services.core import is_online, ai_run, AIError

bp = Blueprint("chat", __name__)
STICKERS = ["😍", "😘", "🥰", "😂", "👍", "🙏", "🌹", "💖", "🔥", "🎉", "🤗", "😉"]
REACTIONS = ["❤️", "😂", "👍", "😮", "😢", "🙏"]


def _blocked(a, b):
    from ..services.core import sim_wall
    return bool(q1("SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (a, b, b, a))) or sim_wall(a, b)


def _is_match(a, b):
    return bool(q1("SELECT 1 FROM likes x JOIN likes y ON x.from_id=y.to_id AND x.to_id=y.from_id WHERE x.from_id=? AND x.to_id=?", (a, b)))


def _visible(me):
    return "(m.deleted_all=0 AND NOT (m.sender_id=? AND m.deleted_sender=1))", [me]


def _is_request(me, other_id, fl):
    """Demande de conversation : l'autre a écrit, hors match, sans réponse de ma part et sans acceptation."""
    if fl and (fl["accepted"] or fl["declined"]):
        return False
    if _is_match(me, other_id):
        return False
    return bool(q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=? AND deleted_all=0", (other_id, me))) and not q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=?", (me, other_id))


@bp.route("/messages")
@login_required
def index():
    me = g.user["id"]
    term = (request.args.get("q") or "").strip()
    tab = request.args.get("tab") or ("archives" if request.args.get("archived") == "1" else "inbox")
    archived = tab == "archives"
    rows = q("""SELECT other, MAX(id) mid FROM (
                  SELECT recipient_id other, id FROM messages WHERE sender_id=? AND deleted_sender=0 AND deleted_all=0
                  UNION ALL SELECT sender_id other, id FROM messages WHERE recipient_id=? AND deleted_all=0) t GROUP BY other ORDER BY mid DESC""", (me, me))
    convs, n_requests = [], 0
    for r in rows:
        u = q1("SELECT * FROM users WHERE id=?", (r["other"],))
        if not u or u["status"] == "deleted" or _blocked(me, u["id"]):
            continue
        fl = q1("SELECT * FROM conv_flags WHERE user_id=? AND other_id=?", (me, u["id"]))
        if fl and fl["declined"]:
            continue
        req = _is_request(me, u["id"], fl)
        n_requests += 1 if req else 0
        if tab == "requests" and not req:
            continue
        if tab in ("inbox", "archives") and (req or bool(fl and fl["archived"]) != archived):
            continue
        last = q1("SELECT * FROM messages WHERE id=?", (r["mid"],))
        if term and term.lower() not in (u["display_name"] or "").lower() and not q1(
                "SELECT 1 FROM messages WHERE ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?)) AND deleted_all=0 AND LOWER(body) LIKE ?",
                (me, u["id"], u["id"], me, f"%{term.lower()}%")):
            continue
        unread = val("SELECT COUNT(*) FROM messages WHERE sender_id=? AND recipient_id=? AND read_at IS NULL AND deleted_all=0", (u["id"], me))
        convs.append(dict(u=u, last=last, unread=unread, fav=bool(fl and fl["favorite"]), online=is_online(u), req=req))
    convs.sort(key=lambda c: (not c["fav"], 0))
    return render_template("chat/index.html", convs=convs, term=term, archived=archived, tab=tab, n_requests=n_requests)


@bp.route("/messages/<int:uid>/<act>", methods=["POST"])
@login_required
def request_act(uid, act):
    if act not in ("accept", "decline") or uid == g.user["id"] or not q1("SELECT 1 FROM users WHERE id=?", (uid,)):
        abort(404)
    ex("INSERT INTO conv_flags(user_id,other_id) VALUES(?,?) ON CONFLICT(user_id,other_id) DO NOTHING", (g.user["id"], uid))
    ex("UPDATE conv_flags SET accepted=?, declined=? WHERE user_id=? AND other_id=?", (1 if act == "accept" else 0, 1 if act == "decline" else 0, g.user["id"], uid))
    return redirect(url_for("chat.thread", uid=uid) if act == "accept" else url_for("chat.index", tab="requests"))


def _thread(me, uid, after=0):
    vis, a = _visible(me)
    return q(f"""SELECT m.* FROM messages m WHERE ((m.sender_id=? AND m.recipient_id=?) OR (m.sender_id=? AND m.recipient_id=?)) AND {vis} AND m.id>? ORDER BY m.id""",
             (me, uid, uid, me, *a, after))


@bp.route("/messages/<int:uid>", methods=["GET", "POST"])
@login_required
def thread(uid):
    me = g.user
    other = q1("SELECT * FROM users WHERE id=?", (uid,))
    if not other or other["status"] in ("deleted",) or uid == me["id"] or _blocked(me["id"], uid):
        abort(404)
    if request.method == "POST":
        return _send(me, other)
    ex("UPDATE messages SET read_at=? WHERE sender_id=? AND recipient_id=? AND read_at IS NULL", (now(), uid, me["id"]))
    msgs = _thread(me["id"], uid)
    q_ = (request.args.get("q") or "").strip().lower()
    if q_:
        msgs = [m for m in msgs if q_ in (m["body"] or "").lower()]
    fl = q1("SELECT * FROM conv_flags WHERE user_id=? AND other_id=?", (me["id"], uid))
    return render_template("chat/thread.html", quota=tiers.quota(me), other=other, msgs=msgs, stickers=STICKERS, reactions=REACTIONS, fl=fl, match=_is_match(me["id"], uid), is_req=_is_request(me["id"], uid, fl),
                           online=is_online(other), q=q_, last_id=msgs[-1]["id"] if msgs else 0, render_msg=True)


def _save_video(fs):
    if not fs or not fs.filename or fs.mimetype not in ("video/mp4", "video/webm"):
        return None
    data = fs.read()
    if not data or len(data) > 10 * 1024 * 1024:
        return None
    name = secrets.token_hex(12) + (".mp4" if fs.mimetype == "video/mp4" else ".webm")
    d = os.path.join(current_app.config["UPLOAD_DIR"], "chat")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "wb") as fh:
        fh.write(data)
    return name


def _send(me, other):
    throttle("msg", 60, 60, per="user")
    uid = other["id"]
    f = request.form
    body = (f.get("body") or "").strip()[:2000]
    kind, media = "text", None
    if request.files.get("photo") and request.files["photo"].filename:
        media = save_image(request.files["photo"], subdir="chat", max_side=960, quality=72)  # compressé pour la data mobile
        kind = "photo"
    elif f.get("sticker") in STICKERS:
        kind, body = "sticker", f["sticker"]
    elif f.get("gif", "").startswith("https://") and f["gif"].lower().split("?")[0].endswith(".gif"):
        kind, body = "gif", f["gif"][:300]
    if kind in ("photo", "voice", "video") and not tiers.can_attach(me):
        return _resp({"ok": False, "error": _("Les photos, vocaux et vidéos sont réservés aux profils vérifiés. Faites vérifier votre photo pour en envoyer.")}, 403)
    if kind in ("photo", "voice", "video") and not media:
        return _resp({"ok": False, "error": _("Fichier invalide ou trop volumineux.")}, 400)
    if kind == "text" and not body:
        return _resp({"ok": False, "error": "vide"}, 400)
    # Paliers : nombre de nouvelles conversations par jour (sans photo / photo non vérifiée)
    if not q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=?", (me["id"], uid)) and not q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=?", (uid, me["id"])):
        cap = tiers.cap(me, "convos")
        if cap and tiers.convos_today(me["id"]) >= cap:
            msg = _("Limite du jour atteinte : %(n)s nouvelles conversations. ") % {"n": cap}
            msg += _("Ajoutez une photo pour en envoyer 20 par jour.") if tiers.tier(me) == tiers.NOPHOTO else _("Faites vérifier votre photo pour les débloquer.")
            return _resp({"ok": False, "error": msg, "upgrade": "/me/profile" if tiers.tier(me) == tiers.NOPHOTO else "/me/verify"}, 429)
    # Anti-spam : demandes de conversation — limite de messages sans réponse hors match
    if not _is_match(me["id"], uid):
        replied = q1("SELECT 1 FROM messages WHERE sender_id=? AND recipient_id=?", (uid, me["id"]))
        sent = val("SELECT COUNT(*) FROM messages WHERE sender_id=? AND recipient_id=?", (me["id"], uid))
        if not replied and sent >= setting_int("msg.unanswered_cap", 3):
            return _resp({"ok": False, "error": _("Attendez une réponse avant d'envoyer d'autres messages.")}, 429)
    if kind == "text" and safety.contact_info(body) and safety.must_block_contact(me, uid):
        return _resp({"ok": False, "error": _("Pour votre sécurité, les numéros, liens et pseudos ne peuvent pas être envoyés avant que l'autre personne ait répondu. Utilisez la demande WhatsApp intégrée.")}, 400)
    flagged = 1 if (kind == "text" and scam_signal(body)) else 0
    reply = f.get("reply_to", type=int)
    if reply and not q1("SELECT 1 FROM messages WHERE id=? AND ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?))", (reply, me["id"], uid, uid, me["id"])):
        reply = None
    mid = ex("INSERT INTO messages(sender_id,recipient_id,body,kind,media,reply_to,created_at,flagged) VALUES(?,?,?,?,?,?,?,?)", (me["id"], uid, body, kind, media, reply, now(), flagged))
    funnel.once("first_message_sent", me["id"])
    if flagged:
        ex("INSERT INTO reports(reporter_id,target_type,target_id,reason,detail,created_at) VALUES(0,'message',?,?,?,?)", (mid, "scam_signal", "Signal automatique : demande d'argent suspecte", now()))
        safety.register_scam_flag(me["id"])
    # notification (une seule en attente par conversation, pour ne pas spammer)
    if not q1("SELECT 1 FROM notifications WHERE user_id=? AND kind='message' AND `read`=0 AND link=?", (uid, f"/messages/{me['id']}")):
        notify.send(uid, "message", name=me["display_name"], link=f"/messages/{me['id']}")
    return _resp({"ok": True, "id": mid}, 200, redirect_to=url_for("chat.thread", uid=uid))


def _resp(data, code=200, redirect_to=None):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(data), code
    if not data.get("ok"):
        flash(data.get("error", "Erreur"), "error")
    return redirect(redirect_to or request.referrer or url_for("chat.index"))


@bp.route("/messages/<int:uid>/poll")
@login_required
def poll(uid):
    me = g.user["id"]
    if _blocked(me, uid):
        abort(404)
    after = request.args.get("after", 0, type=int)
    ex("UPDATE messages SET read_at=? WHERE sender_id=? AND recipient_id=? AND read_at IS NULL", (now(), uid, me))
    msgs = _thread(me, uid, after)
    typing = q1("SELECT typing_at FROM conv_flags WHERE user_id=? AND other_id=?", (uid, me))
    t = parse_dt(typing["typing_at"]) if typing and typing["typing_at"] else None
    from datetime import datetime
    is_typing = bool(t and (datetime.utcnow() - t).total_seconds() < 6)
    other = q1("SELECT read_receipts FROM users WHERE id=?", (uid,))
    html = "".join(render_template("partials/msg.html", m=m, me=g.user) for m in msgs)
    seen = [r["id"] for r in q("SELECT id FROM messages WHERE sender_id=? AND recipient_id=? AND read_at IS NOT NULL", (me, uid))] if other and other["read_receipts"] else []
    return jsonify(html=html, last=msgs[-1]["id"] if msgs else after, typing=is_typing, seen=seen[-50:])


@bp.route("/messages/<int:uid>/typing", methods=["POST"])
@login_required
def typing(uid):
    ex("INSERT INTO conv_flags(user_id,other_id,typing_at) VALUES(?,?,?) ON CONFLICT(user_id,other_id) DO UPDATE SET typing_at=excluded.typing_at", (g.user["id"], uid, now()))
    return jsonify(ok=True)


@bp.route("/messages/<int:uid>/flag", methods=["POST"])
@login_required
def flag(uid):
    col = "archived" if request.form.get("what") == "archive" else "favorite"
    ex(f"INSERT INTO conv_flags(user_id,other_id,{col}) VALUES(?,?,1) ON CONFLICT(user_id,other_id) DO UPDATE SET {col}=1-{col}", (g.user["id"], uid))
    return redirect(request.referrer or url_for("chat.index"))


@bp.route("/messages/msg/<int:mid>/react", methods=["POST"])
@login_required
def react(mid):
    m = q1("SELECT * FROM messages WHERE id=? AND (sender_id=? OR recipient_id=?)", (mid, g.user["id"], g.user["id"]))
    if not m:
        abort(404)
    r = request.form.get("r")
    ex("UPDATE messages SET reaction=? WHERE id=?", (r if r in REACTIONS else None, mid))
    return redirect(request.referrer or url_for("chat.index"))


@bp.route("/messages/msg/<int:mid>/delete", methods=["POST"])
@login_required
def delete(mid):
    m = q1("SELECT * FROM messages WHERE id=? AND sender_id=?", (mid, g.user["id"]))
    if not m:
        abort(404)
    if request.form.get("all"):
        ex("UPDATE messages SET deleted_all=1, body='', media=NULL WHERE id=?", (mid,))
    else:
        ex("UPDATE messages SET deleted_sender=1 WHERE id=?", (mid,))
    return redirect(request.referrer or url_for("chat.index"))


@bp.route("/messages/msg/<int:mid>/translate", methods=["POST"])
@login_required
def translate(mid):
    m = q1("SELECT * FROM messages WHERE id=? AND (sender_id=? OR recipient_id=?) AND deleted_all=0", (mid, g.user["id"], g.user["id"]))
    if not m or m["kind"] != "text":
        abort(404)
    try:
        return jsonify(ok=True, text=ai_run(g.user, "translate", m["body"], lang_hint=g.lang))
    except AIError as e:
        return jsonify(ok=False, error=str(e)), 400


@bp.route("/messages/media/<int:mid>")
@login_required
def media(mid):
    m = q1("SELECT * FROM messages WHERE id=? AND (sender_id=? OR recipient_id=?) AND deleted_all=0 AND media IS NOT NULL", (mid, g.user["id"], g.user["id"]))
    if not m or ".." in m["media"]:
        abort(404)
    r = send_from_directory(os.path.join(current_app.config["UPLOAD_DIR"], "chat"), m["media"])
    r.headers["Cache-Control"] = "private, max-age=3600"
    return r
