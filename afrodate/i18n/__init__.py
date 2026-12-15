"""Internationalisation : le français est la langue source (clé = texte français).
Les chaînes absentes d'une langue retombent sur l'anglais puis sur le français."""
from flask import g, request, session

from .translations import TR

LANGS = [("fr", "Français"), ("en", "English"), ("pt", "Português"), ("pt-BR", "Português (Brasil)"),
         ("es", "Español"), ("ar", "العربية"), ("sw", "Kiswahili")]
CODES = [c for c, _ in LANGS]
RTL = {"ar"}
LOCALE_NUM = {"fr": (" ", ","), "en": (",", "."), "pt": (" ", ","), "pt-BR": (".", ","), "es": (".", ","), "ar": (",", "."), "sw": (",", ".")}


def best_lang():
    if getattr(g, "user", None) and g.user["lang"] in CODES:
        return g.user["lang"]
    if session.get("lang") in CODES:
        return session["lang"]
    # Français par défaut : la langue du navigateur n'est plus utilisée, seul le choix explicite compte.
    return "fr"


def current_lang():
    return getattr(g, "lang", "fr")


def _(text, **kw):
    lang = current_lang()
    chain = [lang] + (["pt"] if lang == "pt-BR" else []) + ["en"]
    out = text
    for c in chain:
        v = TR.get(c, {}).get(text)
        if v:
            out = v
            break
    if lang == "fr":
        out = text
    return out.format(**kw) if kw else out


def fmt_num(n, lang=None):
    lang = lang or current_lang()
    th, dec = LOCALE_NUM.get(lang, (" ", ","))
    s = f"{int(round(n)):,}".replace(",", th)
    return s
