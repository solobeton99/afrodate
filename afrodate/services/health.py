"""Santé de la communauté : chiffres agrégés sans aucun nom (vrais membres uniquement, profils de test exclus)."""
from ..db import q, val, now, setting_int

REAL = "status='active' AND role='user' AND COALESCE(is_synthetic,0)=0"


def snapshot():
    total = val(f"SELECT COUNT(*) FROM users WHERE {REAL}")
    thr = setting_int("premium.threshold", 1000)
    pct = lambda n: round(100 * n / total) if total else 0  # noqa: E731
    with_photo = val(f"SELECT COUNT(*) FROM users WHERE {REAL} AND main_photo IS NOT NULL AND main_photo!=''")
    verified = val(f"SELECT COUNT(*) FROM users WHERE {REAL} AND photo_verified=1")
    d7 = now(delta_days=-7)
    return dict(
        total=total, threshold=thr, to_threshold=max(0, thr - total), threshold_pct=min(100, round(100 * total / thr)) if thr else 100,
        genders={(r["gender"] or "?"): r["n"] for r in q(f"SELECT gender, COUNT(*) n FROM users WHERE {REAL} GROUP BY gender")},
        with_photo=with_photo, with_photo_pct=pct(with_photo), verified=verified, verified_pct=pct(verified),
        signups_7d=val(f"SELECT COUNT(*) FROM users WHERE {REAL} AND created_at>?", (d7,)),
        active_7d=val(f"SELECT COUNT(*) FROM users WHERE {REAL} AND last_seen>?", (d7,)),
        messages_7d=val("SELECT COUNT(*) FROM messages WHERE created_at>?", (d7,)),
        messages_per_day=round(val("SELECT COUNT(*) FROM messages WHERE created_at>?", (d7,)) / 7, 1),
        matches_7d=val("SELECT COUNT(*) FROM likes a JOIN likes b ON a.from_id=b.to_id AND a.to_id=b.from_id WHERE a.created_at>? AND a.from_id<a.to_id", (d7,)),
        reports_open=val("SELECT COUNT(*) FROM reports WHERE COALESCE(status,'open')='open'") if True else 0,
        installs=val("SELECT COUNT(*) FROM app_installs"), installs_7d=val("SELECT COUNT(*) FROM app_installs WHERE created_at>?", (d7,)),
        installs_by={r["platform"]: r["n"] for r in q("SELECT platform, COUNT(*) n FROM app_installs GROUP BY platform")},
        install_page_7d=val("SELECT COUNT(*) FROM pageviews WHERE path='/installer' AND created_at>?", (d7,)),
        photos_pending=val("SELECT COUNT(*) FROM photos WHERE status='pending'"),
        high_risk_pending=val("SELECT COUNT(*) FROM photos WHERE status='pending' AND risk>=40"),
    )


def advice(s):
    out = []
    g = s["genders"]
    vals = sorted(g.values())
    if len(vals) >= 2 and vals[0] and vals[-1] / vals[0] > 2:
        out.append("Déséquilibre hommes/femmes supérieur à 2 pour 1 : privilégiez l'acquisition du côté le moins représenté.")
    if s["total"] and s["with_photo_pct"] < 70:
        out.append("Moins de 70 % des membres ont une photo : les limites « sans photo » sont utiles.")
    if s["total"] and s["verified_pct"] < 30:
        out.append("Moins de 30 % de profils vérifiés : poussez la vérification par selfie.")
    if s["reports_open"] > 10:
        out.append("Plus de 10 signalements en attente : traitez-les avant d'ouvrir plus largement.")
    if not out:
        out.append("Aucun signal d'alerte particulier.")
    return out
