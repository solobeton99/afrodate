"""Registre transactionnel (ledger) : AfroCoins et AfroCash. Idempotent, atomique, auditable.

Buckets : coins_bought, coins_promo, cash_pending, cash_available, cash_blocked, cash_withdrawn.
Le solde est toujours SUM(ledger.amount) ; aucune colonne de solde modifiable à la main.
"""
from ..db import now, q, q1, val, ex, tx, setting_int, setting, get_db, lock_user

COIN_BUCKETS = ("coins_bought", "coins_promo")
CASH_BUCKETS = ("cash_pending", "cash_available", "cash_blocked", "cash_withdrawn")


class InsufficientFunds(Exception):
    pass


def balance(uid, bucket):
    return val("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND bucket=?", (uid, bucket))


def coins(uid):
    return balance(uid, "coins_bought") + balance(uid, "coins_promo")


def summary(uid):
    release_due(uid)
    return {b: balance(uid, b) for b in COIN_BUCKETS + CASH_BUCKETS} | {"coins": coins(uid)}


def credit(uid, bucket, amount, ref_type, ref_id, idem, note="", release_at=None, db=None):
    """Écrit une ligne ; retourne False si l'idem existe déjà (rejeu sans effet)."""
    d = db or get_db()
    cur = d.execute("INSERT OR IGNORE INTO ledger(user_id,bucket,amount,ref_type,ref_id,idem,note,release_at,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (uid, bucket, amount, ref_type, ref_id, idem, note, release_at, now()))
    return cur.rowcount == 1


def spend_coins(uid, amount, ref_type, ref_id, idem, note=""):
    """Débite des AfroCoins (promo d'abord) dans une transaction atomique.
    Retourne (promo_utilises, achetes_utilises). Lève InsufficientFunds."""
    if amount <= 0:
        raise ValueError("amount")
    with tx() as db:
        lock_user(db, uid)
        if db.execute("SELECT 1 FROM ledger WHERE idem=?", (idem + ":b",)).fetchone() or db.execute("SELECT 1 FROM ledger WHERE idem=?", (idem + ":p",)).fetchone():
            # rejeu : retrouver la répartition d'origine
            p = db.execute("SELECT COALESCE(-amount,0) FROM ledger WHERE idem=?", (idem + ":p",)).fetchone()
            b = db.execute("SELECT COALESCE(-amount,0) FROM ledger WHERE idem=?", (idem + ":b",)).fetchone()
            return (p[0] if p else 0, b[0] if b else 0)
        bp = db.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND bucket='coins_promo'", (uid,)).fetchone()[0]
        bb = db.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND bucket='coins_bought'", (uid,)).fetchone()[0]
        if bp + bb < amount:
            raise InsufficientFunds()
        use_p = min(bp, amount)
        use_b = amount - use_p
        if use_p:
            credit(uid, "coins_promo", -use_p, ref_type, ref_id, idem + ":p", note, db=db)
        if use_b:
            credit(uid, "coins_bought", -use_b, ref_type, ref_id, idem + ":b", note, db=db)
        return (use_p, use_b)


def refund_coins(uid, promo, bought, ref_type, ref_id, idem, note=""):
    with tx() as db:
        if promo:
            credit(uid, "coins_promo", promo, ref_type, ref_id, idem + ":rp", note, db=db)
        if bought:
            credit(uid, "coins_bought", bought, ref_type, ref_id, idem + ":rb", note, db=db)


def grant_promo(uid, amount, ref_type, ref_id, idem, note=""):
    return credit(uid, "coins_promo", amount, ref_type, ref_id, idem, note)


def coin_value_xaf():
    return float(setting("cash.coin_value_xaf", 5))


def cash_from_gift(bought_coins):
    """AfroCash (FCFA) créé pour le destinataire : uniquement sur la part d'AfroCoins ACHETÉS,
    à hauteur de cash.creator_share (le reste est la marge de la plateforme)."""
    share = float(setting("cash.creator_share", 0.5))
    return int(bought_coins * coin_value_xaf() * share)


def release_due(uid=None):
    """Transfère cash_pending -> cash_available quand le délai de rétention est écoulé."""
    sql = "SELECT * FROM ledger WHERE bucket='cash_pending' AND amount>0 AND released=0 AND release_at<=?"
    args = [now()]
    if uid:
        sql += " AND user_id=?"
        args.append(uid)
    for r in q(sql, args):
        with tx() as db:
            row = db.execute("SELECT released FROM ledger WHERE id=?", (r["id"],)).fetchone()
            if row["released"]:
                continue
            db.execute("UPDATE ledger SET released=1 WHERE id=?", (r["id"],))
            credit(r["user_id"], "cash_pending", -r["amount"], "release", r["id"], f"rel:{r['id']}:o", db=db)
            credit(r["user_id"], "cash_available", r["amount"], "release", r["id"], f"rel:{r['id']}:i", db=db)


def commission(gross):
    pct = float(setting("withdraw.commission_pct", 10))
    c = int(round(gross * pct / 100))
    return c, gross - c
