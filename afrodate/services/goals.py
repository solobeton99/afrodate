"""Objectifs de rencontre : un membre peut en choisir plusieurs (amitié, mariage, partenariat…).
Stockage : users.goals = ",a,b," (délimité pour des recherches exactes) ; users.goal = premier choix (compatibilité calcul de score)."""

GOALS = [
    ("friendship", "Amitié", "🤝"), ("dating", "Rencontres", "💬"), ("serious", "Relation sérieuse", "❤️"), ("marriage", "Mariage", "💍"),
    ("partner", "Partenaire de vie", "🏡"), ("travel", "Ami(e) de voyage", "✈️"), ("language", "Échange de langues", "🗣️"),
    ("network", "Réseau professionnel", "💼"), ("community", "Communauté", "🌍"), ("chat", "Discussion", "☕"),
]
KEYS = [g[0] for g in GOALS]
MAX_GOALS = 4


def clean(values):
    """Liste (ou texte 'a,b') -> clés valides, sans doublon, 4 maximum."""
    if isinstance(values, str):
        values = values.split(",")
    out = []
    for v in values or []:
        v = str(v).strip()
        if v in KEYS and v not in out:
            out.append(v)
    return out[:MAX_GOALS]


def encode(keys):
    return ("," + ",".join(keys) + ",") if keys else None


def keys_of(u):
    s = (u["goals"] if "goals" in u.keys() else None) or ""
    ks = clean(s.strip(",")) if s else []
    if not ks and u["goal"] in KEYS:
        ks = [u["goal"]]
    return ks


def of(u):
    """[(emoji, libellé français)] pour l'affichage (le libellé est traduit dans les gabarits)."""
    d = {k: (e, l) for k, l, e in GOALS}
    return [d[k] for k in keys_of(u)]


def save(uid, values):
    from ..db import ex
    ks = clean(values)
    ex("UPDATE users SET goals=?, goal=? WHERE id=?", (encode(ks), ks[0] if ks else None, uid))
    return ks
