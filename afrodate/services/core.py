"""Services métier : profils, compatibilité, badges, publicités, IA."""
import json
import random
import re
import secrets
from datetime import date, datetime
from urllib.parse import urlencode, urlparse, urlunparse, parse_qsl

from flask import current_app, request

from ..db import ex, now, parse_dt, q, q1, setting, setting_int, val
from . import wallet

# ------------------------------------------------------------------- profils
def age_of(birthdate):
    try:
        b = datetime.strptime(birthdate, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    t = date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


COMMUNITIES = [("african", "Africain(e) du continent"), ("afro_american", "Afro-américain(e)"), ("afro_brazilian", "Afro-brésilien(ne)"),
               ("afro_caribbean", "Afro-caribéen(ne)"), ("afro_latino", "Afro-latino(a)"), ("afro_european", "Afro-européen(ne)"), ("other", "Autre")]
COMMUNITY_LABEL = dict(COMMUNITIES)
PROFILE_FIELDS = ["display_name", "birthdate", "gender", "seeking", "country_origin", "country_res", "city", "profession",
                  "education", "marital", "languages", "height", "interests", "bio", "goal", "main_photo"]


def completion(u):
    done = sum(1 for f in PROFILE_FIELDS if u[f] not in (None, "", 0))
    return int(100 * done / len(PROFILE_FIELDS))


def is_online(u):
    if not u["show_online"] or not u["last_seen"]:
        return False
    d = parse_dt(u["last_seen"])
    return bool(d and (datetime.utcnow() - d).total_seconds() < 300)


def is_boosted(u):
    return bool(u["boost_until"] and u["boost_until"] > now())


def csv_set(s):
    return {x.strip().lower() for x in (s or "").split(",") if x.strip()}


def compatibility(a, b):
    """Score 0-100 : centres d'intérêt, objectif, langues, âge, pays. Pure transparence, aucune donnée sensible."""
    score, wsum = 0, 0
    ia, ib = csv_set(a["interests"]), csv_set(b["interests"])
    if ia and ib:
        score += 35 * len(ia & ib) / max(1, min(len(ia), len(ib)))
    wsum += 35
    if a["goal"] and a["goal"] == b["goal"]:
        score += 25
    wsum += 25
    la, lb = csv_set(a["languages"]), csv_set(b["languages"])
    if la and lb and la & lb:
        score += 15
    wsum += 15
    aa, ab = age_of(a["birthdate"]), age_of(b["birthdate"])
    if aa and ab:
        score += max(0, 15 - abs(aa - ab) * 1.5)
    wsum += 15
    if a["country_res"] and a["country_res"] == b["country_res"]:
        score += 10
    elif a["diaspora"] and b["diaspora"]:
        score += 6
    wsum += 10
    return int(100 * score / wsum)


# ------------------------------------------------------------------- badges
def user_badges(uid):
    return q("""SELECT b.* FROM user_badges ub JOIN badges b ON b.id=ub.badge_id
                WHERE ub.user_id=? AND b.active=1 AND (ub.expires_at IS NULL OR ub.expires_at>?) ORDER BY b.category, b.sort""", (uid, now()))


def grant_badge(uid, code, days=None):
    b = q1("SELECT * FROM badges WHERE code=?", (code,))
    if not b:
        return False
    exp = now(delta_days=days) if days else None
    had = q1("SELECT 1 FROM user_badges WHERE user_id=? AND badge_id=?", (uid, b["id"]))
    ex("INSERT INTO user_badges(user_id,badge_id,expires_at,created_at) VALUES(?,?,?,?) ON CONFLICT(user_id,badge_id) DO UPDATE SET expires_at=excluded.expires_at",
       (uid, b["id"], exp, now()))
    if not had:
        from .notify import send
        send(uid, "badge", name=b["name"], link="/badges")
    return True


def revoke_badge(uid, code):
    b = q1("SELECT id FROM badges WHERE code=?", (code,))
    if b:
        ex("DELETE FROM user_badges WHERE user_id=? AND badge_id=?", (uid, b["id"]))


def refresh_badges(uid):
    """Badges automatiques gratuits, de vérification et de générosité (jamais achetables)."""
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        return
    for flagname, code in (("phone_verified", "phone_verified"), ("photo_verified", "photo_verified"), ("identity_verified", "identity_verified")):
        (grant_badge if u[flagname] else revoke_badge)(uid, code)
    if completion(u) >= 90:
        grant_badge(uid, "profile_complete")
    if u["diaspora"]:
        grant_badge(uid, "diaspora")
    if u["goal"] == "serious":
        grant_badge(uid, "serious")
    if u["goal"] == "marriage":
        grant_badge(uid, "marriage")
    d = parse_dt(u["created_at"])
    if d and (datetime.utcnow() - d).days < 14:
        grant_badge(uid, "new_member")
    if d and (datetime.utcnow() - d).days >= 180:
        grant_badge(uid, "loyal")
    if u["birthdate"] and u["birthdate"][5:] == date.today().strftime("%m-%d"):
        grant_badge(uid, "birthday", days=1)
    spent = val("SELECT COALESCE(SUM(price*1.0),0) FROM gift_sends WHERE from_id=? AND status='accepted'", (uid,)) * wallet.coin_value_xaf()
    for b in q("SELECT * FROM badges WHERE category='generosity' AND active=1 ORDER BY threshold_xaf"):
        if spent >= b["threshold_xaf"]:
            grant_badge(uid, b["code"])


# ----------------------------------------------------------------- publicités
def _csv(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def pick_ad(placement, country=None, lang=None, seen=None):
    """Rotation pondérée. Ciblage UNIQUEMENT par pays/langue/emplacement (jamais de données intimes)."""
    t = now()
    cands = []
    for c in q("SELECT * FROM campaigns WHERE active=1 AND status='approved' AND (starts_at IS NULL OR starts_at='' OR starts_at<=?) AND (ends_at IS NULL OR ends_at='' OR ends_at>=?)", (t, t)):
        if placement not in _csv(c["placements"]):
            continue
        if _csv(c["countries"]) and country and country not in _csv(c["countries"]):
            continue
        if _csv(c["langs"]) and lang and lang not in _csv(c["langs"]):
            continue
        if seen is not None and c["freq_cap"] and seen.get(str(c["id"]), 0) >= c["freq_cap"]:
            continue
        cands.append(c)
    if not cands:
        return None
    return random.choices(cands, weights=[max(1, c["weight"]) for c in cands])[0]


def ad_click_url(c, placement, click_id):
    return f"/ad/{c['id']}/click?pl={placement}&cid={click_id}"


def with_utm(url, c, placement, click_id):
    p = urlparse(url)
    qs = dict(parse_qsl(p.query))
    qs.update({"utm_source": "afrodate", "utm_medium": "banner", "utm_campaign": c["utm_campaign"] or f"c{c['id']}",
               "utm_content": placement, "afd_click": click_id})
    return urlunparse(p._replace(query=urlencode(qs)))


def ad_stats(cid=None):
    where, a = ("WHERE campaign_id=?", (cid,)) if cid else ("", ())
    rows = q(f"SELECT campaign_id, kind, COUNT(*) n, COALESCE(SUM(value_xaf),0) v FROM ad_events {where} GROUP BY campaign_id, kind", a)
    out = {}
    for r in rows:
        d = out.setdefault(r["campaign_id"], {"imp": 0, "click": 0, "signup": 0, "shop": 0, "sale": 0, "value": 0})
        d[r["kind"]] = r["n"]
        if r["kind"] == "sale":
            d["value"] += r["v"]
    for d in out.values():
        d["ctr"] = round(100 * d["click"] / d["imp"], 2) if d["imp"] else 0
    return out


# ------------------------------------------------------------------------ IA
DEFAULT_AI = [
    ("bio", "Description de profil", "Rédige une description de profil de rencontre sincère, chaleureuse et respectueuse (80 mots max) à partir des informations fournies. N'invente aucun fait."),
    ("spell", "Correction orthographique", "Corrige l'orthographe et la grammaire du texte sans changer le sens ni le ton. Réponds uniquement avec le texte corrigé."),
    ("opener", "Premiers messages", "Propose 3 premiers messages courts, respectueux et personnalisés pour entamer la conversation. Jamais de demande d'argent."),
    ("translate", "Traduction des messages", "Traduis fidèlement le message vers la langue demandée. Réponds uniquement avec la traduction."),
    ("topics", "Sujets de discussion", "Propose 5 sujets de discussion légers pour mieux se connaître."),
    ("coach", "Coach de communication amoureuse", "Tu es un coach bienveillant. Donne des conseils concrets et honnêtes pour communiquer respectueusement. Ne manipule jamais."),
    ("letter", "Lettre d'amour", "Écris une lettre d'amour sincère et élégante, que l'utilisateur enverra lui-même en son nom."),
    ("poem", "Poème", "Écris un court poème romantique original."),
    ("card", "Carte romantique", "Écris un court message de carte romantique (30 mots max)."),
    ("gift", "Suggestions de cadeaux", "Suggère 5 idées de cadeaux virtuels ou réels adaptées à la situation décrite."),
    ("dates", "Idées de rendez-vous", "Propose 5 idées de rendez-vous adaptées à la ville et au budget décrits, avec prudence (lieux publics)."),
    ("announce", "Annonce sociale", "Rédige une annonce de rencontre attractive, respectueuse, sans aucune coordonnée privée."),
]


class AIError(Exception):
    pass


def ai_run(user, feature, prompt, lang_hint=""):
    import urllib.request
    f = q1("SELECT * FROM ai_features WHERE code=?", (feature,))
    if not f or not f["enabled"]:
        raise AIError("Cette fonctionnalité IA est désactivée.")
    key = setting("ai.openrouter_key", "") or current_app.config.get("OPENROUTER_API_KEY", "")
    if not key:
        raise AIError("L'IA n'est pas encore configurée par l'administrateur.")
    used = val("SELECT COUNT(*) FROM ai_usage WHERE user_id=? AND feature=? AND created_at>=?", (user["id"], feature, now(delta_days=-1)))
    cost = 0
    if used >= f["daily_free"]:
        if f["coin_cost"] <= 0:
            raise AIError("Quota quotidien gratuit atteint.")
        try:
            wallet.spend_coins(user["id"], f["coin_cost"], "ai", 0, f"ai:{user['id']}:{secrets.token_hex(6)}", feature)
        except wallet.InsufficientFunds:
            raise AIError(f"Quota gratuit atteint : {f['coin_cost']} AfroCoins requis.")
        cost = f["coin_cost"]
    budget = float(setting("ai.monthly_budget_usd", 0) or 0)
    if budget and val("SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage WHERE created_at>=?", (now(delta_days=-30),)) >= budget:
        raise AIError("Budget IA mensuel atteint.")
    sysmsg = (f["system_prompt"] or "") + (f" Réponds en {lang_hint}." if lang_hint else "") + " N'usurpe jamais l'identité d'un membre."
    models = [m for m in (f["model"], f["fallback_model"]) if m]
    last = None
    for m in models or ["openai/gpt-4o-mini"]:
        body = json.dumps({"model": m, "messages": [{"role": "system", "content": sysmsg}, {"role": "user", "content": prompt[:3000]}], "max_tokens": 500}).encode()
        req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=body, method="POST",
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                data = json.loads(r.read().decode())
            text = data["choices"][0]["message"]["content"].strip()
            tok = data.get("usage", {}).get("total_tokens", 0)
            ex("INSERT INTO ai_usage(user_id,feature,coins,tokens,created_at) VALUES(?,?,?,?,?)", (user["id"], feature, cost, tok, now()))
            return text
        except Exception as e:  # noqa
            last = e
    raise AIError(f"Service IA indisponible ({last}).")


def user_style(u):
    """Classes CSS et couleur issues des options premium actives (cadres, thèmes, animations, badge premium)."""
    if not u:
        return "", ""
    cls, color = [], ""
    for r in q("SELECT code, kind FROM user_items WHERE user_id=? AND expires_at>?", (u["id"], now())):
        if r["kind"] in ("frame", "theme", "animation"):
            cls.append(r["code"].replace("_", "-"))
        elif r["kind"] == "color" and u["profile_color"]:
            color = u["profile_color"]
    if u["premium_tier"] and u["premium_until"] and u["premium_until"] > now():
        cls.append("tier-" + u["premium_tier"].replace("_", "-"))
    return " ".join(cls), color
