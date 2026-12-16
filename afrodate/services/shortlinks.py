"""Liens courts : Short.io (si configuré en admin) sinon lien interne /s/<code>. Évite les accusations de spam (liens longs/suspects).

Short.io : POST https://api.short.io/links, en-tête Authorization = clé API, corps {originalURL, domain}, réponse {shortURL}.
Les liens de sécurité du compte (vérification e-mail, réinitialisation de mot de passe, paiement, admin) ne sont JAMAIS raccourcis :
leur jeton ne doit pas transiter par un service tiers.
"""
import hashlib
import re
import secrets

from flask import current_app

from ..db import ex, now, q1, setting

ALPHA = "abcdefghjkmnpqrstuvwxyz23456789"
URL_RE = re.compile(r"https?://[^\s<>\"')]+")
NEVER = ("/verify", "/reset", "/confirm", "/login", "/dev-login", "/webhooks", "/admin", "/unsubscribe", "/pay", "/checkout", "/wallet", "/api/", "/oauth", "/media/")


def enabled():
    return setting("shortlink.enabled", "1") != "0"


def base():
    return (setting("shortlink.base", "") or current_app.config["BASE_URL"]).rstrip("/")


def shortio_ready():
    return bool(setting("shortio.api_key", "") and setting("shortio.domain", ""))


def _shortio(url):
    """Crée (ou récupère) le lien Short.io. Renvoie None en cas d'échec : l'appelant retombe sur le lien interne."""
    import requests
    r = requests.post("https://api.short.io/links", json={"originalURL": url, "domain": setting("shortio.domain", "").strip(), "allowDuplicates": False},
                      headers={"Authorization": setting("shortio.api_key", ""), "Accept": "application/json", "Content-Type": "application/json"}, timeout=8)
    r.raise_for_status()
    d = r.json()
    return d.get("secureShortURL") or d.get("shortURL")


def is_short(url):
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    dom = (setting("shortio.domain", "") or "").strip().lower()
    return bool(dom and host == dom) or url.startswith(base() + "/s/")


def shorten(url, created_by=None, code=None, force=False):
    """Raccourcit une URL (idempotent, mis en cache). Désactivé / non éligible / erreur => l'URL d'origine ou le lien interne, sans jamais bloquer."""
    if not enabled() or not url.startswith(("http://", "https://")) or is_short(url):
        return url
    path = "/" + (url.split("://", 1)[1].split("/", 1) + [""])[1]
    if not force and any(path.startswith(x) or x in path for x in NEVER):
        return url
    r = q1("SELECT code, ext FROM short_links WHERE url=?", (url,))
    if r and not code:
        return r["ext"] or f"{base()}/s/{r['code']}"
    if shortio_ready() and not code:
        try:
            ext = _shortio(url)
            if ext:
                ex("INSERT INTO short_links(code,url,ext,created_by,created_at) VALUES(?,?,?,?,?)", ("x" + hashlib.sha1(url.encode()).hexdigest()[:10], url, ext, created_by, now()))
                return ext
        except Exception as e:  # noqa  (repli : lien interne)
            current_app.logger.warning("short.io indisponible : %s", e)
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


def shorten_text(text):
    """Raccourcit toutes les URL éligibles d'un texte sortant (e-mail, SMS, publication)."""
    return URL_RE.sub(lambda m: shorten(m.group(0).rstrip(".,;:!?")) + (m.group(0)[len(m.group(0).rstrip(".,;:!?")):]), text or "")
