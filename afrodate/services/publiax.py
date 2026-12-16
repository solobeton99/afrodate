"""Envoi d'une publication à l'API Publiax configurée en admin (Admin › Intégrations).

Règle d'Alain : toute publication passe par Publiax ; après envoi, on rapporte le statut RÉEL.
Un 5xx (ex. 502) ou un délai dépassé = « incertain » : la publication part souvent malgré l'erreur,
donc on ne renvoie JAMAIS automatiquement ; il faut d'abord vérifier sur Facebook / Publiax.
"""
import json
import urllib.error
import urllib.request

from ..db import setting


def configured():
    return all(setting(k, "") for k in ("publiax.api_url", "publiax.api_key", "publiax.publish_path", "publiax.payload_template"))


def send(text, link, image_url):
    """Renvoie (statut, http, extrait_réponse) avec statut ∈ {accepted, uncertain, failed, not_configured}."""
    if not configured():
        return "not_configured", None, "Publiax non configuré (Admin › Intégrations)."
    tpl = setting("publiax.payload_template", "")
    if "{link}" not in tpl:
        tpl = tpl.replace("{text}", "{text}\\n{link}", 1)
    body = (tpl.replace("{text}", json.dumps(text)[1:-1]).replace("{link}", link).replace("{image}", image_url).replace("{destinations}", setting("publiax.destinations", "")))
    req = urllib.request.Request(setting("publiax.api_url", "").rstrip("/") + setting("publiax.publish_path", ""), data=body.encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + setting("publiax.api_key", "")})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return "accepted", r.status, r.read().decode("utf-8", "replace")[:300]
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
        return ("uncertain" if e.code >= 500 else "failed"), e.code, txt
    except Exception as e:  # délai dépassé, coupure : la requête a pu partir
        return "uncertain", None, str(e)[:300]
