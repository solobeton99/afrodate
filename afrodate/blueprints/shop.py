import json
import math
import re

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for

from ..db import lock_user, audit, ex, flag, now, q, q1, setting, setting_int, tx, val
from ..i18n import _
from ..security import login_required, norm_phone, scam_signal, throttle
from ..services import fraud, notify, payments, wallet
from ..services.core import grant_badge, refresh_badges, user_badges

bp = Blueprint("shop", __name__)


def coins_for_xaf(xaf):
    return int(math.ceil(xaf / wallet.coin_value_xaf())) if xaf else 0


def _blocked(a, b):
    from ..services.core import sim_wall
    return bool(q1("SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (a, b, b, a))) or sim_wall(a, b)


# ------------------------------------------------------------------- portefeuille
@bp.route("/wallet")
@login_required
def wallet_page():
    uid = g.user["id"]
    s = wallet.summary(uid)
    packs = q("SELECT * FROM packs WHERE active=1 ORDER BY sort, coins")
    pays_ok = payments.momo_countries()
    codes = [c["code"] for c in pays_ok] + ["ZZ"]
    pc = (request.args.get("pays") or g.user["country_res"] or "").upper()
    if pc not in codes:
        pc = "ZZ"
    provs = payments.providers_available(pc, g.user["id"])
    hist = q("SELECT * FROM ledger WHERE user_id=? AND bucket IN ('coins_bought','coins_promo') ORDER BY id DESC LIMIT 40", (uid,))
    pays = q("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 20", (uid,))
    sent = q("SELECT gs.*, g.emoji, g.name gname, u.display_name FROM gift_sends gs JOIN gifts g ON g.id=gs.gift_id JOIN users u ON u.id=gs.to_id WHERE gs.from_id=? ORDER BY gs.id DESC LIMIT 20", (uid,))
    recv = q("SELECT gs.*, g.emoji, g.name gname, u.display_name FROM gift_sends gs JOIN gifts g ON g.id=gs.gift_id JOIN users u ON u.id=gs.from_id WHERE gs.to_id=? ORDER BY gs.id DESC LIMIT 20", (uid,))
    wds = q("SELECT * FROM withdrawals WHERE user_id=? ORDER BY id DESC LIMIT 20", (uid,))
    accts = q("SELECT * FROM payout_accounts WHERE user_id=?", (uid,))
    cty = q1("SELECT * FROM countries WHERE code=?", (g.user["country_res"],))
    can_withdraw = flag("feature.withdrawals", False) and bool(cty and cty["finance_enabled"])
    ident = q1("SELECT * FROM verifications WHERE user_id=? AND kind='identity' ORDER BY id DESC LIMIT 1", (uid,))
    return render_template("shop/wallet.html", ident=ident, s=s, packs=packs, provs=provs, hist=hist, pays=pays, sent=sent, recv=recv, wds=wds, accts=accts,
                           can_withdraw=can_withdraw, ops=payments.operators(g.user["country_res"]), pay_ops=payments.operators(pc), pay_country=pc, pay_countries=pays_ok, mode=payments.mode(), tester=payments.may_test(g.user["id"]),
                           min_wd=setting_int("withdraw.min_xaf", 5000), pct=setting("withdraw.commission_pct", "10"))


@bp.route("/wallet/buy", methods=["POST"])
@login_required
def buy():
    throttle("buy", 10, 3600, per="user")
    pack = q1("SELECT * FROM packs WHERE id=? AND active=1", (request.form.get("pack", type=int),))
    prov = request.form.get("provider", "")
    pcode = (request.form.get("country") or g.user["country_res"] or "").upper()
    if pcode != "ZZ" and not q1("SELECT 1 FROM countries WHERE code=? AND active=1 AND finance_enabled=1", (pcode,)):
        pcode = "ZZ"
    if not pack or prov not in [p for p, _l in payments.providers_available(pcode, g.user["id"])]:
        flash(_("Moyen de paiement indisponible."), "error")
        return redirect(url_for("shop.wallet_page"))
    msisdn = payments.validate_msisdn(request.form.get("msisdn"))
    if prov not in ("sandbox", "saaspay") + payments.CARD_PROVIDERS and not msisdn:
        flash(_("Numéro de paiement invalide."), "error")
        return redirect(url_for("shop.wallet_page"))
    try:
        p, target = payments.create(g.user, pack, prov, request.form.get("operator", ""), msisdn, country=pcode)
    except payments.PaymentError as e:
        flash(str(e), "error")
        return redirect(url_for("shop.wallet_page"))
    return redirect(target)


@bp.route("/pay/sandbox/<int:pid>", methods=["GET", "POST"])
@login_required
def sandbox_pay(pid):
    p = q1("SELECT * FROM payments WHERE id=? AND user_id=? AND provider='sandbox'", (pid, g.user["id"]))
    if not p or payments.mode() != "sandbox" or not payments.may_test(g.user["id"]):
        abort(404)
    if request.method == "POST" and p["status"] == "pending":
        payments.settle(pid, "success" if request.form.get("result") == "success" else "failed", provider_ref=f"SBX-{pid}")
        return redirect(url_for("shop.payment_status", pid=pid))
    return render_template("shop/sandbox.html", p=p)


@bp.route("/pay/paypal/return")
@login_required
def paypal_return():
    """Retour de PayPal : capture côté serveur, vérifie montant/devise, crédite une seule fois (settle idempotent)."""
    p = q1("SELECT * FROM payments WHERE id=? AND user_id=? AND provider='paypal'", (request.args.get("pid", type=int), g.user["id"]))
    if not p:
        abort(404)
    if p["status"] == "pending" and (not payments.PROVIDERS["paypal"].is_test() or payments.may_test(g.user["id"])):
        try:
            st, raw = payments.PROVIDERS["paypal"].capture(p)
            if st in ("success", "failed"):
                payments.settle(p["id"], st, raw=json.dumps(raw)[:4000])
        except payments.PaymentError as e:
            flash(str(e), "error")
    return redirect(url_for("shop.payment_status", pid=p["id"]))


@bp.route("/pay/<int:pid>")
@login_required
def payment_status(pid):
    p = q1("SELECT * FROM payments WHERE id=? AND user_id=?", (pid, g.user["id"]))
    if not p:
        abort(404)
    return render_template("shop/payment_status.html", p=p)


# ------------------------------------------------------------------ cadeaux
@bp.route("/gifts")
@login_required
def gifts():
    t = now()
    rows = q("SELECT * FROM gifts WHERE active=1 AND (avail_from IS NULL OR avail_from='' OR avail_from<=?) AND (avail_to IS NULL OR avail_to='' OR avail_to>=?) ORDER BY category!='classique', sort, price", (t, t))
    to = request.args.get("to", type=int)
    target = q1("SELECT * FROM users WHERE id=? AND status='active'", (to,)) if to else None
    return render_template("shop/gifts.html", rows=rows, target=target, coins=wallet.coins(g.user["id"]),
                           gift_name=lambda r: r["name"])


@bp.route("/gifts/send", methods=["POST"])
@login_required
def gift_send():
    throttle("gift", 30, 3600, per="user")
    me = g.user
    to = request.form.get("to", type=int)
    gift = q1("SELECT * FROM gifts WHERE id=? AND active=1", (request.form.get("gift", type=int),))
    t = q1("SELECT * FROM users WHERE id=? AND status='active'", (to,))
    if not gift or not t or to == me["id"] or _blocked(me["id"], to):
        flash(_("Envoi impossible."), "error")
        return redirect(request.referrer or url_for("shop.gifts"))
    ok, why = fraud.gift_check(me, to, gift["price"])
    if not ok:
        flash(why, "error")
        return redirect(request.referrer or url_for("shop.gifts"))
    sid = ex("INSERT INTO gift_sends(from_id,to_id,gift_id,price,status,note,created_at) VALUES(?,?,?,?, 'pending', ?, ?)", (me["id"], to, gift["id"], gift["price"], (request.form.get("note") or "")[:200], now()))
    try:
        promo, bought = wallet.spend_coins(me["id"], gift["price"], "gift", sid, f"gift:{sid}:debit", f"Cadeau {gift['name']}")
    except wallet.InsufficientFunds:
        ex("DELETE FROM gift_sends WHERE id=?", (sid,))
        flash(_("AfroCoins insuffisants."), "error")
        return redirect(url_for("shop.wallet_page"))
    ex("UPDATE gift_sends SET promo_part=?, bought_part=? WHERE id=?", (promo, bought, sid))
    ex("INSERT INTO messages(sender_id,recipient_id,body,kind,created_at) VALUES(?,?,?,?,?)", (me["id"], to, f"{gift['emoji']} {gift['name']}", "gift", now()))
    notify.send(to, "gift", name=me["display_name"], link="/me")
    flash(_("Cadeau envoyé : {g}. Il apparaîtra comme virtuel, non livré physiquement.", g=gift["name"]), "ok")
    return redirect(url_for("chat.thread", uid=to))


@bp.route("/gifts/<int:sid>/respond", methods=["POST"])
@login_required
def gift_respond(sid):
    gs = q1("SELECT gs.*, g.convertible, g.name gname FROM gift_sends gs JOIN gifts g ON g.id=gs.gift_id WHERE gs.id=? AND gs.to_id=?", (sid, g.user["id"]))
    if not gs or gs["status"] != "pending":
        abort(404)
    if request.form.get("act") == "refuse":
        ex("UPDATE gift_sends SET status='refused', decided_at=? WHERE id=? AND status='pending'", (now(), sid))
        wallet.refund_coins(gs["from_id"], gs["promo_part"], gs["bought_part"], "gift", sid, f"gift:{sid}:refund", "Cadeau refusé")
        flash(_("Cadeau refusé ; l'expéditeur est remboursé."), "ok")
        return redirect(url_for("me.dashboard"))
    cash = 0
    if gs["convertible"] and gs["bought_part"]:
        cash = wallet.cash_from_gift(gs["bought_part"])
        # anti-circulaire : si le destinataire a déjà offert l'équivalent à l'expéditeur récemment, pas d'AfroCash
        back = val("SELECT COALESCE(SUM(price),0) FROM gift_sends WHERE from_id=? AND to_id=? AND status='accepted' AND decided_at>?", (gs["to_id"], gs["from_id"], now(delta_days=-30)))
        if back * 2 >= gs["price"]:
            cash = 0
            ex("UPDATE users SET risk_score=risk_score+5 WHERE id IN (?,?)", (gs["from_id"], gs["to_id"]))
        cap = setting_int("cash.pair_cap_xaf", 50000)
        paired = val("SELECT COALESCE(SUM(cash_xaf),0) FROM gift_sends WHERE from_id=? AND to_id=? AND status='accepted' AND decided_at>?", (gs["from_id"], gs["to_id"], now(delta_days=-30)))
        cash = max(0, min(cash, cap - paired))
    with tx() as db:
        cur = db.execute("UPDATE gift_sends SET status='accepted', decided_at=?, cash_xaf=? WHERE id=? AND status='pending'", (now(), cash, sid))
        if cur.rowcount and cash:
            wallet.credit(gs["to_id"], "cash_pending", cash, "gift", sid, f"gift:{sid}:cash", "AfroCash cadeau", release_at=now(delta_days=setting_int("cash.hold_days", 30)), db=db)
    refresh_badges(gs["from_id"])
    flash(_("Cadeau accepté."), "ok")
    return redirect(url_for("me.dashboard"))


# --------------------------------------------------------- badges & boosts
@bp.route("/badges/buy/<code>", methods=["POST"])
@login_required
def badge_buy(code):
    b = q1("SELECT * FROM badges WHERE code=? AND category='premium' AND active=1", (code,))
    if not b:
        abort(404)
    coins = coins_for_xaf(b["price_xaf"])
    try:
        wallet.spend_coins(g.user["id"], coins, "badge", b["id"], f"badge:{g.user['id']}:{code}:{now()}", b["name"])
    except wallet.InsufficientFunds:
        flash(_("AfroCoins insuffisants."), "error")
        return redirect(url_for("shop.wallet_page"))
    cur = q1("SELECT expires_at FROM user_badges WHERE user_id=? AND badge_id=?", (g.user["id"], b["id"]))
    start = cur["expires_at"] if cur and cur["expires_at"] and cur["expires_at"] > now() else now()
    from datetime import datetime, timedelta
    exp = (datetime.strptime(start, "%Y-%m-%d %H:%M:%S") + timedelta(days=b["duration_days"])).strftime("%Y-%m-%d %H:%M:%S")
    ex("INSERT INTO user_badges(user_id,badge_id,expires_at,created_at) VALUES(?,?,?,?) ON CONFLICT(user_id,badge_id) DO UPDATE SET expires_at=excluded.expires_at", (g.user["id"], b["id"], exp, now()))
    ex("UPDATE users SET premium_tier=?, premium_until=? WHERE id=?", (code, exp, g.user["id"]))
    flash(_("Badge {b} activé jusqu'au {d}.", b=b["name"], d=exp[:10]), "ok")
    return redirect(url_for("me.badges"))


HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


@bp.route("/boost", methods=["GET", "POST"])
@login_required
def boost():
    me = g.user
    if request.method == "POST":
        p = q1("SELECT * FROM boost_products WHERE code=? AND active=1", (request.form.get("code"),))
        if not p:
            abort(404)
        if p["kind"] == "superlike":
            flash(_("Les Super Likes s'envoient depuis un profil (bouton ⭐)."), "ok")
            return redirect(url_for("shop.boost"))
        if p["kind"] == "card":
            flash(_("Les cartes et cadeaux personnalisés s'envoient depuis un profil ou une conversation (bouton 💌)."), "info")
            return redirect(url_for("shop.boost"))
        # contrôles préalables (avant tout débit)
        color = (request.form.get("color") or "").strip()
        post_id = request.form.get("post", type=int)
        if p["kind"] == "color" and not HEX_RE.match(color):
            flash(_("Choisissez une couleur valide."), "error")
            return redirect(url_for("shop.boost"))
        if p["kind"] == "post" and not q1("SELECT 1 FROM posts WHERE id=? AND user_id=? AND kind='post' AND status='ok'", (post_id, me["id"])):
            flash(_("Choisissez l'une de vos publications."), "error")
            return redirect(url_for("shop.boost"))
        if p["kind"] == "video" and not me["video_url"] and not me["video_file"]:
            flash(_("Ajoutez d'abord une vidéo de présentation à votre profil."), "error")
            return redirect(url_for("me.profile_edit"))
        try:
            wallet.spend_coins(me["id"], p["price_coins"], "boost", p["id"], f"boost:{me['id']}:{p['code']}:{now()}", p["name"])
        except wallet.InsufficientFunds:
            flash(_("AfroCoins insuffisants."), "error")
            return redirect(url_for("shop.wallet_page"))
        from datetime import datetime, timedelta
        cur = me["boost_until"] if p["kind"] == "boost" and me["boost_until"] and me["boost_until"] > now() else now()
        end = (datetime.strptime(cur if p["kind"] == "boost" else now(), "%Y-%m-%d %H:%M:%S") + timedelta(hours=p["hours"])).strftime("%Y-%m-%d %H:%M:%S")
        if p["kind"] == "boost":
            ex("UPDATE users SET boost_until=?, boost_scope=? WHERE id=?", (end, p["scope"] or "global", me["id"]))
        else:
            ex("INSERT INTO user_items(user_id,code,kind,expires_at) VALUES(?,?,?,?) ON CONFLICT(user_id,code) DO UPDATE SET expires_at=excluded.expires_at", (me["id"], p["code"], p["kind"], end))
            if p["kind"] == "color":
                ex("UPDATE users SET profile_color=? WHERE id=?", (color, me["id"]))
            elif p["kind"] == "post":
                ex("UPDATE posts SET featured_until=? WHERE id=?", (end, post_id))
        flash(_("{n} activé.", n=p["name"]), "ok")
        return redirect(url_for("shop.boost"))
    return render_template("shop/boost.html", rows=q("SELECT * FROM boost_products WHERE active=1 ORDER BY kind!='boost', price_coins"), coins=wallet.coins(me["id"]),
                           items=q("SELECT i.*, b.name FROM user_items i LEFT JOIN boost_products b ON b.code=i.code WHERE i.user_id=? AND i.expires_at>?", (me["id"], now())),
                           my_posts=q("SELECT id, substr(body,1,50) b FROM posts WHERE user_id=? AND kind='post' AND status='ok' ORDER BY id DESC LIMIT 10", (me["id"],)),
                           boost_until=me["boost_until"] if me["boost_until"] and me["boost_until"] > now() else None)


# ------------------------------------------------- cartes romantiques / cadeaux personnalisés
CARD_STYLES = ("rose", "gold", "night", "sunset")


@bp.route("/cards/new/<int:uid>", methods=["GET", "POST"])
@login_required
def card_new(uid):
    o = q1("SELECT * FROM users WHERE id=? AND status='active'", (uid,))
    if not o or uid == g.user["id"] or _blocked(g.user["id"], uid):
        abort(404)
    prods = {p["code"]: p for p in q("SELECT * FROM boost_products WHERE kind='card' AND active=1")}
    if request.method == "POST":
        throttle("card", 10, 3600, per="user")
        f = request.form
        code = f.get("code")
        p = prods.get(code) or abort(404)
        text = (f.get("text") or "").strip()[:300]
        title = (f.get("title") or "").strip()[:40]
        emoji = (f.get("emoji") or "💌").strip()[:4]
        style = f.get("style") if f.get("style") in CARD_STYLES else "rose"
        if len(text) < 2 or scam_signal(text) or re.search(r"https?://|www\.", text + title):
            flash(_("Message invalide (pas de lien ni de demande d'argent)."), "error")
            return redirect(url_for("shop.card_new", uid=uid))
        try:
            wallet.spend_coins(g.user["id"], p["price_coins"], "card", uid, f"card:{g.user['id']}:{uid}:{now()}", p["name"])
        except wallet.InsufficientFunds:
            flash(_("AfroCoins insuffisants."), "error")
            return redirect(url_for("shop.wallet_page"))
        import json as _json
        payload = {"style": style, "title": title or (_("Carte romantique") if code == "card_romantic" else _("Cadeau personnalisé")), "emoji": emoji, "text": text, "custom": code == "gift_custom"}
        ex("INSERT INTO user_cards(from_id,to_id,kind,body,style,created_at) VALUES(?,?,?,?,?,?)", (g.user["id"], uid, code, text, style, now()))
        ex("INSERT INTO messages(sender_id,recipient_id,body,kind,created_at) VALUES(?,?,?,'card',?)", (g.user["id"], uid, _json.dumps(payload, ensure_ascii=False), now()))
        notify.send(uid, "message", name=g.user["display_name"], link=f"/messages/{g.user['id']}")
        flash(_("Carte envoyée."), "ok")
        return redirect(url_for("chat.thread", uid=uid))
    return render_template("shop/card_new.html", o=o, prods=prods, styles=CARD_STYLES, coins=wallet.coins(g.user["id"]))


# ---------------------------------------------------------------- WhatsApp
@bp.route("/wa/request/<int:uid>", methods=["POST"])
@login_required
def wa_request(uid):
    throttle("wa", 10, 3600, per="user")
    o = q1("SELECT * FROM users WHERE id=? AND status='active'", (uid,))
    if not o or uid == g.user["id"] or _blocked(g.user["id"], uid) or not o["wa_enc"] or o["wa_policy"] == "private":
        flash(_("Ce membre ne partage pas son WhatsApp."), "error")
        return redirect(url_for("me.profile", uid=uid))
    if q1("SELECT 1 FROM wa_requests WHERE requester_id=? AND owner_id=? AND status IN ('pending','accepted','unlocked')", (g.user["id"], uid)):
        return redirect(url_for("me.profile", uid=uid))
    price = 0
    if o["wa_policy"] == "paid":
        if not flag("feature.wa_paid") or not o["identity_verified"] or not g.user["identity_verified"]:
            flash(_("Le déblocage payant exige une identité vérifiée des deux membres."), "error")
            return redirect(url_for("me.profile", uid=uid))
        price = o["wa_price"]
    ex("INSERT INTO wa_requests(requester_id,owner_id,price,created_at) VALUES(?,?,?,?)", (g.user["id"], uid, price, now()))
    notify.send(uid, "wa_request", name=g.user["display_name"], link="/me")
    flash(_("Demande envoyée. Aucun débit avant acceptation et confirmation de votre part."), "ok")
    return redirect(url_for("me.profile", uid=uid))


@bp.route("/wa/<int:wid>/respond", methods=["POST"])
@login_required
def wa_respond(wid):
    w = q1("SELECT * FROM wa_requests WHERE id=? AND owner_id=? AND status='pending'", (wid, g.user["id"]))
    if not w:
        abort(404)
    if request.form.get("act") == "accept":
        status = "unlocked" if w["price"] == 0 else "accepted"
        ex("UPDATE wa_requests SET status=?, decided_at=? WHERE id=?", (status, now(), wid))
        notify.send(w["requester_id"], "wa_accepted", name=g.user["display_name"], link=f"/profile/{g.user['id']}")
    else:
        ex("UPDATE wa_requests SET status='refused', decided_at=? WHERE id=?", (now(), wid))
    return redirect(url_for("me.dashboard"))


@bp.route("/wa/<int:wid>/confirm", methods=["POST"])
@login_required
def wa_confirm(wid):
    w = q1("SELECT * FROM wa_requests WHERE id=? AND requester_id=? AND status='accepted'", (wid, g.user["id"]))
    if not w:
        abort(404)
    owner = q1("SELECT * FROM users WHERE id=?", (w["owner_id"],))
    coins = coins_for_xaf(w["price"])
    try:
        promo, bought = wallet.spend_coins(g.user["id"], coins, "wa", wid, f"wa:{wid}:debit", "Déblocage WhatsApp")
    except wallet.InsufficientFunds:
        flash(_("AfroCoins insuffisants."), "error")
        return redirect(url_for("shop.wallet_page"))
    cash = wallet.cash_from_gift(bought)
    with tx() as db:
        db.execute("UPDATE wa_requests SET status='unlocked' WHERE id=?", (wid,))
        if cash:
            wallet.credit(owner["id"], "cash_pending", cash, "wa", wid, f"wa:{wid}:cash", "AfroCash WhatsApp", release_at=now(delta_days=setting_int("cash.hold_days", 30)), db=db)
    flash(_("WhatsApp débloqué. Ce paiement ne garantit ni réponse ni rencontre."), "ok")
    return redirect(url_for("me.profile", uid=owner["id"]))


# ------------------------------------------------------------------ retraits

@bp.route("/wallet/cash")
@login_required
def cash_page():
    """Vérification + retrait en deux onglets (?tab=verification | retrait)."""
    import random
    from .me import CHALLENGES
    uid, u = g.user["id"], g.user
    tab = "retrait" if request.args.get("tab") == "retrait" else "verification"
    if "challenge" not in session:
        session["challenge"] = random.choice(CHALLENGES)
    vs = {r["kind"]: r for r in q("SELECT * FROM verifications WHERE user_id=? ORDER BY id", (uid,))}
    accts = q("SELECT * FROM payout_accounts WHERE user_id=?", (uid,))
    cty = q1("SELECT * FROM countries WHERE code=?", (u["country_res"],))
    can_withdraw = flag("feature.withdrawals", False) and bool(cty and cty["finance_enabled"])
    wallet.release_due(uid)
    return render_template("shop/cash.html", tab=tab, vs=vs, ident=vs.get("identity"), next="cash", challenge=session["challenge"], s=wallet.summary(uid), accts=accts,
                           can_withdraw=can_withdraw, ops=payments.operators(u["country_res"]), wds=q("SELECT * FROM withdrawals WHERE user_id=? ORDER BY id DESC LIMIT 20", (uid,)),
                           min_wd=setting_int("withdraw.min_xaf", 5000), pct=setting("withdraw.commission_pct", "10"), hold=setting_int("cash.hold_days", 30))


@bp.route("/wallet/payout-account", methods=["POST"])
@login_required
def payout_account():
    ph = norm_phone(request.form.get("msisdn"))
    if not ph or not request.form.get("holder"):
        flash(_("Numéro et nom du titulaire requis."), "error")
    else:
        ex("INSERT INTO payout_accounts(user_id,operator,msisdn,holder,created_at) VALUES(?,?,?,?,?)", (g.user["id"], request.form.get("operator", "")[:40], ph, request.form["holder"][:80], now()))
        flash(_("Compte enregistré ; il sera vérifié avant tout retrait."), "ok")
    return redirect(url_for("shop.cash_page", tab="retrait"))


@bp.route("/wallet/withdraw", methods=["POST"])
@login_required
def withdraw():
    u = g.user
    cty = q1("SELECT * FROM countries WHERE code=?", (u["country_res"],))
    if not (flag("feature.withdrawals", False) and cty and cty["finance_enabled"]):
        flash(_("Les retraits ne sont pas encore disponibles dans votre pays."), "error")
        return redirect(url_for("shop.cash_page", tab="retrait"))
    errs = []
    gross = request.form.get("amount", type=int) or 0
    acct = q1("SELECT * FROM payout_accounts WHERE id=? AND user_id=?", (request.form.get("account", type=int), u["id"]))
    if not u["photo_verified"]:
        errs.append(_("Photo vérifiée (selfie) requise."))
    if not u["identity_verified"]:
        errs.append(_("Identité vérifiée requise."))
    if not acct or not acct["verified"]:
        errs.append(_("Compte Mobile Money vérifié requis."))
    if gross < setting_int("withdraw.min_xaf", 5000):
        errs.append(_("Montant minimum : {m} FCFA.", m=setting_int("withdraw.min_xaf", 5000)))
    if errs:
        for e in errs:
            flash(e, "error")
        return redirect(url_for("shop.cash_page", tab="retrait"))
    comm, net = wallet.commission(gross)
    wallet.release_due(u["id"])
    with tx() as db:
        lock_user(db, u["id"])
        avail = db.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND bucket='cash_available'", (u["id"],)).fetchone()[0]
        if avail < gross:
            db.execute("SELECT 1")
            ok = False
        else:
            ok = True
            wid = db.execute("INSERT INTO withdrawals(user_id,gross_xaf,commission_xaf,net_xaf,account_id,status,fraud_flags,created_at) VALUES(?,?,?,?,?, 'pending', ?, ?)",
                             (u["id"], gross, comm, net, acct["id"], ",".join(_fraud_flags(u)), now())).lastrowid
            wallet.credit(u["id"], "cash_available", -gross, "withdraw", wid, f"wd:{wid}:a", "Retrait demandé", db=db)
            wallet.credit(u["id"], "cash_blocked", gross, "withdraw", wid, f"wd:{wid}:b", "Retrait en cours", db=db)
    if not ok:
        flash(_("Solde AfroCash disponible insuffisant."), "error")
    else:
        notify.send(u["id"], "withdraw_req", name=gross, link="/wallet")
        flash(_("Demande de retrait enregistrée."), "ok")
    return redirect(url_for("shop.cash_page", tab="retrait"))


def _fraud_flags(u):
    f = []
    if val("SELECT COUNT(*) FROM users WHERE reg_fp=?", (u["reg_fp"],)) > 1:
        f.append("multi_compte_appareil")
    if u["risk_score"] >= 10:
        f.append("risk_score")
    if val("SELECT COUNT(DISTINCT from_id) FROM gift_sends WHERE to_id=? AND status='accepted'", (u["id"],)) == 1 and val("SELECT COUNT(*) FROM gift_sends WHERE to_id=? AND status='accepted'", (u["id"],)) >= 3:
        f.append("un_seul_donateur")
    return f
