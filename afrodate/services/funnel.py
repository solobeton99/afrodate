"""Entonnoir de conversion : chaque étape de l'inscription, de l'accueil au premier message.

Vie privée : on n'enregistre JAMAIS ce que la personne tape (ni e-mail, ni prénom, ni mot de passe, ni document).
Un évènement = un nom d'étape, un identifiant de visiteur anonyme, le pays, l'appareil, le navigateur, la provenance et,
pour les erreurs, un CODE d'erreur (ex. « password_short »), jamais la valeur saisie.
"""
import json
import re
from datetime import datetime, timedelta

from flask import g, request, session

from ..db import ex, now, q, q1, val

# (clé, libellé, explication) dans l'ordre du parcours
STEPS = [
    ("homepage_view", "Accueil vu"),
    ("signup_button_clicked", "Bouton d'inscription touché"),
    ("register_page_view", "Page d'inscription vue"),
    ("registration_started", "Formulaire commencé"),
    ("registration_submitted", "Formulaire envoyé"),
    ("registration_completed", "Compte créé"),
    ("onboarding_started", "Profil commencé"),
    ("onboarding_completed", "Profil de base terminé"),
    ("first_photo_uploaded", "Première photo envoyée"),
    ("first_message_sent", "Premier message envoyé"),
]
SIDE = [("registration_error", "Erreur d'inscription"), ("email_verified", "E-mail confirmé"), ("offline_page_view", "Vraie coupure de connexion")]
LABEL = dict(STEPS + SIDE)
EVENTS = set(LABEL)
CLIENT_EVENTS = {"signup_button_clicked", "registration_started", "offline_page_view"}  # seuls évènements acceptés depuis le navigateur

ERROR_LABEL = {
    "email_missing": "E-mail manquant", "email_invalid": "E-mail invalide", "phone_invalid": "Téléphone invalide", "password_short": "Mot de passe trop court",
    "name_missing": "Prénom manquant", "birth_invalid": "Date de naissance invalide", "underage": "Moins de 18 ans", "terms": "Conditions non acceptées",
    "exists": "Compte déjà existant", "limit": "Limite anti-abus", "session": "Session expirée", "bot": "Robot probable", "google_inapp": "Google refusé dans l'appli Facebook/Instagram",
    "google_failed": "Échec Google",
}

# ------------------------------------------------------------------ navigateur intégré
_INAPP = [(re.compile(r"FBAN|FBAV|FB_IAB|FBIOS|\[FB", re.I), "Facebook (intégré)"), (re.compile(r"Instagram", re.I), "Instagram (intégré)"),
          (re.compile(r"musical_ly|BytedanceWebview|TikTok|Trill", re.I), "TikTok (intégré)"), (re.compile(r"Snapchat", re.I), "Snapchat (intégré)"),
          (re.compile(r"\bLine/", re.I), "Line (intégré)"), (re.compile(r"; wv\)", re.I), "Navigateur intégré")]


def inapp_of(ua):
    """Nom du navigateur intégré à une appli (Facebook, Instagram…) ou None. Google y refuse la connexion : règle de Google, pas un bug."""
    for rx, name in _INAPP:
        if rx.search(ua or ""):
            return name
    return None


def browser_of(ua):
    ua = ua or ""
    n = inapp_of(ua)
    if n:
        return n
    for k, v in (("SamsungBrowser", "Samsung Internet"), ("Edg", "Edge"), ("OPR", "Opera"), ("Opera", "Opera"), ("UCBrowser", "UC Browser"), ("Firefox", "Firefox"),
                 ("CriOS", "Chrome"), ("Chrome", "Chrome"), ("Safari", "Safari")):
        if k in ua:
            return v
    return "autre"


# ------------------------------------------------------------------ provenance (première visite)
def attribution():
    """Provenance d'origine de la visite. Sans elle, une inscription venue d'une publicité apparaissait en « direct »,
    car les paramètres UTM disparaissent dès que le visiteur passe de l'accueil au formulaire."""
    from .webstats import host_of
    a = request.args
    ref = host_of(request.referrer)
    ext = ref if ref and ref not in request.host else ""
    if a.get("utm_source") or a.get("utm_campaign"):
        cur = dict(s=(a.get("utm_source") or ext or "campagne")[:80], m=(a.get("utm_medium") or "")[:40], c=(a.get("utm_campaign") or "")[:80], t=(a.get("utm_content") or "")[:80])
    elif ext:
        cur = dict(s=ext[:80], m="", c="", t="")
    else:
        cur = None
    old = session.get("src")
    if cur and cur != old:
        session["src"] = cur
        session.permanent = True
    return cur or old or dict(s="direct", m="", c="", t="")


# ------------------------------------------------------------------ enregistrement
def record(event, vid=None, user_id=None, detail=None):
    """Enregistre une étape. Ne bloque jamais la page : toute erreur est avalée."""
    if event not in EVENTS:
        return False
    try:
        from .. import _device, _is_bot
        from ..security import client_ip
        from . import webstats
        ua = request.headers.get("User-Agent", "")
        if _is_bot(ua):
            return False
        vid = vid or request.cookies.get("vid") or g.get("new_vid")
        uid = user_id or (g.user["id"] if g.get("user") else None)
        if not vid:
            vid = f"u{uid}" if uid else None
        if not vid:
            return False
        src = attribution()
        ex("INSERT INTO funnel_events(event,vid,user_id,country,device,browser,source,medium,utm,content,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
           (event, vid[:40], uid, webstats.country_of(request.headers, client_ip()), _device(ua), browser_of(ua), src["s"], src["m"] or None, src["c"] or None, src["t"] or None,
            (str(detail)[:60] if detail else None), now()))
        return True
    except Exception:  # noqa
        return False


def once(event, user_id, detail=None):
    """Étape comptée une seule fois par membre (première photo, premier message…)."""
    try:
        u = q1("SELECT is_synthetic, email, role FROM users WHERE id=?", (user_id,))
        if not u or u["is_synthetic"] or u["role"] != "user" or (u["email"] or "").endswith("@demo.afrodate.org") or session.get("imp_admin"):
            return False
        if q1("SELECT 1 FROM funnel_events WHERE event=? AND user_id=? LIMIT 1", (event, user_id)):
            return False
    except Exception:  # noqa
        return False
    return record(event, user_id=user_id, detail=detail)


def errors(codes):
    for c in dict.fromkeys(codes):
        record("registration_error", detail=c)


# ------------------------------------------------------------------ rapport
FILTERS = [("country", "country"), ("device", "device"), ("browser", "browser"), ("source", "source"), ("utm", "utm"), ("medium", "medium")]


def _period(days, start, end):
    fmt = "%Y-%m-%d"
    try:
        s = datetime.strptime(start, fmt) if start else None
        e = datetime.strptime(end, fmt) + timedelta(days=1) if end else None
    except (TypeError, ValueError):
        s = e = None
    if not e:
        e = datetime.utcnow() + timedelta(seconds=1)
    if not s or s >= e:
        s = e - timedelta(days=days)
    return s.strftime("%Y-%m-%d %H:%M:%S"), e.strftime("%Y-%m-%d %H:%M:%S")


def report(days=7, start="", end="", **flt):
    """Entonnoir complet : visiteurs uniques par étape, conversion depuis l'accueil, passage et abandon d'une étape à l'autre."""
    try:
        days = max(1, min(365, int(days or 7)))
    except (TypeError, ValueError):
        days = 7
    S, E = _period(days, start, end)
    w, a = ["created_at>=?", "created_at<?"], [S, E]
    active = {}
    for k, col in FILTERS:
        v = str(flt.get(k) or "").strip()[:80]
        if v:
            v = v.upper() if k == "country" else v
            active[k] = v
            w.append(f"{col}=?")
            a.append(v)
    W = " AND ".join(w)
    cnt = {r["event"]: (r["u"], r["n"]) for r in q(f"SELECT event, COUNT(DISTINCT vid) u, COUNT(*) n FROM funnel_events WHERE {W} GROUP BY event", a)}
    top = cnt.get("homepage_view", (0, 0))[0]
    steps, prev = [], None
    for k, label in STEPS:
        u, n = cnt.get(k, (0, 0))
        steps.append(dict(key=k, label=label, visitors=u, events=n, of_home=_pct(u, top), of_prev=None if prev is None else _pct(u, prev), lost=None if prev is None else max(0, prev - u),
                          drop=None if prev is None or not prev else round(max(0.0, 100 - 100 * u / prev), 1)))
        prev = u
    done = cnt.get("registration_completed", (0, 0))[0]
    # visiteurs uniques entrés par n'importe quelle porte (accueil ou formulaire en direct)
    entries = val(f"SELECT COUNT(DISTINCT vid) FROM funnel_events WHERE {W} AND event IN ('homepage_view','register_page_view')", a) or 0
    cuts = {}
    for k, col in FILTERS[:5]:
        rows = q(f"""SELECT COALESCE({col},'') k, COUNT(DISTINCT CASE WHEN event IN ('homepage_view','register_page_view') THEN vid END) v,
                     COUNT(DISTINCT CASE WHEN event='register_page_view' THEN vid END) r, COUNT(DISTINCT CASE WHEN event='registration_completed' THEN vid END) c
                     FROM funnel_events WHERE {W} GROUP BY {col} ORDER BY v DESC LIMIT 15""", a)
        cuts[k] = [dict(key=r["k"], visitors=r["v"], register=r["r"], completed=r["c"], conv=_pct(r["c"], r["v"])) for r in rows if r["v"] or r["c"]]
    errs = [dict(code=r["d"], label=ERROR_LABEL.get(r["d"], r["d"] or "autre"), n=r["n"], visitors=r["u"]) for r in
            q(f"SELECT detail d, COUNT(*) n, COUNT(DISTINCT vid) u FROM funnel_events WHERE {W} AND event='registration_error' GROUP BY detail ORDER BY n DESC LIMIT 20", a)]
    daily = [dict(day=r["d"], home=r["h"], completed=r["c"]) for r in
             q(f"""SELECT substr(created_at,1,10) d, COUNT(DISTINCT CASE WHEN event='homepage_view' THEN vid END) h, COUNT(DISTINCT CASE WHEN event='registration_completed' THEN vid END) c
                   FROM funnel_events WHERE {W} GROUP BY d ORDER BY d""", a)]
    first = val("SELECT MIN(created_at) FROM funnel_events")
    return dict(days=days, start=S, end=E, filters=active, steps=steps, entries=entries, completed=done, conversion=_pct(done, entries), cuts=cuts, errors=errs, daily=daily,
                offline=dict(zip(("visitors", "events"), cnt.get("offline_page_view", (0, 0)))), email_verified=cnt.get("email_verified", (0, 0))[0], since=first)


def _pct(x, y):
    return round(100 * x / y, 1) if y else 0.0
