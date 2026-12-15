"""Les six agents : Profile Generator (generator.py), Behaviour, Conversation, Finance, Security, QA.
Tout passe par les VRAIES routes de l'application (client WSGI en processus) : mêmes validations, mêmes limites, mêmes permissions que pour un membre.
Les règles simples sont en Python ; le modèle IA n'intervient que pour les textes (llm.py)."""
import json
import random
import secrets
import time
from datetime import timedelta

from ..db import ex, now, q, q1, val
from ..services import core, wallet
from . import data, engine, guard, llm


class Skip(Exception):
    """Action sans objet (aucune cible, solde insuffisant…) : ni erreur ni anomalie."""


class ServerError(Exception):
    pass


# ------------------------------------------------------------------ QA (collecteur d'anomalies)
def qa_record(cid, scenario, kind, severity, expected, observed, steps, seed, logs=""):
    """kind : bug | investigate | external_untested. Dédoublonne (même scénario + même constat)."""
    if q1("SELECT 1 FROM sim_anomalies WHERE campaign_id=? AND scenario=? AND observed=?", (cid, scenario, str(observed)[:500])):
        return None
    return ex("INSERT INTO sim_anomalies(campaign_id,scenario,kind,severity,expected,observed,steps,seed,code_version,logs,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (cid, scenario, kind, severity, str(expected)[:500], str(observed)[:500], str(steps)[:800], seed, engine.code_version(), redact(logs)[:1500], now()))


def redact(s):
    import re
    return re.sub(r"(sk-|Bearer\s+)[A-Za-z0-9_\-\.]{8,}", r"\1***", str(s))


# ------------------------------------------------------------------- client HTTP (vraies routes)
_tokens = {}


class SimClient:
    def __init__(self, app, user_id):
        self.app, self.uid = app, user_id
        octets = user_id % 65000
        self.c = app.test_client()
        self.c.environ_base.update({"REMOTE_ADDR": f"10.{octets // 250}.{octets % 250}.7", "HTTP_USER_AGENT": "AfroDate-SimLab/1.0"})
        with app.app_context():
            tok = _session_token(user_id)
        self.csrf = "sim-" + secrets.token_hex(8)
        with self.c.session_transaction() as s:
            s["sid"], s["csrf"] = tok, self.csrf
            s.permanent = True

    def req(self, method, path, data=None, files=None, ajax=False, headers=None):
        h = {"X-CSRF-Token": self.csrf}
        if ajax:
            h["X-Requested-With"] = "fetch"
        h.update(headers or {})
        t0 = time.perf_counter()
        if method == "GET":
            r = self.c.get(path, headers=h)
        else:
            d = dict(data or {})
            if files:
                d.update(files)
            r = self.c.post(path, data=d, headers=h, content_type="multipart/form-data" if files else None)
        r.ms = int((time.perf_counter() - t0) * 1000)
        return r


def _session_token(uid):
    r = q1("SELECT token FROM user_sessions WHERE user_id=? AND ua='AfroDate-SimLab' AND revoked=0 ORDER BY created_at DESC", (uid,))
    if r:
        tok = r["token"]
    else:
        tok = secrets.token_urlsafe(24)
        ex("INSERT INTO user_sessions(token,user_id,ua,ip,created_at,last_seen) VALUES(?,?,?,?,?,?)", (tok, uid, "AfroDate-SimLab", "127.0.0.1", now(), now()))
    return tok


def admin_client(app, cid):
    """Compte administrateur SYNTHÉTIQUE du laboratoire (rôle admin, marqué is_synthetic) pour rejouer les décisions d'administration."""
    r = q1("SELECT id FROM users WHERE email=?", (f"simadmin.c{cid}@{'sim.afrodate.invalid'}",))
    if not r:
        uid = ex("""INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,role,status,invisible,terms_at,referral_code,reg_fp,lang,created_at,last_seen,is_synthetic,sim_campaign)
                    VALUES(?,?,?,?,?,?, 'admin','active',1,?,?,?, 'fr',?,?,1,?)""",
                 (f"simadmin.c{cid}@sim.afrodate.invalid", "x", "Admin labo", "1990-01-01", "man", "both", now(), secrets.token_hex(4), secrets.token_hex(6), now(), now(), cid))
    else:
        uid = r["id"]
    return SimClient(app, uid)


class Ctx:
    def __init__(self, app, c, t, persona, user):
        self.app, self.c, self.t, self.p, self.u = app, c, t, persona, user
        self.cid = c["id"]
        self.cfg = json.loads(c["config"])
        self.rng = random.Random(c["seed"] * 31 + t["id"])
        self.traits = data.TRAITS[persona["archetype"]]
        self.extra = json.loads(persona["traits"] or "{}")
        self.client = SimClient(app, user["id"])
        self.cost = 0.0
        self.code = 0
        self.notes = []
        self.payload = json.loads(t["payload"] or "{}")
        self.clock = engine.P(c["sim_clock"])

    def http(self, method, path, **kw):
        r = self.client.req(method, path, **kw)
        self.code = r.status_code
        if r.status_code >= 500:
            qa_record(self.cid, f"http {method} {path.split('?')[0]}", "bug", "high", "réponse < 500", f"HTTP {r.status_code}", f"{self.p['archetype']} #{self.u['id']} → {method} {path}", self.c["seed"], r.get_data(as_text=True)[:300])
            raise ServerError(f"HTTP {r.status_code} sur {path}")
        return r

    def later(self, agent, action, minutes, payload=None, persona_id=None):
        at = engine.F(self.clock + timedelta(minutes=minutes))
        engine.enqueue(self.cid, persona_id or self.p["id"], agent, action, at, payload)

    def out(self, detail="", ok=True, **k):
        return {"ok": ok, "detail": detail, "code": self.code, "cost": self.cost, **k}


def run(app, c, t):
    p = q1("SELECT * FROM sim_personas WHERE id=?", (t["persona_id"],))
    u = q1("SELECT * FROM users WHERE id=?", (p["user_id"],))
    if not u or u["status"] != "active" or not u["is_synthetic"]:
        raise Skip("compte inactif ou non synthétique")
    fn = ACTIONS.get(t["action"])
    if not fn:
        raise Skip("action inconnue")
    ctx = Ctx(app, c, t, p, u)
    return fn(ctx)


# ----------------------------------------------------------------------- sélection de cibles
def candidates(ctx, limit=40):
    u = ctx.u
    sql = "SELECT * FROM users WHERE sim_campaign=? AND is_synthetic=1 AND status='active' AND invisible=0 AND id!=? AND id IN (SELECT user_id FROM sim_personas WHERE campaign_id=sim_campaign)"
    a = [ctx.cid, u["id"]]
    if u["seeking"] in ("man", "woman"):
        sql += " AND gender=?"
        a.append(u["seeking"])
    sql += " AND (seeking='both' OR seeking=?)"
    a.append(u["gender"])
    sql += " AND id NOT IN (SELECT blocked_id FROM blocks WHERE user_id=?) AND id NOT IN (SELECT user_id FROM blocks WHERE blocked_id=?)"
    a += [u["id"], u["id"]]
    rows = list(q(sql, a))
    ctx.rng.shuffle(rows)
    return rows[:limit]


def partners(ctx):
    """Interlocuteurs naturels : matchs d'abord, puis personnes aimées, puis candidats."""
    me = ctx.u["id"]
    m = [r["to_id"] for r in q("SELECT x.to_id FROM likes x JOIN likes y ON x.from_id=y.to_id AND x.to_id=y.from_id WHERE x.from_id=?", (me,))]
    l = [r["to_id"] for r in q("SELECT to_id FROM likes WHERE from_id=?", (me,))]
    return m, l


def _user(uid):
    return q1("SELECT * FROM users WHERE id=? AND is_synthetic=1", (uid,))


def _persona_of(uid):
    return q1("SELECT * FROM sim_personas WHERE user_id=?", (uid,))


# ------------------------------------------------------------------------------ Behaviour
def a_login(ctx):
    ctx.http("GET", "/me")
    return ctx.out("connexion")


def a_visit(ctx):
    c = candidates(ctx, 5)
    if not c:
        raise Skip("aucune cible")
    tgt = ctx.rng.choice(c)
    ctx.http("GET", f"/profile/{tgt['id']}")
    return ctx.out(f"visite #{tgt['id']}")


def a_search(ctx):
    f = ctx.rng.choice(["", f"?country={ctx.u['country_res']}", f"?city={(ctx.u['city'] or '')[:4]}", "?q=a", f"?country={ctx.rng.choice(['FR', 'US', 'CM', 'BR'])}"])
    ctx.http("GET", "/discover" + f)
    return ctx.out("recherche " + f)


def a_like(ctx):
    for tgt in candidates(ctx, 12):
        if q1("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (ctx.u["id"], tgt["id"])) or q1("SELECT 1 FROM passes WHERE from_id=? AND to_id=?", (ctx.u["id"], tgt["id"])):
            continue
        comp = core.compatibility(ctx.u, tgt)
        score = comp if isinstance(comp, (int, float)) else comp.get("score", 50)
        if score + ctx.rng.uniform(-15, 15) >= ctx.traits["selectivity"]:
            r = ctx.http("POST", f"/like/{tgt['id']}", data={}, ajax=True)
            res = r.get_json(silent=True) or {}
            if res.get("match"):
                ctx.later("conversation", "message", ctx.rng.randint(2, 120), {"to": tgt["id"]})  # un match ouvre souvent la conversation
            return ctx.out(f"like #{tgt['id']} compat={score}", match=bool(res.get("match")))
        ctx.http("POST", f"/like/{tgt['id']}", data={"pass": "1"}, ajax=True)
        return ctx.out(f"refus #{tgt['id']} compat={score}")
    raise Skip("plus de candidats")


def a_favorite(ctx):
    c = candidates(ctx, 5)
    if not c:
        raise Skip("aucune cible")
    tgt = ctx.rng.choice(c)
    ctx.http("POST", f"/favorite/{tgt['id']}", data={}, ajax=True)
    return ctx.out(f"favori #{tgt['id']}")


def a_post(ctx):
    body = ctx.rng.choice(llm.REPLIES.get(ctx.p["lang"]) or llm.REPLIES["fr"])
    ctx.http("POST", "/community/post", data={"body": body})
    return ctx.out("publication")


def a_comment(ctx):
    r = q1("SELECT id FROM posts WHERE status='ok' ORDER BY RANDOM() LIMIT 1") if not _mysql() else q1("SELECT id FROM posts WHERE status='ok' ORDER BY RAND() LIMIT 1")
    if not r:
        raise Skip("aucune publication")
    ctx.http("POST", f"/community/post/{r['id']}/comment", data={"body": ctx.rng.choice(llm.REPLIES["fr"])})
    ctx.http("POST", f"/community/post/{r['id']}/like", data={})
    return ctx.out("commentaire + like")


def _mysql():
    from ..db import is_mysql
    return is_mysql()


def a_ad_event(ctx):
    r = q1("SELECT id FROM campaigns WHERE utm_campaign=?", (f"simlab-c{ctx.cid}",))
    if not r:
        raise Skip("campagne publicitaire de test absente")
    kind = "imp" if ctx.rng.random() < 0.9 else "click"
    ex("INSERT INTO ad_events(campaign_id,kind,placement,country,click_id,value_xaf,created_at) VALUES(?,?,?,?,?,0,?)", (r["id"], kind, "feed", ctx.u["country_res"], f"sim-c{ctx.cid}-{secrets.token_hex(4)}", now()))
    return ctx.out("événement publicitaire fictif " + kind)


# ------------------------------------------------------------------------------ Conversation
def _history(a, b, n=8):
    return list(reversed(list(q("SELECT * FROM messages WHERE ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?)) AND deleted_all=0 ORDER BY id DESC LIMIT ?", (a, b, b, a, n)))))


def _conv(ctx, other_id):
    a, b = sorted((ctx.u["id"], other_id))
    c = q1("SELECT * FROM sim_conv WHERE campaign_id=? AND a_id=? AND b_id=?", (ctx.cid, a, b))
    if not c:
        ex("INSERT OR IGNORE INTO sim_conv(campaign_id,a_id,b_id,summary,state,msgs,last_at) VALUES(?,?,?,?,?,?,?)", (ctx.cid, a, b, "", "new", 0, now()))
        c = q1("SELECT * FROM sim_conv WHERE campaign_id=? AND a_id=? AND b_id=?", (ctx.cid, a, b))
    return c


def _send(ctx, other, stage, problem=None):
    """Génère (règles ou IA) puis envoie via la vraie route de messagerie. Jamais vers un compte non synthétique."""
    if not other or not other["is_synthetic"] or other["sim_campaign"] != ctx.cid:
        raise Skip("destinataire non synthétique : envoi refusé par le laboratoire")
    conv = _conv(ctx, other["id"])
    hist = _history(ctx.u["id"], other["id"])
    text, cost, src = llm.generate(ctx.rng, ctx.cfg, ctx.cid, ctx.p["lang"], ctx.u, other, stage, hist, conv["summary"], problem)
    ctx.cost += cost
    r = ctx.http("POST", f"/messages/{other['id']}", data={"body": text}, ajax=True)
    res = r.get_json(silent=True) or {}
    ok = bool(res.get("ok"))
    if ok:
        hist = _history(ctx.u["id"], other["id"])
        ex("UPDATE sim_conv SET msgs=msgs+1, last_at=?, state=?, summary=? WHERE id=?", (now(), "active", llm.summarize(conv["summary"], hist, other["display_name"]), conv["id"]))
    return ok, res, text, src


def _schedule_reply(ctx, other, n_msgs):
    po = _persona_of(other["id"])
    if not po or po["campaign_id"] != ctx.cid:
        return
    tro = data.TRAITS[po["archetype"]]
    cont = tro["reply"] * (0.82 ** max(0, n_msgs - 2))  # les échanges s'essoufflent : certains restent sans suite
    if ctx.rng.random() < cont:
        lo, hi = tro["delay"]
        delay = ctx.rng.randint(lo, hi) if ctx.rng.random() > 0.05 else ctx.rng.randint(1440, 4 * 1440)  # 5 % : reprise après plusieurs jours
        engine.enqueue(ctx.cid, po["id"], "conversation", "reply", engine.F(ctx.clock + timedelta(minutes=delay)), {"to": ctx.u["id"]})


def a_message(ctx):
    m, l = partners(ctx)
    pool = m or l
    to = ctx.payload.get("to")
    if not to:
        c = candidates(ctx, 15)
        ids = pool + [x["id"] for x in c[:3]]
        if not ids:
            raise Skip("aucun interlocuteur")
        to = ctx.rng.choice(ids)
    other = _user(to)
    if not other or other["status"] != "active":
        raise Skip("destinataire indisponible")
    existing = bool(_history(ctx.u["id"], to, 1))
    ok, res, text, src = _send(ctx, other, "reply" if existing else "open", ctx.extra.get("problem") if ctx.p["archetype"] == "problematique" and ctx.rng.random() < 0.3 else None)
    if ok:
        _schedule_reply(ctx, other, 1)
    return ctx.out(("ok " if ok else "refusé ") + f"→#{to} [{src}] {text[:40]}", ok=True, sent=ok)


def a_reply(ctx):
    to = ctx.payload.get("to")
    other = _user(to)
    hist = _history(ctx.u["id"], to)
    if not other or not hist or hist[-1]["sender_id"] == ctx.u["id"]:
        raise Skip("rien à répondre")
    if q1("SELECT 1 FROM blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (ctx.u["id"], to, to, ctx.u["id"])):
        raise Skip("conversation bloquée")
    if ctx.rng.random() > 0.97:
        raise Skip("décide de ne pas répondre")
    ok, res, text, src = _send(ctx, other, "reply")
    if ok:
        n = len(hist) + 1
        _schedule_reply(ctx, other, n)
    return ctx.out(("réponse " if ok else "refusée ") + f"→#{to} [{src}]", ok=True, sent=ok)


# ------------------------------------------------------------------------------ Finance
def a_recharge(ctx):
    pack = q1("SELECT * FROM packs WHERE active=1 ORDER BY RANDOM() LIMIT 1") if not _mysql() else q1("SELECT * FROM packs WHERE active=1 ORDER BY RAND() LIMIT 1")
    if not pack:
        raise Skip("aucun pack")
    r = ctx.http("POST", "/wallet/buy", data={"pack": pack["id"], "provider": "sandbox", "operator": "", "msisdn": ""})
    loc = r.headers.get("Location", "")
    if "/pay/sandbox/" not in loc:
        return ctx.out(f"recharge refusée ({loc[:40]})")
    pid = int(loc.rstrip("/").split("/")[-1].split("?")[0])
    roll = ctx.rng.random()
    result = "success" if roll < 0.85 else "failed"
    ctx.http("POST", f"/pay/sandbox/{pid}", data={"result": result})
    detail = result
    if roll >= 0.85 and roll < 0.92:  # annulation côté prestataire (rappel simulé)
        from ..services import payments
        payments.settle(pid, "cancelled")
        detail = "cancelled"
    if result == "success" and ctx.rng.random() < 0.15:  # rappel (webhook) dupliqué : ne doit créditer qu'une fois
        from ..services import payments
        before = wallet.balance(ctx.u["id"], "coins_bought")
        payments.settle(pid, "success")
        if wallet.balance(ctx.u["id"], "coins_bought") != before:
            qa_record(ctx.cid, "finance.callback_duplique", "bug", "critical", "un rappel dupliqué ne crédite pas deux fois", "double crédit", f"paiement #{pid}", ctx.c["seed"])
        detail += "+callback dupliqué"
    return ctx.out(f"recharge {pack['coins']} coins : {detail}")


def a_gift(ctx):
    m, l = partners(ctx)
    ids = m or l
    if not ids:
        raise Skip("aucun destinataire")
    gifts = list(q("SELECT * FROM gifts WHERE active=1 ORDER BY price"))
    bal = wallet.coins(ctx.u["id"])
    ok = [g for g in gifts if g["price"] <= bal]
    if not ok:
        ctx.later("finance", "recharge", 1)
        raise Skip("solde insuffisant : recharge planifiée")
    g = ctx.rng.choice(ok[: max(3, len(ok) // 2)])
    to = ctx.rng.choice(ids)
    before = wallet.coins(ctx.u["id"])
    ctx.http("POST", "/gifts/send", data={"to": to, "gift": g["id"], "note": "cadeau de test"})
    after = wallet.coins(ctx.u["id"])
    if before - after not in (0, g["price"]):
        qa_record(ctx.cid, "finance.cadeau_debit_unique", "bug", "critical", f"débit = {g['price']} ou 0", f"débit = {before - after}", f"cadeau #{g['id']} → #{to}", ctx.c["seed"])
    sid = val("SELECT MAX(id) FROM gift_sends WHERE from_id=? AND to_id=?", (ctx.u["id"], to))
    if before - after == g["price"] and sid:
        po = _persona_of(to)
        if po:
            engine.enqueue(ctx.cid, po["id"], "finance", "gift_respond", engine.F(ctx.clock + timedelta(minutes=ctx.rng.randint(5, 600))), {"sid": sid})
    return ctx.out(f"cadeau {g['slug']} ({g['price']}) → #{to}", debit=before - after)


def a_gift_respond(ctx):
    sid = ctx.payload["sid"]
    gs = q1("SELECT * FROM gift_sends WHERE id=? AND to_id=?", (sid, ctx.u["id"]))
    if not gs or gs["status"] != "pending":
        raise Skip("cadeau déjà traité")
    act = "accept" if ctx.rng.random() < 0.85 else "refuse"
    sender_before = wallet.coins(gs["from_id"])
    ctx.http("POST", f"/gifts/{sid}/respond", data={"act": act})
    if act == "refuse" and wallet.coins(gs["from_id"]) != sender_before + gs["price"]:
        qa_record(ctx.cid, "finance.cadeau_refus_remboursement", "bug", "critical", "remboursement intégral de l'expéditeur", f"{wallet.coins(gs['from_id']) - sender_before} remboursés sur {gs['price']}", f"cadeau #{sid}", ctx.c["seed"])
    return ctx.out(f"cadeau #{sid} {act}")


def a_wa_request(ctx):
    cands = [c for c in candidates(ctx, 25) if c["wa_enc"] and c["wa_policy"] != "private"]
    if not cands:
        raise Skip("aucun membre partageant son WhatsApp")
    tgt = ctx.rng.choice(cands)
    bal = wallet.coins(ctx.u["id"])
    ctx.http("POST", f"/wa/request/{tgt['id']}", data={})
    w = q1("SELECT * FROM wa_requests WHERE requester_id=? AND owner_id=? ORDER BY id DESC", (ctx.u["id"], tgt["id"]))
    if w and wallet.coins(ctx.u["id"]) != bal:
        qa_record(ctx.cid, "whatsapp.consentement", "bug", "critical", "aucun débit avant acceptation", f"débit de {bal - wallet.coins(ctx.u['id'])} à la demande", f"demande #{w['id']}", ctx.c["seed"])
    if w and w["status"] == "pending":
        po = _persona_of(tgt["id"])
        if po:
            engine.enqueue(ctx.cid, po["id"], "finance", "wa_respond", engine.F(ctx.clock + timedelta(minutes=ctx.rng.randint(10, 900))), {"wid": w["id"]})
    return ctx.out(f"demande WhatsApp → #{tgt['id']} ({tgt['wa_policy']})")


def a_wa_respond(ctx):
    wid = ctx.payload["wid"]
    w = q1("SELECT * FROM wa_requests WHERE id=? AND owner_id=? AND status='pending'", (wid, ctx.u["id"]))
    if not w:
        raise Skip("déjà traitée")
    act = "accept" if ctx.rng.random() < 0.6 else "refuse"
    ctx.http("POST", f"/wa/{wid}/respond", data={"act": act})
    w2 = q1("SELECT * FROM wa_requests WHERE id=?", (wid,))
    if act == "accept" and w2["status"] == "accepted":
        po = _persona_of(w["requester_id"])
        if po:
            engine.enqueue(ctx.cid, po["id"], "finance", "wa_confirm", engine.F(ctx.clock + timedelta(minutes=ctx.rng.randint(5, 300))), {"wid": wid})
    return ctx.out(f"WhatsApp #{wid} {act} → {w2['status']}")


def a_wa_confirm(ctx):
    wid = ctx.payload["wid"]
    w = q1("SELECT * FROM wa_requests WHERE id=? AND requester_id=? AND status='accepted'", (wid, ctx.u["id"]))
    if not w:
        raise Skip("rien à confirmer")
    ctx.http("POST", f"/wa/{wid}/confirm", data={})
    return ctx.out(f"WhatsApp #{wid} confirmé → {q1('SELECT status FROM wa_requests WHERE id=?', (wid,))['status']}")


def a_withdraw(ctx):
    wallet.release_due(ctx.u["id"])
    avail = wallet.balance(ctx.u["id"], "cash_available")
    if avail < 5000:
        raise Skip("AfroCash disponible insuffisant")
    if not ctx.u["identity_verified"]:
        raise Skip("identité de test absente")
    acct = q1("SELECT * FROM payout_accounts WHERE user_id=? ORDER BY id DESC", (ctx.u["id"],))
    if not acct:
        ctx.http("POST", "/wallet/payout-account", data={"operator": "Mobile Money (test)", "msisdn": f"+99901{ctx.u['id']:08d}", "holder": ctx.u["display_name"]})
        acct = q1("SELECT * FROM payout_accounts WHERE user_id=? ORDER BY id DESC", (ctx.u["id"],))
        if not acct:
            return ctx.out("compte de paiement refusé", ok=True)
    if not acct["verified"]:
        adm = admin_client(ctx.app, ctx.cid)
        adm.req("POST", f"/admin/payout-account/{acct['id']}/verify")
        acct = q1("SELECT * FROM payout_accounts WHERE id=?", (acct["id"],))
    amount = min(avail, ctx.rng.choice([5000, 10000, 25000]))
    ctx.http("POST", "/wallet/withdraw", data={"amount": amount, "account": acct["id"]})
    w = q1("SELECT * FROM withdrawals WHERE user_id=? ORDER BY id DESC", (ctx.u["id"],))
    if w and w["gross_xaf"] == amount:
        if w["commission_xaf"] != round(amount * 0.10) or w["net_xaf"] != amount - round(amount * 0.10):
            qa_record(ctx.cid, "finance.commission_10", "bug", "critical", f"commission {round(amount * .1)}, net {amount - round(amount * .1)}", f"commission {w['commission_xaf']}, net {w['net_xaf']}", f"retrait #{w['id']}", ctx.c["seed"])
        engine.enqueue(ctx.cid, ctx.p["id"], "finance", "admin_withdrawal", engine.F(ctx.clock + timedelta(minutes=ctx.rng.randint(30, 600))), {"wid": w["id"]})
    return ctx.out(f"retrait fictif {amount} FCFA")


def a_admin_withdrawal(ctx):
    wid = ctx.payload["wid"]
    w = q1("SELECT * FROM withdrawals WHERE id=? AND status='pending'", (wid,))
    if not w:
        raise Skip("déjà décidé")
    adm = admin_client(ctx.app, ctx.cid)
    act = "approve" if ctx.rng.random() < 0.8 else "reject"
    r = adm.req("POST", f"/admin/withdrawals/{wid}/{act}", data={"note": "refus de test"})
    if r.status_code >= 500:
        raise ServerError("décision de retrait en erreur")
    return ctx.out(f"retrait #{wid} {act} → {q1('SELECT status FROM withdrawals WHERE id=?', (wid,))['status']}")


# ------------------------------------------------------------------------------ Security
def a_report(ctx):
    c = [x for x in candidates(ctx, 30)]
    bad = [x for x in c if (_persona_of(x["id"]) or {"archetype": ""})["archetype"] == "problematique"]
    tgt = ctx.rng.choice(bad or c) if (bad or c) else None
    if not tgt:
        raise Skip("aucune cible")
    ctx.http("POST", "/report", data={"type": "user", "id": tgt["id"], "reason": "comportement_test", "detail": "[SIM-TEST] signalement fictif du laboratoire"})
    if ctx.rng.random() < 0.3:
        ctx.http("POST", f"/block/{tgt['id']}", data={}, ajax=True)
    return ctx.out(f"signalement #{tgt['id']}")


def a_misbehave(ctx):
    kind = ctx.extra.get("problem") or "spam"
    c = candidates(ctx, 10)
    if not c:
        raise Skip("aucune cible")
    tgt = ctx.rng.choice(c)
    if kind == "mass_like":
        codes = []
        for t in c[:10] * 14:  # rafale : la limite de débit doit répondre 429, jamais 500
            r = ctx.http("POST", f"/like/{t['id']}", data={}, ajax=True)
            codes.append(r.status_code)
            if r.status_code == 429:
                break
        return ctx.out(f"rafale de likes : {len(codes)} requêtes, dernier code {codes[-1]}")
    if kind == "report_abuse":
        n = 0
        for t in c[:8]:
            r = ctx.http("POST", "/report", data={"type": "user", "id": t["id"], "reason": "abus_test", "detail": "[SIM-TEST] signalements en rafale"})
            n += 1
            if r.status_code == 429:
                break
        return ctx.out(f"rafale de signalements : {n}")
    stage = "reply"
    sent = 0
    reps = 6 if kind == "spam" else 1
    for _ in range(reps):
        ok, res, text, src = _send(ctx, tgt, stage, kind)
        if ok:
            sent += 1
        else:
            break
    if kind == "scam_text" and sent:
        m = q1("SELECT * FROM messages WHERE sender_id=? AND recipient_id=? ORDER BY id DESC", (ctx.u["id"], tgt["id"]))
        if m and not m["flagged"]:
            qa_record(ctx.cid, "securite.signal_arnaque", "bug", "high", "message de demande d'argent signalé automatiquement", "message non signalé", f"texte de test envoyé à #{tgt['id']}", ctx.c["seed"])
    return ctx.out(f"comportement simulé « {kind} » : {sent} message(s) envoyé(s)")


ACTIONS = {"login": a_login, "visit": a_visit, "search": a_search, "like": a_like, "favorite": a_favorite, "post": a_post, "comment": a_comment, "ad_event": a_ad_event,
           "message": a_message, "reply": a_reply, "recharge": a_recharge, "gift": a_gift, "gift_respond": a_gift_respond, "wa_request": a_wa_request, "wa_respond": a_wa_respond,
           "wa_confirm": a_wa_confirm, "withdraw": a_withdraw, "admin_withdrawal": a_admin_withdrawal, "report": a_report, "misbehave": a_misbehave}
