"""Anti-fraude paiements : plafonds pour les nouveaux acheteurs et reprise de l'AfroCash après litige.

Scénario visé : un fraudeur achète des AfroCoins avec une carte/PayPal volé(e), les offre en cadeaux à un complice,
qui retire du cash avant que le vrai titulaire conteste. Parades : délai avant retrait (cash.hold_days), plafonds
pour comptes récents, et reprise automatique de l'AfroCash des bénéficiaires quand un paiement est remboursé/contesté."""
from ..i18n import _
from ..db import audit, ex, now, q, q1, setting_int, val


def _exempt(u):
    return not u or u["role"] != "user" or bool(u["is_synthetic"])


def is_new(u):
    """Compte récent ET sans selfie vérifié."""
    if _exempt(u) or u["photo_verified"]:
        return False
    return (u["created_at"] or "") > now(delta_days=-setting_int("fraud.new_days", 14))


def bought_xaf(uid, days):
    return val("SELECT COALESCE(SUM(amount_xaf),0) FROM payments WHERE user_id=? AND purpose='coins' AND status IN ('pending','success') AND created_at>?",
               (uid, now(delta_days=-days))) or 0


def buy_check(u, amount_xaf):
    """(ok, message) avant de créer un paiement d'AfroCoins."""
    if _exempt(u):
        return True, ""
    day, week = bought_xaf(u["id"], 1) + amount_xaf, bought_xaf(u["id"], 7) + amount_xaf
    if is_new(u):
        if day > setting_int("fraud.new_daily_xaf", 30000) or week > setting_int("fraud.new_weekly_xaf", 60000):
            return False, _("Limite d'achat atteinte pour un compte récent. Vérifiez votre photo (selfie) pour la lever, ou réessayez plus tard.")
    elif not u["photo_verified"] and day > setting_int("fraud.big_buy_xaf", 100000):
        return False, _("Pour un achat de cette taille, vérifiez d'abord votre photo (selfie).")
    return True, ""


def gift_check(u, to_id, price):
    """(ok, message) avant l'envoi d'un cadeau : plafond par destinataire / 24 h pour les comptes récents."""
    if not is_new(u):
        return True, ""
    sent = val("SELECT COALESCE(SUM(price),0) FROM gift_sends WHERE from_id=? AND to_id=? AND status!='refused' AND created_at>?", (u["id"], to_id, now(delta_days=-1))) or 0
    if sent + price > setting_int("fraud.new_gift_cap_coins", 2000):
        return False, _("Limite de cadeaux atteinte pour un compte récent. Vérifiez votre photo (selfie) pour la lever.")
    return True, ""


def clawback(payment, unrecovered_coins, admin_id):
    """Après remboursement/litige d'un paiement dont les AfroCoins sont déjà dépensés : l'AfroCash généré chez les
    bénéficiaires des cadeaux de l'acheteur est repris (bloqué), du plus récent au plus ancien. Renvoie le total bloqué (FCFA)."""
    from . import wallet
    left, blocked_total, hit = unrecovered_coins, 0, []
    gifts = q("SELECT * FROM gift_sends WHERE from_id=? AND status='accepted' AND cash_xaf>0 AND bought_part>0 ORDER BY id DESC", (payment["user_id"],))
    for gs in gifts:
        if left <= 0:
            break
        coins_in = min(left, gs["bought_part"])
        take = min(wallet.cash_from_gift(coins_in), gs["cash_xaf"])
        left -= coins_in
        if take <= 0:
            continue
        taken = _block_cash(gs, take, payment["id"])
        if taken:
            blocked_total += taken
            hit.append(gs["to_id"])
    for uid in set(hit):
        ex("UPDATE users SET risk_score=COALESCE(risk_score,0)+20 WHERE id=?", (uid,))
    audit(admin_id, "payment.clawback", payment["id"], f"cash bloqué={blocked_total} FCFA; bénéficiaires={sorted(set(hit))}")
    return blocked_total


def _block_cash(gs, take, pid):
    """Bloque `take` FCFA de l'AfroCash d'un cadeau : d'abord la ligne encore en attente, puis le cash disponible."""
    from . import wallet
    from ..db import tx
    uid, done = gs["to_id"], 0
    row = q1("SELECT * FROM ledger WHERE idem=?", (f"gift:{gs['id']}:cash",))
    with tx() as db:
        if row and row["bucket"] == "cash_pending" and not row["released"]:
            part = min(take, row["amount"])
            db.execute("UPDATE ledger SET released=1 WHERE id=?", (row["id"],))      # annule le déblocage automatique de cette ligne
            wallet.credit(uid, "cash_pending", -row["amount"], "clawback", pid, f"cb:{pid}:{row['id']}:o", "Litige de paiement", db=db)
            wallet.credit(uid, "cash_blocked", part, "clawback", pid, f"cb:{pid}:{row['id']}:b", "Bloqué : paiement contesté", db=db)
            if row["amount"] > part:                                                    # le reste reste en attente, même échéance
                wallet.credit(uid, "cash_pending", row["amount"] - part, "clawback", pid, f"cb:{pid}:{row['id']}:r", "AfroCash (reste)", release_at=row["release_at"], db=db)
            done = part
        else:
            avail = wallet.balance(uid, "cash_available")
            part = min(take, avail)
            if part > 0:
                wallet.credit(uid, "cash_available", -part, "clawback", pid, f"cb:{pid}:{gs['id']}:o", "Litige de paiement", db=db)
                wallet.credit(uid, "cash_blocked", part, "clawback", pid, f"cb:{pid}:{gs['id']}:b", "Bloqué : paiement contesté", db=db)
                done = part
    return done
