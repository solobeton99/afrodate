"""Parrainage : 10 % des RECHARGES réelles des filleuls (pendant 12 mois), versés en AfroCash « en attente » 14 jours.

Règles : pas de commission sur crédits promo ni cadeaux (seule la recharge payée compte, une seule fois — les achats faits ensuite
avec ces AfroCoins ne génèrent rien de plus) ; remboursement = commission annulée ; auto-parrainage (même appareil/IP) exclu ;
plafond mensuel par parrain. Aucune donnée privée du filleul n'est montrée au parrain (ni e-mail, ni téléphone, ni messages).
"""
from ..db import audit, ex, now, q, q1, setting, setting_int, tx, val
from . import wallet


def pct():
    try:
        return float(setting("referral.commission_pct", 10))
    except ValueError:
        return 10.0


def _same_person(a, b):
    return bool(a and b and ((a["reg_fp"] and a["reg_fp"] == b["reg_fp"]) or (a["last_login_ip"] and a["last_login_ip"] == b["last_login_ip"])))


def on_payment_success(p, force=False):
    """Appelé après un paiement de recharge réussi. Retourne la commission créée (FCFA) ou 0."""
    if p["purpose"] != "coins" or not p["amount_xaf"] or pct() <= 0:
        return 0
    u = q1("SELECT * FROM users WHERE id=?", (p["user_id"],))
    if not u or not u["referred_by"]:
        return 0
    r = q1("SELECT * FROM users WHERE id=? AND status='active'", (u["referred_by"],))
    if not r or (r["is_synthetic"] or 0) or r["id"] == u["id"]:
        return 0
    if q1("SELECT 1 FROM referral_earnings WHERE payment_id=?", (p["id"],)):
        return 0
    if not force:
        link = q1("SELECT created_at FROM referrals WHERE referred_id=?", (u["id"],))
        if link and link["created_at"] < now(delta_days=-30 * setting_int("referral.months", 12)):
            return 0
        if _same_person(r, u):
            return 0
        cap = setting_int("referral.monthly_cap_xaf", 100000)
        if cap and (val("SELECT COALESCE(SUM(amount_xaf),0) FROM referral_earnings WHERE referrer_id=? AND status!='cancelled' AND created_at>?", (r["id"], now(delta_days=-30))) or 0) >= cap:
            return 0
    amount = int(p["amount_xaf"] * pct() / 100)
    if amount <= 0:
        return 0
    rel = now(delta_days=setting_int("referral.hold_days", 14))
    with tx() as db:
        eid = db.execute("INSERT INTO referral_earnings(referrer_id,referred_id,payment_id,base_xaf,amount_xaf,status,release_at,created_at) VALUES(?,?,?,?,?,'pending',?,?)",
                         (r["id"], u["id"], p["id"], p["amount_xaf"], amount, rel, now())).lastrowid
        wallet.credit(r["id"], "cash_pending", amount, "referral_commission", eid, f"refc:{p['id']}", "Commission de parrainage", release_at=rel, db=db)
    from . import notify
    notify.send(r["id"], "referral_commission", name=str(round(amount / (wallet.coin_value_xaf() or 1))), link="/me/referral")
    return amount


def on_refund(pid):
    """Remboursement du paiement : la commission liée est annulée (retirée si déjà disponible, dans la limite du solde)."""
    e = q1("SELECT * FROM referral_earnings WHERE payment_id=? AND status!='cancelled'", (pid,))
    if not e:
        return
    led = q1("SELECT * FROM ledger WHERE idem=?", (f"refc:{pid}",))
    with tx() as db:
        if led and not led["released"]:
            db.execute("UPDATE ledger SET released=1 WHERE id=?", (led["id"],))
            wallet.credit(e["referrer_id"], "cash_pending", -e["amount_xaf"], "referral_commission", e["id"], f"refc:{pid}:rev", "Commission annulée (remboursement)", db=db)
        else:
            take = min(wallet.balance(e["referrer_id"], "cash_available"), e["amount_xaf"])
            if take:
                wallet.credit(e["referrer_id"], "cash_available", -take, "referral_commission", e["id"], f"refc:{pid}:rev", "Commission annulée (remboursement)", db=db)
        db.execute("UPDATE referral_earnings SET status='cancelled' WHERE id=?", (e["id"],))


def release_status():
    """Marque comme versées les commissions dont le délai est écoulé (le ledger se débloque via wallet.release_due)."""
    ex("UPDATE referral_earnings SET status='available' WHERE status='pending' AND release_at<=?", (now(),))


def dashboard(uid):
    """Données du tableau de bord parrain : stats + liste de tous les filleuls (prénom, date, statut, commission)."""
    wallet.release_due(uid)
    release_status()
    rows = q("""SELECT r.referred_id id, r.created_at, x.display_name, x.photo_verified, x.identity_verified, x.phone_verified, x.status ustatus,
                       (SELECT COALESCE(SUM(e.amount_xaf),0) FROM referral_earnings e WHERE e.referrer_id=r.referrer_id AND e.referred_id=r.referred_id AND e.status!='cancelled') earned,
                       (SELECT COUNT(*) FROM referral_earnings e WHERE e.referrer_id=r.referrer_id AND e.referred_id=r.referred_id AND e.status!='cancelled') buys
                FROM referrals r JOIN users x ON x.id=r.referred_id WHERE r.referrer_id=? ORDER BY r.id DESC""", (uid,))
    out = []
    for r in rows:
        first = (r["display_name"] or "?").split()[0]
        status = "a acheté" if r["buys"] else ("vérifié" if (r["photo_verified"] or r["identity_verified"]) else "inscrit")
        out.append(dict(name=first, at=(r["created_at"] or "")[:10], status=status, earned=r["earned"]))
    tot = val("SELECT COALESCE(SUM(amount_xaf),0) FROM referral_earnings WHERE referrer_id=? AND status!='cancelled'", (uid,)) or 0
    pend = val("SELECT COALESCE(SUM(amount_xaf),0) FROM referral_earnings WHERE referrer_id=? AND status='pending'", (uid,)) or 0
    cv = wallet.coin_value_xaf() or 1
    for r in out:
        r["earned"] = round(r["earned"] / cv)
    return dict(rows=out, total=len(out), buyers=sum(1 for r in out if r["status"] == "a acheté"), earned=round(tot / cv), pending=round(pend / cv), available=round((tot - pend) / cv), pct=pct(), months=setting_int("referral.months", 12), hold=setting_int("referral.hold_days", 14))


def stats():
    return dict(commission_pct=pct(), filleuls=val("SELECT COUNT(*) FROM referrals") or 0,
                parrains=val("SELECT COUNT(DISTINCT referrer_id) FROM referrals") or 0,
                commissions_xaf=val("SELECT COALESCE(SUM(amount_xaf),0) FROM referral_earnings WHERE status!='cancelled'") or 0,
                en_attente_xaf=val("SELECT COALESCE(SUM(amount_xaf),0) FROM referral_earnings WHERE status='pending'") or 0,
                top=[dict(parrain=r["display_name"], filleuls=r["n"], commissions_xaf=r["c"]) for r in q("SELECT u.display_name, COUNT(DISTINCT r.referred_id) n, (SELECT COALESCE(SUM(amount_xaf),0) FROM referral_earnings e WHERE e.referrer_id=r.referrer_id AND e.status!='cancelled') c FROM referrals r JOIN users u ON u.id=r.referrer_id GROUP BY r.referrer_id ORDER BY n DESC LIMIT 10")])


def leaderboard(limit=10):
    """Classement des parrains : prénom + nombre de filleuls actifs. Jamais de gains ni de coordonnées."""
    if setting_int("referral.leaderboard", 1) != 1:
        return []
    rows = q("""SELECT u.id, u.display_name, COUNT(r.id) n FROM users u JOIN users r ON r.referred_by=u.id AND r.status='active'
                WHERE u.status='active' AND COALESCE(u.is_synthetic,0)=0 GROUP BY u.id, u.display_name ORDER BY n DESC, u.id LIMIT ?""", (int(limit),))
    return [dict(name=(r["display_name"] or "").split(" ")[0], n=r["n"], uid=r["id"]) for r in rows]
