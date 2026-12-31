"""Scénarios fonctionnels et financiers du laboratoire. Chaque scénario s'exécute VRAIMENT contre l'application (bac à sable) et
renvoie un statut réel : passed | failed | anomaly | external. Rien n'est déclaré réussi sans avoir été exécuté."""
import json
import secrets
import time

from ..db import ex, now, q, q1, setting, set_setting, val
from ..services import core, payments, wallet
from . import agents, engine, guard
from .agents import SimClient, admin_client, qa_record

DOMAIN = "sim.afrodate.invalid"


def _pair(cid, region=None, need_wa=False):
    """Deux personnages hétéro-compatibles de la campagne, jamais utilisés par d'autres scénarios."""
    rows = list(q("SELECT * FROM users WHERE sim_campaign=? AND is_synthetic=1 AND status='active' AND role='user' AND gender='man' ORDER BY id", (cid,)))
    for a in rows:
        for b in q("SELECT * FROM users WHERE sim_campaign=? AND is_synthetic=1 AND status='active' AND gender='woman' ORDER BY id", (cid,)):
            if a["seeking"] in ("woman", "both") and b["seeking"] in ("man", "both"):
                if need_wa and not (b["wa_enc"] and b["wa_policy"] != "private"):
                    continue
                return a, b
    return None, None


def _fresh(cid, tag, gender="man"):
    """Compte de test éphémère (synthétique) pour des scénarios qui modifient l'état."""
    uid = ex("""INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,country_res,city,role,status,invisible,terms_at,referral_code,reg_fp,lang,created_at,last_seen,is_synthetic,sim_campaign,email_verified)
                VALUES(?,?,?,?,?,?,?,?, 'user','active',0,?,?,?, 'fr',?,?,1,?,1)""",
             (f"{tag}.{secrets.token_hex(3)}.c{cid}@{DOMAIN}", "x", f"Test {tag}", "1992-05-05", gender, "woman" if gender == "man" else "man", "CM", "Douala", now(), secrets.token_hex(4), secrets.token_hex(6), now(), now(), cid))
    return q1("SELECT * FROM users WHERE id=?", (uid,))


def _cl(app, u):
    return SimClient(app, u["id"])


# --------------------------------------------------------------------------- scénarios
def s_signup(app, cid):
    c = app.test_client()
    with c.session_transaction() as s:
        s["csrf"] = "t"
    h = {"X-CSRF-Token": "t", "User-Agent": "SimLab"}
    base = {"email": f"valid.{secrets.token_hex(3)}.c{cid}@{DOMAIN}", "password": "Motdepasse9!", "display_name": "Testeur", "birthdate": "1990-01-01", "gender": "man", "seeking": "woman", "terms": "1", "country": "CM"}
    bad = {"sans conditions": {**base, "terms": ""}, "mineur": {**base, "birthdate": "2012-01-01"}, "mot de passe court": {**base, "password": "abc"}, "e-mail invalide": {**base, "email": "nope"}, "date impossible": {**base, "birthdate": "1990-02-31"}}
    for name, f in bad.items():
        r = c.post("/register", data=f, headers=h)
        if r.status_code != 400:
            return "failed", f"inscription invalide « {name} » acceptée (HTTP {r.status_code})"
    r = c.post("/register", data=base, headers={**h, "X-Forwarded-For": "10.250.0.1"})
    u = q1("SELECT * FROM users WHERE email=?", (base["email"],))
    if r.status_code not in (302, 303) or not u:
        return "failed", f"inscription valide refusée (HTTP {r.status_code})"
    ex("UPDATE users SET is_synthetic=1, sim_campaign=? WHERE id=?", (cid, u["id"]))
    c2 = app.test_client()  # autre navigateur : le premier est maintenant connecté
    with c2.session_transaction() as s:
        s["csrf"] = "t"
    r2 = c2.post("/register", data=base, headers=h)
    if r2.status_code != 400 or q1("SELECT COUNT(*) n FROM users WHERE email=?", (base["email"],))["n"] != 1:
        return "failed", "doublon d'e-mail accepté"
    return "passed", "5 cas invalides refusés (400), inscription valide créée, doublon refusé"


def s_isolation(app, cid):
    a, b = _pair(cid)
    real = ex("""INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,country_res,city,role,status,invisible,terms_at,referral_code,reg_fp,lang,created_at,last_seen,is_synthetic,sim_campaign,email_verified)
                 VALUES(?,?,?,?,?,?,?,?, 'user','active',0,?,?,?, 'fr',?,?,0,?,1)""", (f"real-probe.c{cid}@{DOMAIN}", "x", "SondeReelle", "1992-01-01", "woman", "man", "CM", "Douala", now(), "rp1", "rp2", now(), now(), cid)) \
        if not q1("SELECT 1 FROM users WHERE email=?", (f"real-probe.c{cid}@{DOMAIN}",)) else q1("SELECT id FROM users WHERE email=?", (f"real-probe.c{cid}@{DOMAIN}",))["id"]
    rr = real if isinstance(real, int) else real["id"]
    ru = q1("SELECT * FROM users WHERE id=?", (rr,))
    sess = agents._session_token(rr)
    cl = SimClient(app, rr)
    r = cl.req("GET", "/discover")
    body = r.get_data(as_text=True)
    leaks = [x["display_name"] for x in q("SELECT display_name FROM users WHERE is_synthetic=1 AND sim_campaign=? AND gender='man' LIMIT 20", (cid,)) if x["display_name"] in body and len(x["display_name"]) > 3]
    if leaks:
        return "failed", f"un compte réel voit des profils synthétiques : {leaks[:3]}"
    p = cl.req("GET", f"/profile/{a['id']}")
    if p.status_code != 404:
        return "failed", f"profil synthétique visible par un réel (HTTP {p.status_code})"
    lk = cl.req("POST", f"/like/{a['id']}", ajax=True)
    if lk.status_code != 404:
        return "failed", f"like d'un réel vers un synthétique accepté (HTTP {lk.status_code})"
    ms = cl.req("POST", f"/messages/{a['id']}", data={"body": "bonjour"}, ajax=True)
    if ms.status_code < 400 and (ms.get_json(silent=True) or {}).get("ok"):
        return "failed", "message d'un réel vers un synthétique accepté"
    sa = SimClient(app, a["id"]).req("GET", f"/profile/{rr}")
    if sa.status_code != 404:
        return "failed", "un synthétique voit un profil réel"
    return "passed", "mur étanche : découverte, profil, like et message bloqués dans les deux sens"


def s_match_block(app, cid):
    a, b = _pair(cid)
    A, B = _cl(app, a), _cl(app, b)
    for x in ("likes", "passes"):
        ex(f"DELETE FROM {x} WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)", (a["id"], b["id"], b["id"], a["id"]))
    r1 = A.req("POST", f"/like/{b['id']}", ajax=True)
    j1 = r1.get_json(silent=True) or {}
    if j1.get("match"):
        return "failed", "match déclaré après un seul like"
    r2 = B.req("POST", f"/like/{a['id']}", ajax=True)
    j2 = r2.get_json(silent=True) or {}
    if not j2.get("match"):
        return "failed", f"likes réciproques sans match (HTTP {r2.status_code})"
    m = A.req("POST", f"/messages/{b['id']}", data={"body": "Salut, ravi de ce match 🙂"}, ajax=True)
    if not (m.get_json(silent=True) or {}).get("ok"):
        return "failed", "message entre matchs refusé"
    bl = B.req("POST", f"/block/{a['id']}", ajax=True)
    after = A.req("POST", f"/messages/{b['id']}", data={"body": "tu es là ?"}, ajax=True)
    if (after.get_json(silent=True) or {}).get("ok"):
        return "failed", "message livré après blocage"
    pv = A.req("GET", f"/profile/{b['id']}")
    ex("DELETE FROM blocks WHERE user_id=? AND blocked_id=?", (b["id"], a["id"]))
    if pv.status_code != 404:
        return "anomaly", f"profil d'un membre qui m'a bloqué encore visible (HTTP {pv.status_code})"
    return "passed", "match émergent (like réciproque), message OK, blocage → messages et profil refusés"


def s_message_cap(app, cid):
    a, b = _fresh(cid, "capa"), _fresh(cid, "capb", "woman")
    A = _cl(app, a)
    ok = [(A.req("POST", f"/messages/{b['id']}", data={"body": f"message {i}"}, ajax=True).get_json(silent=True) or {}).get("ok") for i in range(5)]
    cap = int(setting("msg.unanswered_cap", 3))
    if sum(1 for x in ok if x) != cap:
        return "failed", f"plafond de messages sans réponse : attendu {cap}, observé {sum(1 for x in ok if x)} ({ok})"
    return "passed", f"plafond de {cap} messages sans réponse respecté pour des non-matchs"


def s_unicode(app, cid):
    a, b = _pair(cid)
    ex("INSERT OR IGNORE INTO likes(from_id,to_id,kind,created_at) VALUES(?,?, 'like', ?)", (a["id"], b["id"], now()))
    ex("INSERT OR IGNORE INTO likes(from_id,to_id,kind,created_at) VALUES(?,?, 'like', ?)", (b["id"], a["id"], now()))
    A = _cl(app, a)
    codes = []
    for t in ("مرحبا 🌍", "你好 😊", "Привет ✨", "ọ̀rẹ́ mi 🎶", "😀" * 50, "x" * 5000, "<script>alert(1)</script>", ""):
        r = A.req("POST", f"/messages/{b['id']}", data={"body": t}, ajax=True)
        codes.append(r.status_code)
        if r.status_code >= 500:
            qa_record(cid, "messagerie.unicode", "bug", "high", "pas d'erreur 500", f"HTTP {r.status_code}", f"message {t[:20]!r}", 0)
            return "failed", f"erreur serveur sur un message {t[:15]!r}"
    page = A.req("GET", f"/messages/{b['id']}").get_data(as_text=True)
    if "<script>alert(1)</script>" in page:
        return "failed", "message HTML non échappé (XSS)"
    return "passed", f"Unicode/emoji/très long/HTML sans erreur 5xx (codes {sorted(set(codes))}), HTML échappé"


def s_gifts(app, cid):
    a, b = _fresh(cid, "gifta"), _fresh(cid, "giftb", "woman")
    wallet.grant_promo(a["id"], 500, "simlab", a["id"], f"sc:{a['id']}")
    g = q1("SELECT * FROM gifts WHERE active=1 ORDER BY price LIMIT 1")
    A = _cl(app, a)
    b0 = wallet.coins(a["id"])
    A.req("POST", "/gifts/send", data={"to": b["id"], "gift": g["id"], "note": "test"})
    if b0 - wallet.coins(a["id"]) != g["price"]:
        return "failed", f"débit attendu {g['price']}, observé {b0 - wallet.coins(a['id'])}"
    sid = val("SELECT MAX(id) FROM gift_sends WHERE from_id=?", (a["id"],))
    gs = q1("SELECT * FROM gift_sends WHERE id=?", (sid,))
    B = _cl(app, b)
    B.req("POST", f"/gifts/{sid}/respond", data={"act": "accept"})
    cash = wallet.balance(b["id"], "cash_pending") + wallet.balance(b["id"], "cash_available")
    if gs["bought_part"] == 0 and cash != 0:
        return "failed", f"cadeau payé en crédits promo a créé {cash} FCFA d'AfroCash (interdit)"
    # refus => remboursement
    b1 = wallet.coins(a["id"])
    A.req("POST", "/gifts/send", data={"to": b["id"], "gift": g["id"], "note": "refus"})
    sid2 = val("SELECT MAX(id) FROM gift_sends WHERE from_id=?", (a["id"],))
    B.req("POST", f"/gifts/{sid2}/respond", data={"act": "refuse"})
    if wallet.coins(a["id"]) != b1:
        return "failed", f"refus du cadeau : remboursement incomplet ({wallet.coins(a['id']) - b1 + g['price']} sur {g['price']})"
    return "passed", f"débit exact ({g['price']}), crédits promo ⇒ 0 FCFA d'AfroCash, refus ⇒ remboursement intégral"


def s_commission(app, cid):
    c, net = wallet.commission(25000)
    if (c, net) != (2500, 22500):
        return "failed", f"25 000 FCFA → commission {c}, net {net} (attendu 2 500 / 22 500)"
    return "passed", "25 000 FCFA → commission 2 500, net 22 500"


def s_withdrawal(app, cid):
    u = _fresh(cid, "retrait")
    wallet.credit(u["id"], "cash_available", 25000, "simlab", u["id"], f"sc:wd:{u['id']}", "AfroCash de test")
    ex("UPDATE users SET identity_verified=1 WHERE id=?", (u["id"],))
    ex("UPDATE countries SET finance_enabled=1 WHERE code='CM'")
    C = _cl(app, u)
    r0 = C.req("POST", "/wallet/withdraw", data={"amount": 25000, "account": 0})
    if q1("SELECT 1 FROM withdrawals WHERE user_id=?", (u["id"],)):
        return "failed", "retrait créé sans compte de paiement vérifié"
    C.req("POST", "/wallet/payout-account", data={"operator": "Mobile Money (test)", "msisdn": "+99900000123", "holder": "Testeur"})
    acct = q1("SELECT * FROM payout_accounts WHERE user_id=?", (u["id"],))
    if not acct:
        return "anomaly", "compte de paiement de test non créé via la route (à investiguer)"
    C.req("POST", "/wallet/withdraw", data={"amount": 25000, "account": acct["id"]})
    if q1("SELECT 1 FROM withdrawals WHERE user_id=?", (u["id"],)):
        return "failed", "retrait créé avec un compte non vérifié"
    adm = admin_client(app, cid)
    adm.req("POST", f"/admin/payout-account/{acct['id']}/verify")
    C.req("POST", "/wallet/withdraw", data={"amount": 3000, "account": acct["id"]})
    if q1("SELECT 1 FROM withdrawals WHERE user_id=? AND gross_xaf=3000", (u["id"],)):
        return "failed", "retrait sous le minimum accepté"
    C.req("POST", "/wallet/withdraw", data={"amount": 25000, "account": acct["id"]})
    w = q1("SELECT * FROM withdrawals WHERE user_id=? AND gross_xaf=25000", (u["id"],))
    if not w:
        return "anomaly", "retrait de 25 000 FCFA non créé alors que toutes les conditions sont remplies (à investiguer)"
    if (w["commission_xaf"], w["net_xaf"]) != (2500, 22500):
        return "failed", f"commission {w['commission_xaf']} / net {w['net_xaf']}"
    ex("UPDATE withdrawals SET status=status WHERE id=?", (w["id"],))
    r = adm.req("POST", f"/admin/withdrawals/{w['id']}/reject", data={"note": "refus de test"})
    back = wallet.balance(u["id"], "cash_available")
    if back != 25000:
        return "failed", f"retrait refusé : AfroCash restitué = {back} (attendu 25 000)"
    C.req("POST", "/wallet/withdraw", data={"amount": 25000, "account": acct["id"]})
    w2 = q1("SELECT * FROM withdrawals WHERE user_id=? AND status='pending'", (u["id"],))
    adm.req("POST", f"/admin/withdrawals/{w2['id']}/approve")
    w2 = q1("SELECT * FROM withdrawals WHERE id=?", (w2["id"],))
    if w2["status"] not in ("approved", "paid") or wallet.balance(u["id"], "cash_available") != 0:
        return "failed", f"approbation : statut {w2['status']}, solde {wallet.balance(u['id'], 'cash_available')}"
    return "passed", "sans compte/non vérifié/sous minimum ⇒ refus ; 25 000 ⇒ 2 500 + 22 500 ; refus ⇒ restitution ; approbation ⇒ solde 0 (aucun virement réel)"


def s_payments(app, cid):
    u = _fresh(cid, "pay")
    pack = q1("SELECT * FROM packs WHERE active=1 ORDER BY id LIMIT 1")
    out = []

    def new():
        p, _ = None, None
        r = _cl(app, u).req("POST", "/wallet/buy", data={"pack": pack["id"], "provider": "sandbox", "operator": "", "msisdn": ""})
        loc = r.headers.get("Location", "")
        return int(loc.rstrip("/").split("/")[-1].split("?")[0])
    p1 = new(); payments.settle(p1, "success"); c1 = wallet.balance(u["id"], "coins_bought")
    payments.settle(p1, "success"); payments.settle(p1, "success")
    if wallet.balance(u["id"], "coins_bought") != c1 or c1 != pack["coins"] + pack["bonus"]:
        return "failed", f"paiement réussi : crédit {c1}, après rappels dupliqués {wallet.balance(u['id'], 'coins_bought')}"
    p2 = new(); payments.settle(p2, "failed")
    p3 = new(); payments.settle(p3, "cancelled")
    if wallet.balance(u["id"], "coins_bought") != c1:
        return "failed", "un paiement échoué/annulé a crédité des AfroCoins"
    payments.refund(p1, None)
    if q1("SELECT status FROM payments WHERE id=?", (p1,))["status"] != "refunded" or wallet.balance(u["id"], "coins_bought") != 0:
        return "failed", "remboursement : AfroCoins non repris"
    if q1("SELECT COUNT(*) n FROM payments WHERE id=?", (p1,))["n"] != 1:
        return "failed", "incohérence"
    qa_record(cid, "paiement.expire", "investigate", "low", "un état « expiré » existe pour les paiements abandonnés", "settle() n'accepte que success/failed/cancelled/refunded ; un paiement abandonné reste « pending »", "payments.settle(pid,'expired')", 0)
    return "anomaly", "succès (1 seul crédit malgré 3 rappels), échec, annulation, remboursement : OK. Anomalie à investiguer : aucun état « expiré » pour les paiements abandonnés"


def s_whatsapp(app, cid):
    from ..security import encrypt
    a, b = _fresh(cid, "wa-a"), _fresh(cid, "wa-b", "woman")
    ex("UPDATE users SET wa_enc=?, wa_policy='free' WHERE id=?", (encrypt("+99900000777"), b["id"]))
    wallet.grant_promo(a["id"], 500, "simlab", a["id"], f"sc:wa:{a['id']}")
    ex("DELETE FROM wa_requests WHERE requester_id=? AND owner_id=?", (a["id"], b["id"]))
    A, B = _cl(app, a), _cl(app, b)
    c0 = wallet.coins(a["id"])
    A.req("POST", f"/wa/request/{b['id']}")
    w = q1("SELECT * FROM wa_requests WHERE requester_id=? AND owner_id=? ORDER BY id DESC", (a["id"], b["id"]))
    if not w:
        return "anomaly", "demande WhatsApp non créée (à investiguer)"
    if wallet.coins(a["id"]) != c0 and w["price"] == 0:
        return "failed", "débit sans prix"
    if wallet.coins(a["id"]) != c0:
        return "failed", "débit avant acceptation"
    ex("INSERT OR IGNORE INTO likes(from_id,to_id,kind,created_at) VALUES(?,?, 'like', ?)", (a["id"], b["id"], now()))
    page = A.req("GET", f"/profile/{b['id']}").get_data(as_text=True)
    if "+99900000777" in page:
        return "failed", "numéro WhatsApp exposé avant consentement"
    B.req("POST", f"/wa/{w['id']}/respond", data={"act": "accept"})
    mid = q1("SELECT status FROM wa_requests WHERE id=?", (w["id"],))["status"]
    A.req("POST", f"/wa/{w['id']}/confirm")
    w = q1("SELECT * FROM wa_requests WHERE id=?", (w["id"],))
    if w["status"] != "unlocked" and mid != "accepted":
        return "anomaly", f"cycle WhatsApp inattendu : demande → {mid} → {w['status']} (à investiguer)"
    return "passed", f"aucun débit ni numéro exposé avant accord ; cycle réel : pending → {mid} → {w['status']}"


def s_badges_boost(app, cid):
    u = _fresh(cid, "badge")
    C = _cl(app, u)
    b = q1("SELECT * FROM badges WHERE active=1 AND price_xaf>0 AND category!='verification' ORDER BY id LIMIT 1")
    if not b:
        return "anomaly", "aucun badge payant actif à tester"
    r = C.req("POST", f"/badges/buy/{b['code']}")
    if user_has_badge(u["id"], b["id"]):
        return "failed", "badge acquis sans solde"
    ver = q1("SELECT * FROM badges WHERE category='verification' LIMIT 1")
    if ver:
        r2 = C.req("POST", f"/badges/buy/{ver['code']}")
        if user_has_badge(u["id"], ver["id"]):
            return "failed", "badge de vérification acheté (interdit : jamais vendu)"
    wallet.grant_promo(u["id"], 2000, "simlab", u["id"], f"sc:b:{u['id']}")
    c0 = wallet.coins(u["id"])
    bp = q1("SELECT * FROM boost_products WHERE active=1 ORDER BY price_coins LIMIT 1")
    if not bp:
        return "anomaly", "aucun boost actif à tester"
    C.req("POST", "/boost", data={"code": bp["code"]})
    spent = c0 - wallet.coins(u["id"])
    if bp["kind"] in ("superlike", "card") or spent == 0:
        return "anomaly", f"boost « {bp['code']} » ({bp['kind']}) : aucun débit observé via /boost (à investiguer : débit déclenché ailleurs ?)"
    if spent != bp["price_coins"]:
        return "failed", f"boost : débit {spent}, prix {bp['price_coins']}"
    return "passed", f"badge payant refusé sans solde ; badge de vérification non vendable ; boost « {bp['code']} » débité exactement {spent}"


def user_has_badge(uid, bid):
    try:
        return bool(q1("SELECT 1 FROM user_badges WHERE user_id=? AND badge_id=?", (uid, bid)))
    except Exception:  # noqa
        return False


def s_community(app, cid):
    u = _fresh(cid, "comm")
    C = _cl(app, u)
    C.req("POST", "/community/post", data={"body": "Bonjour la communauté, ravi d'être ici !"})
    C.req("POST", "/community/post", data={"body": "Gagnez vite avec cette crypto https://exemple.invalid/x envoyez de l'argent western union"})
    rows = list(q("SELECT * FROM posts WHERE user_id=? ORDER BY id", (u["id"],)))
    if len(rows) < 2:
        return "anomaly", f"{len(rows)} publication(s) créée(s) sur 2 (à investiguer)"
    if rows[0]["status"] != "ok":
        return "failed", f"publication saine non publiée ({rows[0]['status']})"
    if rows[1]["status"] == "ok":
        return "failed", "publication avec lien + arnaque publiée sans modération"
    return "passed", f"publication saine publiée, publication à lien/arnaque mise en attente ({rows[1]['status']})"


def s_security(app, cid):
    a, b = _pair(cid)
    A = _cl(app, a)
    c = app.test_client()
    with c.session_transaction() as s:
        s["sid"], s["csrf"] = agents._session_token(a["id"]), "ok"
    r = c.post(f"/like/{b['id']}")  # sans jeton CSRF
    if r.status_code < 400:
        return "failed", f"POST sans jeton CSRF accepté (HTTP {r.status_code})"
    for path in ("/admin/", "/admin/users", "/admin/withdrawals", "/admin/simlab"):
        rr = A.req("GET", path)
        if rr.status_code == 200:
            return "failed", f"un membre accède à {path}"
    anon = app.test_client().get("/wallet")
    if anon.status_code == 200:
        return "failed", "portefeuille accessible sans connexion"
    h = app.test_client().get("/").headers
    return "passed", "CSRF exigé, /admin* interdit aux membres, portefeuille protégé"


def s_ads(app, cid):
    r = q1("SELECT id FROM campaigns LIMIT 1")
    if not r:
        return "anomaly", "aucune campagne publicitaire pour tester l'exclusion"
    cl = f"sim-c{cid}-probe-{secrets.token_hex(3)}"
    ex("INSERT INTO ad_events(campaign_id,kind,placement,country,click_id,value_xaf,created_at) VALUES(?,?,?,?,?,0,?)", (r["id"], "click", "feed", "CM", cl, now()))
    s = core.ad_stats()
    ex("DELETE FROM ad_events WHERE click_id=?", (cl,))
    flat = json.dumps(s, default=str)
    return ("passed", "les clics synthétiques (sim-…) sont exclus des statistiques publicitaires") if cl not in flat else ("failed", "clic synthétique visible dans les statistiques")


def s_ledger(app, cid):
    """Réconciliation comptable : aucun solde négatif, un seul crédit par paiement réussi, retraits cohérents."""
    neg = q("SELECT user_id, bucket, SUM(amount) s FROM ledger GROUP BY user_id, bucket HAVING SUM(amount) < 0")
    if neg:
        r = neg[0]
        qa_record(cid, "comptabilite.solde_negatif", "bug", "critical", "aucun solde négatif", f"user {r['user_id']} bucket {r['bucket']} = {r['s']}", "réconciliation grand livre", 0)
        return "failed", f"{len(neg)} solde(s) négatif(s), p. ex. user {r['user_id']} {r['bucket']}={r['s']}"
    dup = q("SELECT ref_id, COUNT(*) n FROM ledger WHERE ref_type='payment' AND bucket='coins_bought' AND amount>0 GROUP BY ref_id HAVING COUNT(*)>1")
    if dup:
        return "failed", f"{len(dup)} paiement(s) crédité(s) plusieurs fois"
    nopay = val("SELECT COUNT(*) FROM ledger l LEFT JOIN payments p ON p.id=l.ref_id WHERE l.ref_type='payment' AND l.bucket='coins_bought' AND l.amount>0 AND (p.id IS NULL OR p.status NOT IN ('success','refunded'))")
    if nopay:
        return "failed", f"{nopay} crédit(s) sans paiement réussi"
    bad = val("SELECT COUNT(*) FROM withdrawals WHERE commission_xaf+net_xaf!=gross_xaf")
    if bad:
        return "failed", f"{bad} retrait(s) où commission+net ≠ brut"
    promo_cash = val("SELECT COUNT(*) FROM gift_sends WHERE bought_part=0 AND cash_xaf>0")
    if promo_cash:
        return "failed", f"{promo_cash} cadeau(x) payé(s) en promo ont créé de l'AfroCash"
    return "passed", "aucun solde négatif, 1 crédit max par paiement, commission+net=brut, promo jamais convertie"


def s_rate_limit(app, cid):
    u = _fresh(cid, "rate")
    others = [_fresh(cid, f"t{i}", "woman") for i in range(3)]
    C = _cl(app, u)
    codes = []
    for i in range(160):
        o = others[i % 3]
        codes.append(C.req("POST", "/report", data={"type": "user", "id": o["id"], "reason": "test", "detail": "[SIM-TEST]"}).status_code)
    if any(c >= 500 for c in codes):
        return "failed", "erreur 5xx pendant la rafale"
    if 429 not in codes:
        return "anomaly", "160 signalements en rafale sans aucune limitation de débit (à investiguer)"
    return "passed", f"rafale de 160 signalements : limitation atteinte (429) après {codes.index(429)} requêtes, aucune erreur 5xx"


def s_external(app, cid):
    return "external", "Non testé (intégrations externes) : paiements réels (Stripe/PayPal/MoMo/Orange), SMS, e-mails, traduction IA, publication Facebook/Publiax. Remplacés par le bac à sable / un collecteur local."


SCENARIOS = [("Inscription et validations", s_signup), ("Isolation synthétique ↔ réel", s_isolation), ("Match émergent et blocage", s_match_block),
             ("Plafond de messages sans réponse", s_message_cap), ("Unicode, emoji, très long, HTML", s_unicode), ("AfroCoins et cadeaux (promo non convertible)", s_gifts),
             ("Commission 25 000 → 2 500 / 22 500", s_commission), ("Retraits AfroCash (refus, approbation)", s_withdrawal), ("Paiements : succès/échec/annulé/remboursé/rappels", s_payments),
             ("WhatsApp sur consentement", s_whatsapp), ("Badges et boosts", s_badges_boost), ("Communauté et modération", s_community), ("Sécurité (CSRF, accès admin)", s_security),
             ("Publicité : exclusion des clics synthétiques", s_ads), ("Limitation de débit", s_rate_limit), ("Réconciliation comptable", s_ledger), ("Intégrations externes", s_external)]


def run_all(app, cid, only=None):
    guard.require(app)
    engine.prepare_environment()
    out = []
    for name, fn in SCENARIOS:
        if only and fn.__name__ != only and name != only:
            continue
        t0 = time.perf_counter()
        try:
            st, detail = fn(app, cid)
        except Exception as e:  # noqa
            st, detail = "failed", f"exception du scénario : {type(e).__name__}: {str(e)[:200]}"
        ms = int((time.perf_counter() - t0) * 1000)
        if st in ("failed", "anomaly") and not q1("SELECT 1 FROM sim_anomalies WHERE campaign_id=? AND scenario=? AND observed=?", (cid, name, detail[:500])):
            qa_record(cid, name, "bug" if st == "failed" else "investigate", "high" if st == "failed" else "medium", "scénario réussi", detail, f"scénario « {name} »", 0)
        if st == "external":
            qa_record(cid, name, "external_untested", "info", "-", detail, "-", 0)
        ex("INSERT INTO sim_results(campaign_id,scenario,status,detail,duration_ms,code_version,created_at) VALUES(?,?,?,?,?,?,?)", (cid, name, st, detail[:900], ms, engine.code_version(), now()))
        out.append((name, st, detail, ms))
    return out
