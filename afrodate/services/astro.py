"""Signe astrologique à partir de la date de naissance (divertissement, pas de la science)."""
from datetime import datetime

SIGNS = [("Capricorne", "terre", (12, 22), (1, 19), "♑"), ("Verseau", "air", (1, 20), (2, 18), "♒"), ("Poissons", "eau", (2, 19), (3, 20), "♓"), ("Bélier", "feu", (3, 21), (4, 19), "♈"),
         ("Taureau", "terre", (4, 20), (5, 20), "♉"), ("Gémeaux", "air", (5, 21), (6, 20), "♊"), ("Cancer", "eau", (6, 21), (7, 22), "♋"), ("Lion", "feu", (7, 23), (8, 22), "♌"),
         ("Vierge", "terre", (8, 23), (9, 22), "♍"), ("Balance", "air", (9, 23), (10, 22), "♎"), ("Scorpion", "eau", (10, 23), (11, 21), "♏"), ("Sagittaire", "feu", (11, 22), (12, 21), "♐")]
GLYPH = {n: g for n, _e, _a, _b, g in SIGNS}


def sign_of(bd):
    """(nom, élément) ou None."""
    try:
        d = datetime.strptime(bd, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    md = (d.month, d.day)
    for n, el, a, b, _g in SIGNS:
        if a <= b and a <= md <= b or a > b and (md >= a or md <= b):
            return n, el
    return None


def zodiac(bd):
    """(glyphe, nom) pour l'affichage, ou None."""
    s = sign_of(bd)
    return (GLYPH[s[0]], s[0]) if s else None
