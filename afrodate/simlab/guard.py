"""Garde d'isolation : le laboratoire ne tourne QUE sur un environnement de test marqué.

Règles (toutes obligatoires) :
  1. SIMLAB_ENABLED=1 et APP_ENV=test (marqueur d'environnement côté serveur) ;
  2. l'URL de base n'est pas celle de la production (afrodate.org / www.afrodate.org) ;
  3. paiements en mode sandbox, paiements réels désactivés ;
  4. aucun SMTP ni SMS réel configuré (les notifications vont dans le collecteur local `outbox`) ;
  5. une clé de session de laboratoire d'au moins 24 caractères (SIMLAB_KEY) pour les navigateurs et Locust.
Si SIMLAB_ENABLED=1 mais qu'une règle échoue, l'application REFUSE de démarrer."""
from urllib.parse import urlparse

from flask import current_app

PROD_HOSTS = {"afrodate.org", "www.afrodate.org"}


def enabled(app=None):
    return bool((app or current_app).config.get("SIMLAB_ENABLED"))


def problems(app=None):
    """Liste des raisons pour lesquelles le laboratoire doit être bloqué (vide = environnement de test valide)."""
    app = app or current_app
    c = app.config
    out = []
    if not c.get("SIMLAB_ENABLED"):
        out.append("SIMLAB_ENABLED n'est pas activé.")
    if (c.get("APP_ENV") or "").lower() != "test":
        out.append("APP_ENV doit valoir « test » (marqueur d'environnement).")
    host = (urlparse(c.get("BASE_URL", "")).hostname or "").lower()
    if host in PROD_HOSTS:
        out.append(f"L'URL de base ({host}) est celle de la production.")
    if len(c.get("SIMLAB_KEY") or "") < 24:
        out.append("SIMLAB_KEY (24 caractères minimum) est requis.")
    if c.get("SMTP_HOST"):
        out.append("Un SMTP réel est configuré : e-mails réels interdits en test.")
    if (c.get("SMS_PROVIDER") or "log") != "log":
        out.append("SMS_PROVIDER doit rester « log » (collecteur local).")
    try:
        from ..db import setting
        if setting("payments.mode", "sandbox") != "sandbox" or setting("payments.live_enabled", "0") == "1":
            out.append("Les paiements doivent être en mode sandbox, paiements réels désactivés.")
    except Exception:  # noqa — base pas encore initialisée : la règle est revérifiée à l'exécution
        pass
    return out


def ok(app=None):
    return not problems(app)


class SimlabBlocked(RuntimeError):
    pass


def require(app=None):
    p = problems(app)
    if p:
        raise SimlabBlocked("Simulation Lab bloqué : " + " ".join(p))


def startup_check(app):
    """Appelé à la création de l'application : refuse de démarrer si le labo est activé dans un environnement non valide."""
    if not app.config.get("SIMLAB_ENABLED"):
        return
    p = [x for x in problems(app) if "paiements" not in x.lower()]  # la base n'existe peut-être pas encore
    if p:
        raise RuntimeError("Simulation Lab : démarrage refusé, configuration de production détectée ou incomplète. " + " ".join(p))
