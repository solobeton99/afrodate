"""Bouton d'aide flottant, formulaire de contact (= ticket avec numéro, e-mail et lien de suivi), administration des tickets et de la base d'aide."""
from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for

from ..db import audit, ex, now, q, q1, val
from ..security import EMAIL_RE, login_required, needs, throttle
from ..services import support

bp = Blueprint("helpdesk", __name__)


# ------------------------------------------------------------- bouton d'aide
@bp.route("/help/ask", methods=["POST"])
@login_required
def help_ask():
    throttle("helpask", 30, 3600, per="user")
    question = ((request.get_json(silent=True) or {}).get("q") or request.form.get("q") or "").strip()[:400]
    if len(question) < 3:
        return jsonify(ok=False), 400
    text, link = support.answer(g.user, question, {"fr": "français", "en": "English", "pt": "português", "es": "español", "ar": "العربية", "sw": "Kiswahili"}.get(g.get("lang", "fr"), ""))
    support.log_question(g.user["id"], question, bool(text))
    if text:
        return jsonify(ok=True, answer=text, link=link or None)
    return jsonify(ok=True, answer=None)


@bp.route("/help/ticket", methods=["POST"])
@login_required
def help_ticket():
    """Le bouton d'aide ne sait pas répondre : la question devient un ticket (même système que le formulaire de contact)."""
    throttle("helpticket", 5, 3600, per="user")
    d = request.get_json(silent=True) or {}
    body = (d.get("q") or "").strip()[:1500]
    if len(body) < 3 or not g.user["email"]:
        return jsonify(ok=False, error="vide"), 400
    t = support.create_ticket(body[:80], body, g.user["email"], g.user["display_name"], g.user["id"], source="aide")
    return jsonify(ok=True, ref=t["ref"], url=f"/ticket/{t['ref']}")


# ------------------------------------------------------------- contact / tickets
@bp.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        throttle("contact", 5, 3600)
        f = request.form
        if f.get("website"):  # piège à robots
            return redirect(url_for("helpdesk.contact"))
        email = (g.user["email"] if g.user else (f.get("email") or "")).strip()
        subject, body = (f.get("subject") or "").strip()[:100], (f.get("body") or "").strip()[:3000]
        if not EMAIL_RE.match(email) or len(subject) < 3 or len(body) < 5:
            flash("Renseignez une adresse e-mail valide, un sujet et un message.", "error")
            return render_template("support/contact.html", f=f), 400
        t = support.create_ticket(subject, body, email, (g.user["display_name"] if g.user else f.get("name") or ""), g.user["id"] if g.user else None)
        session.setdefault("tickets", [])
        return redirect(url_for("helpdesk.ticket", ref=t["ref"], t=t["token"], new=1))
    return render_template("support/contact.html", f={})


@bp.route("/support", methods=["GET"])
def support_old():
    return redirect(url_for("helpdesk.tickets") if g.get("user") else url_for("helpdesk.contact"))


@bp.route("/tickets")
@login_required
def tickets():
    rows = q("SELECT * FROM support_tickets WHERE user_id=? ORDER BY updated_at DESC", (g.user["id"],))
    return render_template("support/list.html", rows=rows)


def _ticket_or_404(ref):
    t = q1("SELECT * FROM support_tickets WHERE ref=?", (ref,)) or abort(404)
    owner = g.get("user") and t["user_id"] == g.user["id"]
    staff = g.get("user") and __import__("afrodate.security", fromlist=["has_perm"]).has_perm(g.user, "support")
    if not (owner or staff or (request.args.get("t") and request.args["t"] == t["token"])):
        abort(404)
    return t, bool(staff)


@bp.route("/ticket/<ref>", methods=["GET", "POST"])
def ticket(ref):
    t, staff = _ticket_or_404(ref)
    if request.method == "POST":
        throttle("ticketreply", 10, 3600)
        body = (request.form.get("body") or "").strip()
        if body:
            support.add_message(t, "user", body)
            flash("Message ajouté.", "ok")
        return redirect(url_for("helpdesk.ticket", ref=ref, t=request.args.get("t")))
    return render_template("support/ticket.html", t=t, msgs=q("SELECT * FROM support_messages WHERE ticket_id=? ORDER BY id", (t["id"],)), new=request.args.get("new"), link=support.link(t))


# ------------------------------------------------------------- administration
@bp.route("/admin/tickets")
@needs("support")
def admin_tickets():
    st = request.args.get("s", "open")
    rows = q("SELECT * FROM support_tickets" + ("" if st == "all" else " WHERE status!='closed'") + " ORDER BY updated_at DESC LIMIT 200")
    return render_template("admin/tickets.html", rows=rows, st=st)


@bp.route("/admin/tickets/<int:tid>", methods=["GET", "POST"])
@needs("support")
def admin_ticket(tid):
    t = q1("SELECT * FROM support_tickets WHERE id=?", (tid,)) or abort(404)
    if request.method == "POST":
        act = request.form.get("act")
        if act == "close":
            ex("UPDATE support_tickets SET status='closed', updated_at=? WHERE id=?", (now(), tid))
        elif (request.form.get("body") or "").strip():
            support.add_message(t, "staff", request.form["body"].strip())
        audit(g.user["id"], f"ticket.{act or 'reply'}", tid, t["ref"])
        return redirect(url_for("helpdesk.admin_ticket", tid=tid))
    return render_template("admin/ticket.html", t=t, msgs=q("SELECT * FROM support_messages WHERE ticket_id=? ORDER BY id", (tid,)))


@bp.route("/admin/help", methods=["GET", "POST"])
@needs("*")
def admin_help():
    if request.method == "POST":
        act, f = request.form.get("act"), request.form
        if act == "add" and f.get("question") and f.get("answer"):
            ex("INSERT INTO help_articles(question,keywords,answer,link) VALUES(?,?,?,?)", (f["question"][:200], f.get("keywords", "")[:300], f["answer"][:1500], f.get("link", "")[:200]))
        elif act == "delete":
            ex("DELETE FROM help_articles WHERE id=?", (f.get("id", type=int),))
        elif act == "toggle":
            ex("UPDATE help_articles SET active=1-active WHERE id=?", (f.get("id", type=int),))
        return redirect(url_for("helpdesk.admin_help"))
    return render_template("admin/help.html", arts=q("SELECT * FROM help_articles ORDER BY id"),
                           unknown=q("SELECT question, COUNT(*) n, MAX(created_at) last FROM help_log WHERE answered=0 GROUP BY question ORDER BY n DESC, last DESC LIMIT 30"))
