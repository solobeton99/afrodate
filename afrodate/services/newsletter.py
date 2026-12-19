"""Newsletter : notification interne + e-mail (adresses confirmées uniquement) aux membres actifs qui ont accepté les actualités."""
from ..db import audit, ex, now, q
from . import notify


def recipients(country=None, lang=None, goal=None):
    sql, a = "SELECT id, email, email_verified FROM users WHERE status='active' AND newsletter=1 AND role='user' AND COALESCE(is_synthetic,0)=0", []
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
            notify.send_email(u["email"], subject, body)
            m += 1
    audit(admin_id, "broadcast", f"{n} destinataires, {m} e-mails", subject)
    return {"ok": True, "in_app": n, "emails": m}
