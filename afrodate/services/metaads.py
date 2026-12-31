"""Publicités Facebook / Instagram : Pixel (navigateur) + API Conversions (serveur), uniquement après accord du visiteur.

- Rien n'est chargé ni envoyé tant que l'identifiant du Pixel n'est pas renseigné ET que la personne n'a pas accepté.
- CompleteRegistration part seulement quand un vrai compte existe (18 ans vérifiés, conditions acceptées).
- Le navigateur et le serveur envoient le même event_id : Meta ne compte l'inscription qu'une fois.
- Seules données transmises : e-mail haché (SHA-256), pays haché, IP, navigateur, cookies _fbp/_fbc. Jamais le genre, les préférences, la photo ni le profil.
- Aucun budget publicitaire n'est lu ni modifié ici.
"""
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import request, session

from ..db import ex, now, q, setting

COOKIE = "ads_ok"


def pixel_id():
    p = (setting("meta.pixel_id", "") or "").strip()
    return p if p.isdigit() else ""


def capi_ready():
    return bool(pixel_id() and setting("meta.capi_token", ""))


def consent():
    """'1' accepté, '0' refusé, None pas encore répondu."""
    v = request.cookies.get(COOKIE)
    return v if v in ("0", "1") else None


def _h(v):
    return hashlib.sha256(str(v).strip().lower().encode()).hexdigest()


def registration_completed(uid, email, country=None):
    """À appeler une seule fois, juste après la création réelle du compte."""
    if not pixel_id() or consent() != "1":
        return None
    eid = f"reg-{uid}-{secrets.token_hex(6)}"
    session["fbq_reg"] = eid
    if capi_ready():
        from ..security import client_ip
        ud = {"client_ip_address": client_ip(), "client_user_agent": request.headers.get("User-Agent", "")[:400], "external_id": [_h(f"afrodate-{uid}")]}
        if email:
            ud["em"] = [_h(email)]
        if country:
            ud["country"] = [_h(country)]
        for c, k in (("_fbp", "fbp"), ("_fbc", "fbc")):
            if request.cookies.get(c):
                ud[k] = request.cookies[c][:200]
        ev = {"event_name": "CompleteRegistration", "event_time": int(time.time()), "event_id": eid, "action_source": "website",
              "event_source_url": request.host_url.rstrip("/") + "/register", "user_data": ud}
        ex("INSERT INTO capi_queue(event_id,payload,status,tries,created_at) VALUES(?,?,'pending',0,?)", (eid, json.dumps(ev), now()))
    return eid


def pop_browser_event():
    return session.pop("fbq_reg", None)


def _post(events):
    url = f"https://graph.facebook.com/{setting('meta.api_version', '') or 'v25.0'}/{pixel_id()}/events"
    body = {"data": json.dumps(events), "access_token": setting("meta.capi_token", "")}
    code = (setting("meta.test_event_code", "") or "").strip()
    if code:
        body["test_event_code"] = code
    with urllib.request.urlopen(urllib.request.Request(url, data=urllib.parse.urlencode(body).encode()), timeout=8) as r:
        return json.loads(r.read().decode() or "{}")


def flush(limit=50):
    """Envoie la file (tâche planifiée). Après envoi ou abandon, les données sont effacées de la file."""
    if not capi_ready():
        ex("DELETE FROM capi_queue WHERE created_at<?", (now(delta_days=-6),))
        return 0
    sent = 0
    for r in q("SELECT * FROM capi_queue WHERE status='pending' ORDER BY id LIMIT ?", (limit,)):
        try:
            _post([json.loads(r["payload"])])
            ex("UPDATE capi_queue SET status='sent', payload=NULL, error=NULL WHERE id=?", (r["id"],))
            sent += 1
        except urllib.error.HTTPError as e:
            _failed(r, f"HTTP {e.code}")
        except Exception as e:  # noqa
            _failed(r, type(e).__name__)
    ex("DELETE FROM capi_queue WHERE created_at<?", (now(delta_days=-6),))  # Meta refuse les évènements de plus de 7 jours
    return sent


def _failed(r, msg):
    n = (r["tries"] or 0) + 1
    ex("UPDATE capi_queue SET tries=?, error=?, status=?, payload=? WHERE id=?", (n, msg[:100], "failed" if n >= 8 else "pending", None if n >= 8 else r["payload"], r["id"]))


def status():
    c = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM capi_queue GROUP BY status")}
    last = q("SELECT error FROM capi_queue WHERE error IS NOT NULL ORDER BY id DESC LIMIT 1")
    return dict(pixel=bool(pixel_id()), capi=capi_ready(), pending=c.get("pending", 0), sent=c.get("sent", 0), failed=c.get("failed", 0), last_error=last[0]["error"] if last else None)
