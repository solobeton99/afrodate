"""Newsletter : notification interne + e-mail (adresses confirmées uniquement) aux membres actifs qui ont accepté les actualités."""
from ..db import audit, ex, now, q
from itsdangerous import BadSignature, URLSafeSerializer
from flask import current_app

from . import notify


def _ser():
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="unsub")


def unsub_token(uid):
    return _ser().dumps(int(uid))


def unsub_uid(token):
    try:
        return int(_ser().loads(token))
    except (BadSignature, ValueError, TypeError):
        return None


def unsub_url(uid):
    return f"{current_app.config['BASE_URL']}/unsubscribe/{unsub_token(uid)}"


def footer(lang, uid):
    url = unsub_url(uid)
    if (lang or "fr") == "fr":
        return f"\n\n—\nVous recevez ce message car vous avez accepté de recevoir les actualités d'AfroDate lors de votre inscription.\nSe désinscrire en un clic : {url}"
    return f"\n\n—\nYou are receiving this message because you agreed to receive AfroDate news when you signed up.\nUnsubscribe in one click: {url}"


def email_user(u, subject, body):
    """E-mail de newsletter : lien de désinscription dans le texte et en-têtes List-Unsubscribe (désinscription en un clic)."""
    lang = u["lang"] if "lang" in u.keys() else "fr"
    url = unsub_url(u["id"])
    return notify.send_email(u["email"], subject, body + footer(lang, u["id"]), shorten=False,
                             headers={"List-Unsubscribe": f"<{url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})


def recipients(country=None, lang=None, goal=None):
    sql, a = "SELECT id, email, email_verified, lang FROM users WHERE status='active' AND newsletter=1 AND role='user' AND COALESCE(is_synthetic,0)=0", []
    if country:
        sql += " AND country_res=?"
        a.append(country)
    if lang:
        sql += " AND lang=?"
        a.append(lang)
    if goal:
        sql += " AND (goals LIKE ? OR goal=?)"
        a += [f"%,{goal},%", goal]
    return q(sql, a)


def preview(country=None, lang=None, goal=None):
    rows = recipients(country, lang, goal)
    return {"in_app": len(rows), "email": sum(1 for r in rows if r["email"] and r["email_verified"])}


def send(subject, body, email=True, country=None, lang=None, goal=None, admin_id=None):
    subject, body = (subject or "").strip()[:120], (body or "").strip()[:2000]
    if not subject or not body:
        raise ValueError("objet et message requis")
    n = m = 0
    for u in recipients(country, lang, goal):
        ex("INSERT INTO notifications(user_id,kind,title,body,link,created_at) VALUES(?,?,?,?,?,?)", (u["id"], "announce", subject, body, "/notifications", now()))
        n += 1
        if email and u["email"] and u["email_verified"]:
            email_user(u, subject, body)
            m += 1
    audit(admin_id, "broadcast", f"{n} destinataires, {m} e-mails", subject)
    return {"ok": True, "in_app": n, "emails": m}
