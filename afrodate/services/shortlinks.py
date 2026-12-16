"""Liens courts internes : https://<domaine>/s/<code> -> URL longue (comptage des clics)."""
import secrets

from flask import current_app

from ..db import ex, now, q1, setting

ALPHA = "abcdefghjkmnpqrstuvwxyz23456789"


def enabled():
    return setting("shortlink.enabled", "1") != "0"


def base():
    return (setting("shortlink.base", "") or current_app.config["BASE_URL"]).rstrip("/")


def shorten(url, created_by=None, code=None):
    """Crée (ou réutilise) le lien court d'une URL. Désactivé => renvoie l'URL d'origine."""
    if not enabled() or not url.startswith(("http://", "https://")):
        return url
    r = q1("SELECT code FROM short_links WHERE url=?", (url,))
    if r and not code:
        return f"{base()}/s/{r['code']}"
    code = (code or "").strip()
    if code:
        if not code.replace("-", "").replace("_", "").isalnum() or len(code) > 40 or q1("SELECT 1 FROM short_links WHERE code=?", (code,)):
            raise ValueError("Code invalide ou déjà utilisé.")
    else:
        while True:
            code = "".join(secrets.choice(ALPHA) for _ in range(6))
            if not q1("SELECT 1 FROM short_links WHERE code=?", (code,)):
                break
    ex("INSERT INTO short_links(code,url,created_by,created_at) VALUES(?,?,?,?)", (code, url, created_by, now()))
    return f"{base()}/s/{code}"
