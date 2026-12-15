"""Compléter mon profil : lecture/écriture des réponses, progression par catégorie, récompenses promo (jamais convertibles en cash)."""
import json

from ..db import ex, q, q1, val
from ..profilespec import INTERESTS, LANGS, REWARDS, SECTIONS
from . import wallet

SEC = {s["key"]: s for s in SECTIONS}


def get_x(u):
    try:
        d = json.loads(u["extra"] or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa
        return {}


def read(u, f, x=None):
    """Valeur brute d'un champ : str, int ou liste."""
    x = x if x is not None else get_x(u)
    kind, store = f["kind"], f["store"]
    if kind == "agerange":
        return (u["pref_age_min"], u["pref_age_max"])
    k = store.split(":", 1)[1]
    v = u[k] if store.startswith("col:") else x.get(k)
    if kind in ("langs", "chips") and store.startswith("col:"):
        return [s for s in (v or "").split(",") if s]
    if kind in ("multi", "chips-text", "countries", "langs") and not isinstance(v, list):
        return [s for s in (v or "").split(",") if s] if isinstance(v, str) else []
    return v


def fraction(f, v):
    """0..1 : degré de renseignement d'un champ requis."""
    if f["kind"] == "agerange":
        return 1.0 if v and v[0] and v[1] else 0.0
    if isinstance(v, list):
        need = f.get("min_pick", 1)
        return min(1.0, len(v) / need)
    return 1.0 if v not in (None, "", 0) else 0.0


def section_progress(u, key, x=None):
    """Pourcentage (0-100) d'une catégorie. Les champs facultatifs (opt) ne comptent jamais."""
    s = SEC[key]
    x = x if x is not None else get_x(u)
    if key == "media":
        items = media_items(u)
        return int(100 * sum(1 for i in items if i["done"]) / len(items))
    req = [f for f in s["fields"] if not f.get("opt")]
    fr = [fraction(f, read(u, f, x)) for f in req]
    if s.get("min_filled"):
        n = sum(1 for v in fr if v >= 1)
        return int(100 * min(1.0, n / s["min_filled"]))
    return int(100 * sum(fr) / len(fr)) if fr else 0


def media_items(u):
    """Photos et confiance. L'identité n'est JAMAIS requise ; une présentation OU une vérification suffit."""
    nphotos = val("SELECT COUNT(*) FROM photos WHERE user_id=? AND private=0 AND status='ok'", (u["id"],)) if u["id"] else 0
    return [
        dict(label="Photo principale", done=bool(u["main_photo"])),
        dict(label="Au moins une photo supplémentaire", done=nphotos >= 2),
        dict(label="Présentation vocale ou vidéo, ou téléphone / selfie vérifié", done=bool(u["voice_file"] or u["video_file"] or u["phone_verified"] or u["photo_verified"])),
    ]


def all_progress(u):
    x = get_x(u)
    return [(s["key"], section_progress(u, s["key"], x)) for s in SECTIONS]


def overall(u):
    p = all_progress(u)
    return int(sum(v for _, v in p) / len(p))


def claim_rewards(uid):
    """Crédite les paliers atteints (idempotent). Retourne le total d'AfroCoins nouvellement crédités."""
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        return 0
    pct, got = overall(u), 0
    for th, amt in REWARDS:
        if pct >= th and wallet.grant_promo(uid, amt, "profile", th, f"profile:{th}:{uid}", f"Profil complété à {th} %"):
            got += amt
    if pct >= 100:
        from .core import grant_badge
        grant_badge(uid, "profile_complete")
    return got


def parse_value(f, form):
    """Lit un champ du formulaire → valeur à stocker (None = ne rien écrire)."""
    n = f["name"]
    kind = f["kind"]
    if kind == "agerange":
        a, b = form.get("age_min", ""), form.get("age_max", "")
        a = int(a) if a.isdigit() and 18 <= int(a) <= 99 else 18
        b = int(b) if b.isdigit() and 18 <= int(b) <= 99 else 99
        return (min(a, b), max(a, b))
    if kind in ("multi", "chips", "chips-text", "langs", "countries"):
        if f.get("opts"):
            allowed = {k for k, _ in f["opts"]}
        elif kind == "chips":
            allowed = {k for k, _i, _l in INTERESTS}
        elif kind == "langs":
            allowed = set(LANGS)
        elif kind == "countries":
            allowed = {r["code"] for r in q("SELECT code FROM countries")} | {"WORLD"}
        else:
            allowed = None
        vals = []
        for v in form.getlist(n):
            if (allowed is None or v in allowed) and v not in vals and len(v) <= 40:
                vals.append(v)
        return vals
    v = (form.get(n) or "").strip()
    if kind == "num":
        return int(v) if v.isdigit() and f["min"] <= int(v) <= f["max"] else None
    if kind in ("select", "pills"):
        return v if v in {k for k, _ in f["opts"]} else None
    if kind == "community":
        from .core import COMMUNITY_LABEL
        return v if v in COMMUNITY_LABEL else None
    return v[: f.get("max", 80)] or None


def save_section(u, key, form):
    s = SEC[key]
    x = get_x(u)
    sets, args = [], []
    for f in s["fields"]:
        v = parse_value(f, form)
        if f["kind"] == "agerange":
            sets += ["pref_age_min=?", "pref_age_max=?"]
            args += [v[0], v[1]]
            continue
        store = f["store"]
        k = store.split(":", 1)[1]
        if store.startswith("col:"):
            sets.append(f"{k}=?")
            args.append(",".join(v) if isinstance(v, list) else v)
        else:
            if v in (None, "", []):
                x.pop(k, None)
            else:
                x[k] = v
    sets.append("extra=?")
    args.append(json.dumps(x, ensure_ascii=False))
    args.append(u["id"])
    ex(f"UPDATE users SET {', '.join(sets)} WHERE id=?", tuple(args))
    return claim_rewards(u["id"])


def suggest_intro(u):
    """Brouillon de présentation construit UNIQUEMENT à partir des réponses de l'utilisateur (aucun fait inventé, aucun appel externe)."""
    from ..profilespec import INTERESTS
    from .core import age_of
    x = get_x(u)
    lab = {k: l for k, _e, l in INTERESTS}
    bits = []
    a = age_of(u["birthdate"])
    who = f"Je m'appelle {u['display_name'].split(' (')[0]}" + (f", j'ai {a} ans" if a else "") + (f" et je vis à {u['city']}" if u["city"] else "") + "."
    bits.append(who)
    per = {"calm": "calme", "sociable": "sociable", "romantic": "romantique", "reserved": "réservé(e)", "adventurous": "aventurier(ère)"}.get(x.get("personality"))
    if per:
        bits.append(f"Je me décris comme une personne {per}.")
    if u["profession"]:
        bits.append(f"Je travaille comme {u['profession']}.")
    ints = [lab[i].lower() for i in (u["interests"] or "").split(",") if i in lab][:4]
    if ints:
        bits.append("J'aime " + ", ".join(ints[:-1]) + (" et " if len(ints) > 1 else "") + ints[-1] + ".")
    rel = {"serious": "une relation sérieuse", "marriage": "le mariage", "longterm": "une relation à long terme", "friendship": "une amitié", "meet": "de nouvelles rencontres", "distance": "une relation à distance", "casual": "une relation sans engagement"}
    rt = [rel[r] for r in x.get("relation_types", []) if r in rel][:2]
    if rt:
        bits.append("Je cherche " + " et ".join(rt) + ".")
    return " ".join(bits)
