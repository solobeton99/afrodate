"""Album privé payant (en AfroCoins uniquement — jamais de paiement direct).

Le propriétaire fixe un prix (0 = accès sur autorisation seulement). Conditions pour vendre : 18 ans et plus, photo OU identité vérifiée,
au moins `album.min_photos` photos d'album APPROUVÉES. Chaque photo d'album passe par la modération stricte (aucune nudité,
aucun contenu sexuel). Le visiteur voit un filigrane à son nom sur chaque photo (dissuade les fuites ; ne les empêche pas).
Le propriétaire reçoit `album.creator_share` (70 %) en AfroCash sur la part d'AfroCoins ACHETÉS (jamais sur les crédits promo).
"""
from ..db import audit, now, q, q1, setting, setting_int, tx, val
from . import wallet
from .core import age_of


def enabled():
    return setting("album.enabled", "1") == "1"


def approved_count(uid):
    return val("SELECT COUNT(*) FROM photos WHERE user_id=? AND private=1 AND status='ok'", (uid,)) or 0


def can_sell(u):
    """(ok, raison) pour pouvoir fixer un prix."""
    if not enabled():
        return False, "Les albums payants sont désactivés."
    if (age_of(u["birthdate"]) or 0) < 18:
        return False, "Réservé aux membres de 18 ans et plus."
    if not (u["photo_verified"] or u["identity_verified"]):
        return False, "Faites d'abord vérifier votre photo."
    need = setting_int("album.min_photos", 3)
    if approved_count(u["id"]) < need:
        return False, f"Il faut au moins {need} photos d'album approuvées."
    return True, ""


def price_bounds():
    return setting_int("album.min_price", 20), setting_int("album.max_price", 2000)


def has_access(owner_id, viewer_id):
    if owner_id == viewer_id:
        return True
    a = q1("SELECT status FROM album_access WHERE owner_id=? AND viewer_id=?", (owner_id, viewer_id))
    if a and a["status"] == "granted":
        return True
    return bool(q1("SELECT 1 FROM album_purchases WHERE owner_id=? AND viewer_id=?", (owner_id, viewer_id)))


def buy(viewer, owner):
    """Achète l'accès définitif. Lève wallet.InsufficientFunds. Retourne les AfroCoins dépensés."""
    price = owner["album_price"] or 0
    if price <= 0 or not enabled() or approved_count(owner["id"]) < 1:
        raise ValueError("Cet album n'est pas en vente.")
    if has_access(owner["id"], viewer["id"]):
        return 0
    if (age_of(viewer["birthdate"]) or 0) < 18:
        raise ValueError("Réservé aux membres de 18 ans et plus.")
    promo, bought = wallet.spend_coins(viewer["id"], price, "album", owner["id"], f"album:{owner['id']}:{viewer['id']}", "Album privé")
    share = float(setting("album.creator_share", 0.7))
    cash = int(bought * wallet.coin_value_xaf() * share)
    with tx() as db:
        db.execute("INSERT OR IGNORE INTO album_purchases(owner_id,viewer_id,coins,created_at) VALUES(?,?,?,?)", (owner["id"], viewer["id"], price, now()))
        db.execute("INSERT OR IGNORE INTO album_access(owner_id,viewer_id,status) VALUES(?,?,'granted')", (owner["id"], viewer["id"]))
        db.execute("UPDATE album_access SET status='granted' WHERE owner_id=? AND viewer_id=?", (owner["id"], viewer["id"]))
        if cash:
            wallet.credit(owner["id"], "cash_pending", cash, "album", viewer["id"], f"album:{owner['id']}:{viewer['id']}:cash", "AfroCash album privé",
                          release_at=now(delta_days=setting_int("cash.hold_days", 30)), db=db)
    from . import notify
    notify.send(owner["id"], "album_sold", name=viewer["display_name"].split()[0], link="/me/album")
    return price


def revoke(owner_id, viewer_id, admin_id=None):
    """Retire l'accès (signalement / abus). Pas de remboursement automatique : décision de l'admin."""
    from ..db import ex
    ex("UPDATE album_access SET status='denied' WHERE owner_id=? AND viewer_id=?", (owner_id, viewer_id))
    ex("DELETE FROM album_purchases WHERE owner_id=? AND viewer_id=?", (owner_id, viewer_id))
    audit(admin_id, "album.revoke", owner_id, f"viewer={viewer_id}")


def stats():
    return dict(albums_en_vente=val("SELECT COUNT(*) FROM users WHERE album_price>0") or 0, achats=val("SELECT COUNT(*) FROM album_purchases") or 0,
                afrocoins_depenses=val("SELECT COALESCE(SUM(coins),0) FROM album_purchases") or 0)
