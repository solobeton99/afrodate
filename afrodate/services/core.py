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
def sim_wall(a_id, b_id):
    """Isolation du laboratoire : un compte synthétique et un vrai membre ne peuvent jamais interagir."""
    r = q("SELECT id, COALESCE(is_synthetic,0) s FROM users WHERE id IN (?,?)", (a_id, b_id))
    return len(r) == 2 and r[0]["s"] != r[1]["s"]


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
    """Progression globale « Compléter mon profil » (moyenne des 8 catégories)."""
    from .profilecomplete import overall
    return overall(u)


def is_online(u):
    if not u["show_online"] or not u["last_seen"]:
        return False
    d = parse_dt(u["last_seen"])
    return bool(d and (datetime.utcnow() - d).total_seconds() < 300)


def is_boosted(u):
    return bool(u["boost_until"] and u["boost_until"] > now())


def csv_set(s):
    return {x.strip().lower() for x in (s or "").split(",") if x.strip()}


def _xget(u):
    from .profilecomplete import get_x
    return get_x(u)


def _lst(v):
    return set(v) if isinstance(v, list) else {t for t in (v or "").split(",") if t}


def _eq(a, b):
    return None if not a or not b else (1.0 if a == b else 0.0)


def _near(a, b, order):
    if a not in order or b not in order:
        return None
    return max(0.0, 1 - abs(order.index(a) - order.index(b)) / max(1, len(order) - 1))


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _kids(a, b):
    """Souhait d'enfants compatible ? yes/no/maybe."""
    if not a or not b:
        return None
    if "maybe" in (a, b):
        return 0.6
    return 1.0 if a == b else 0.0


def _in_range(u, other):
    a = age_of(other["birthdate"])
    lo, hi = u["pref_age_min"], u["pref_age_max"]
    if not a or not lo or not hi:
        return None
    return 1.0 if lo <= a <= hi else max(0.0, 1 - min(abs(a - lo), abs(a - hi)) / 10)


def compat_breakdown(a, b):
    """Critères de compatibilité (0-100 ou None si non évaluables) + score global.
    Uniquement les réponses que les DEUX personnes ont renseignées ; estimation, pas une garantie."""
    xa, xb = _xget(a), _xget(b)
    ra, rb = _lst(xa.get("relation_types")), _lst(xb.get("relation_types"))
    intent = None
    if ra and rb:
        intent = len(ra & rb) / max(1, min(len(ra), len(rb)))
    elif a["goal"] and b["goal"]:
        intent = 1.0 if a["goal"] == b["goal"] else 0.0
    kids_a = None if xa.get("accept_kids") != "no" or xb.get("has_kids") != "yes" else 0.0
    kids_b = None if xb.get("accept_kids") != "no" or xa.get("has_kids") != "yes" else 0.0
    values = _avg([_near(xa.get("religion_importance"), xb.get("religion_importance"), ["very", "little", "none"]),
                   _kids(xa.get("want_kids"), xb.get("want_kids")), _kids(xa.get("ready_marry"), xb.get("ready_marry")), kids_a, kids_b,
                   _avg([_eq(a["religion"].strip().lower(), b["religion"].strip().lower()) if a["religion"] and b["religion"] else None])])
    ia, ib = csv_set(a["interests"]), csv_set(b["interests"])
    interests = min(1.0, 1.4 * len(ia & ib) / max(1, min(len(ia), len(ib)))) if ia and ib else None
    life = _avg([_near(xa.get("smoke"), xb.get("smoke"), ["never", "sometimes", "regular"]), _near(xa.get("alcohol"), xb.get("alcohol"), ["never", "sometimes", "regular"]),
                 _near(xa.get("sport"), xb.get("sport"), ["often", "sometimes", "never"]), _eq(xa.get("outing"), xb.get("outing")) if "both" not in (xa.get("outing"), xb.get("outing")) else 0.8 if xa.get("outing") and xb.get("outing") else None,
                 _eq(xa.get("personality"), xb.get("personality"))])
    mutual = [_in_range(a, b), _in_range(b, a)]
    for me_, ot in ((a, b), (b, a)):
        xm = _xget(me_)
        pc = xm.get("pref_countries") or []
        if pc and "WORLD" not in pc and ot["country_res"]:
            mutual.append(1.0 if ot["country_res"] in pc else 0.0)
        pd = xm.get("pref_distance")
        if pd == "city" and me_["city"] and ot["city"]:
            mutual.append(1.0 if me_["city"].lower() == ot["city"].lower() else 0.0)
        elif pd == "country" and me_["country_res"] and ot["country_res"]:
            mutual.append(1.0 if me_["country_res"] == ot["country_res"] else 0.0)
    prefs = _avg(mutual)
    crit = dict(intent=intent, values=values, interests=interests, life=life, prefs=prefs)
    W = dict(intent=25, values=20, interests=20, life=15, prefs=20)
    have = {k: v for k, v in crit.items() if v is not None}
    if have:
        score = int(100 * sum(W[k] * v for k, v in have.items()) / sum(W[k] for k in have))
    else:  # anciens profils : objectif, langues, âge, pays
        sc, ws = 0, 0
        la, lb = csv_set(a["languages"]), csv_set(b["languages"])
        sc += 15 if la and lb and la & lb else 0
        ws += 15
        aa, ab = age_of(a["birthdate"]), age_of(b["birthdate"])
        sc += max(0, 15 - abs(aa - ab) * 1.5) if aa and ab else 0
        ws += 15
        sc += 10 if a["country_res"] and a["country_res"] == b["country_res"] else (6 if a["diaspora"] and b["diaspora"] else 0)
        ws += 10
        score = int(100 * sc / ws)
    return dict(score=score, parts={k: (None if v is None else int(round(100 * v))) for k, v in crit.items()})


def compatibility(a, b):
    return compat_breakdown(a, b)["score"]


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
    from .profilecomplete import claim_rewards
    claim_rewards(uid)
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
    where, a = ("WHERE campaign_id=? AND COALESCE(click_id,'') NOT LIKE 'sim-%'", (cid,)) if cid else ("WHERE COALESCE(click_id,'') NOT LIKE 'sim-%'", ())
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
    for m in models or [setting("ai.default_model", "") or "openai/gpt-4o-mini"]:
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
