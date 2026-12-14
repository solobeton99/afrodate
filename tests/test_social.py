import json
import re

from afrodate.db import ex, q, q1, val, now
from conftest import csrf_of


def T(c, path="/community"):
    return csrf_of(c, path)


def test_social_pages_load(app, make_user):
    c, _ = make_user("s1@test.io")
    for p in ("/forum", "/polls", "/rooms", "/lives", "/speed", "/testimonials", "/me/tickets", "/community", "/events", "/play"):
        assert c.get(p).status_code == 200, p
    with app.app_context():
        assert val("SELECT COUNT(*) FROM forum_cats") >= 5 and val("SELECT COUNT(*) FROM rooms") >= 3


def test_forum_topic_reply_moderation_and_lock(app, make_user):
    c, uid = make_user("f1@test.io", "Fanny")
    with app.app_context():
        cid = q1("SELECT id FROM forum_cats ORDER BY id")["id"]
    t = T(c, f"/forum/c/{cid}")
    r = c.post(f"/forum/c/{cid}/new", data=dict(csrf_token=t, title="Premier rendez-vous", body="Des idées ?"))
    assert r.status_code == 302
    with app.app_context():
        tid = q1("SELECT id, status FROM forum_topics")["id"]
        assert q1("SELECT status FROM forum_topics WHERE id=?", (tid,))["status"] == "ok"
    c.post(f"/forum/t/{tid}", data=dict(csrf_token=t, body="Un café en journée !"))
    assert "café en journée" in c.get(f"/forum/t/{tid}").get_data(as_text=True)
    # lien => modération préalable, invisible pour les autres
    c.post(f"/forum/c/{cid}/new", data=dict(csrf_token=t, title="Promo", body="Visitez http://exemple.com"))
    with app.app_context():
        assert q1("SELECT status FROM forum_topics WHERE title='Promo'")["status"] == "pending"
    # un simple membre ne peut pas modérer
    assert c.post(f"/forum/t/{tid}/mod", data=dict(csrf_token=t, act="lock")).status_code == 403
    m, _ = make_user("m1@test.io", "Modo", role="moderator")
    m.post(f"/forum/t/{tid}/mod", data=dict(csrf_token=T(m, f"/forum/t/{tid}"), act="lock"))
    c.post(f"/forum/t/{tid}", data=dict(csrf_token=t, body="Réponse après verrou"))
    assert "Réponse après verrou" not in c.get(f"/forum/t/{tid}").get_data(as_text=True)


def test_poll_vote_once_and_change(app, make_user):
    a, _ = make_user("p1@test.io", "Paul")
    b, _ = make_user("p2@test.io", "Pierre")
    t = T(a, "/polls")
    a.post("/polls", data=dict(csrf_token=t, question="Quel plat pour un dîner ?", option=["Mafé", "Ndolé", "Thieb"], days="3"))
    with app.app_context():
        pid = q1("SELECT id FROM polls")["id"]
        opts = [r["id"] for r in q("SELECT id FROM poll_options WHERE poll_id=? ORDER BY id", (pid,))]
        assert len(opts) == 3
    tb = T(b, "/polls")
    b.post(f"/polls/{pid}/vote", data=dict(csrf_token=tb, option=opts[0]))
    b.post(f"/polls/{pid}/vote", data=dict(csrf_token=tb, option=opts[1]))  # changement de vote, pas de doublon
    b.post(f"/polls/{pid}/vote", data=dict(csrf_token=tb, option=99999))  # option étrangère refusée
    with app.app_context():
        assert val("SELECT COUNT(*) FROM poll_votes WHERE poll_id=?", (pid,)) == 1
        assert q1("SELECT option_id FROM poll_votes WHERE poll_id=?", (pid,))["option_id"] == opts[1]
    assert b.post(f"/polls/{pid}/delete", data=dict(csrf_token=tb)).status_code == 403


def test_room_chat_blocks_links_and_polls(app, make_user):
    a, _ = make_user("r1@test.io", "Rita")
    b, _ = make_user("r2@test.io", "Remi")
    with app.app_context():
        rid = q1("SELECT id FROM rooms")["id"]
        ex("UPDATE rooms SET slow_seconds=0")
    t = T(a, f"/rooms/{rid}")
    assert a.post(f"/rooms/{rid}", data=dict(csrf_token=t, body="Bonsoir tout le monde")).get_json()["ok"]
    r = a.post(f"/rooms/{rid}", data=dict(csrf_token=t, body="Gagne de l'argent http://x.co"))
    assert r.status_code == 400
    rows = b.get(f"/rooms/{rid}/poll?after=0").get_json()
    assert [m["body"] for m in rows] == ["Bonsoir tout le monde"]


def test_live_needs_verification_validation_and_embed(app, make_user):
    h, hid = make_user("l1@test.io", "Hôte")
    t = T(h, "/lives")
    h.post("/lives/new", data=dict(csrf_token=t, title="Live", starts_at="2030-01-01T20:00"))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM lives") == 0  # photo non vérifiée
        ex("UPDATE users SET photo_verified=1 WHERE id=?", (hid,))
    h.post("/lives/new", data=dict(csrf_token=t, title="Live", starts_at="2030-01-01T20:00", stream_url="https://evil.example.com/x"))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM lives") == 0  # hôte de diffusion non autorisé
    h.post("/lives/new", data=dict(csrf_token=t, title="Live", starts_at="2030-01-01T20:00", stream_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
    with app.app_context():
        lid = q1("SELECT id, status FROM lives")["id"]
    other, _ = make_user("l2@test.io")
    assert other.get(f"/lives/{lid}").status_code == 404  # pas encore validé
    m, _ = make_user("lm@test.io", role="moderator")
    m.post(f"/lives/{lid}", data=dict(csrf_token=T(m, "/lives"), act="approve"))
    h.post(f"/lives/{lid}", data=dict(csrf_token=t, act="go"))
    html = other.get(f"/lives/{lid}").get_data(as_text=True)
    assert "youtube-nocookie.com/embed/dQw4w9WgXcQ" in html
    to = T(other, f"/lives/{lid}")
    other.post(f"/lives/{lid}", data=dict(csrf_token=to, act="chat", body="Bravo !"))
    assert other.get(f"/lives/{lid}/poll?after=0").get_json()[0]["body"] == "Bravo !"


def test_speed_dating_flow_and_match(app, make_user):
    a, aid = make_user("sd1@test.io", "Adam", gender="man", seeking="woman")
    b, bid = make_user("sd2@test.io", "Berthe", gender="woman", seeking="man")
    with app.app_context():
        ex("UPDATE users SET photo_verified=1 WHERE id IN (?,?)", (aid, bid))
        sid = ex("INSERT INTO speed_sessions(title,starts_at,round_seconds,rounds,capacity,created_at) VALUES('Session',?,60,2,10,?)", (now(delta_minutes=30), now()))
    for c in (a, b):
        c.post(f"/speed/{sid}/join", data=dict(csrf_token=T(c, "/speed")))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM speed_entries WHERE session_id=?", (sid,)) == 2
        ex("UPDATE speed_sessions SET starts_at=? WHERE id=?", (now(), sid))
    html = a.get(f"/speed/{sid}").get_data(as_text=True)
    assert "Berthe" in html  # partenaire de la manche 1
    a.post(f"/speed/{sid}/say", data=dict(csrf_token=T(a, "/speed"), body="Salut Berthe"))
    # choix mutuels -> match créé (likes réciproques)
    for c, to in ((a, bid), (b, aid)):
        c.post(f"/speed/{sid}/choose", data=dict(csrf_token=T(c, "/speed"), to=to, interested="1"))
    with app.app_context():
        assert q1("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (aid, bid)) and q1("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (bid, aid))
        # on ne peut pas "choisir" quelqu'un qu'on n'a pas rencontré
        c3, cid = make_user("sd3@test.io", "Carole", gender="woman")
    c3.post(f"/speed/{sid}/join", data=dict(csrf_token=T(c3, "/speed")))  # session déjà commencée -> refusé
    with app.app_context():
        assert val("SELECT COUNT(*) FROM speed_entries WHERE session_id=?", (sid,)) == 2
    a.post(f"/speed/{sid}/choose", data=dict(csrf_token=T(a, "/speed"), to=cid, interested="1"))
    with app.app_context():
        assert not q1("SELECT 1 FROM speed_choices WHERE from_id=? AND to_id=?", (aid, cid))


def test_testimonial_pending_until_approved(app, make_user):
    c, uid = make_user("t1@test.io", "Tania")
    c.post("/testimonials", data=dict(csrf_token=T(c, "/testimonials"), body="Nous nous sommes rencontrés sur AfroDate et tout a changé pour nous deux.", partner_name="Marc"))
    assert "tout a changé" not in c.get("/testimonials").get_data(as_text=True)
    with app.app_context():
        ex("UPDATE testimonials SET status='approved'")
    assert "tout a changé" in c.get("/testimonials").get_data(as_text=True)


def test_follow_toggle(app, make_user):
    a, aid = make_user("fo1@test.io")
    b, bid = make_user("fo2@test.io")
    a.post(f"/follow/{bid}", data=dict(csrf_token=T(a)))
    with app.app_context():
        assert q1("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?", (aid, bid))
    a.post(f"/follow/{bid}", data=dict(csrf_token=T(a)))
    with app.app_context():
        assert not q1("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?", (aid, bid))


def test_tickets_free_paid_official_and_checkin(app, make_user):
    org, oid = make_user("o1@test.io", "Orga")
    a, aid = make_user("tk1@test.io", "Alex")
    with app.app_context():
        free = ex("INSERT INTO events(organizer_id,title,kind,city,starts_at,price_xaf,capacity,public,status,created_at) VALUES(?, 'Soirée', 'party','Douala',?,0,1,1,'approved',?)", (oid, now(delta_days=5), now()))
        paid_member = ex("INSERT INTO events(organizer_id,title,kind,city,starts_at,price_xaf,capacity,public,status,created_at) VALUES(?, 'Payant', 'party','Douala',?,2000,0,1,'approved',?)", (oid, now(delta_days=5), now()))
    t = T(a, "/events")
    a.post(f"/events/{free}/ticket", data=dict(csrf_token=t))
    with app.app_context():
        tk = q1("SELECT * FROM tickets WHERE event_id=? AND user_id=?", (free, aid))
        assert tk and tk["code"].startswith("AFD-")
    assert a.get(f"/me/tickets/{tk['code']}/qr.svg").status_code == 200
    # capacité 1 : le second est refusé
    b, bid = make_user("tk2@test.io", "Bob")
    b.post(f"/events/{free}/ticket", data=dict(csrf_token=T(b, "/events")))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM tickets WHERE event_id=?", (free,)) == 1
    # événement payant d'un membre sans lien de paiement : pas de billet
    a.post(f"/events/{paid_member}/ticket", data=dict(csrf_token=t))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM tickets WHERE event_id=?", (paid_member,)) == 0
    # contrôle d'entrée : seul l'organisateur, et un billet ne sert qu'une fois
    assert a.get(f"/events/{free}/manage").status_code == 403
    to = T(org, f"/events/{free}/manage")
    org.post(f"/events/{free}/manage", data=dict(csrf_token=to, act="checkin", code=tk["code"]))
    org.post(f"/events/{free}/manage", data=dict(csrf_token=to, act="checkin", code=tk["code"]))
    with app.app_context():
        assert q1("SELECT checked_in_at FROM tickets WHERE code=?", (tk["code"],))["checked_in_at"]


def test_official_paid_event_uses_coins(app, make_user):
    from afrodate.services import wallet
    adm, admid = make_user("ad@test.io", "Admin", role="admin")
    a, aid = make_user("tk3@test.io")
    with app.app_context():
        eid = ex("INSERT INTO events(organizer_id,title,kind,city,starts_at,price_xaf,capacity,public,status,created_at) VALUES(?, 'Gala', 'party','Douala',?,1000,0,1,'approved',?)", (admid, now(delta_days=5), now()))
    a.post(f"/events/{eid}/ticket", data=dict(csrf_token=T(a, "/events")))
    with app.app_context():
        assert val("SELECT COUNT(*) FROM tickets WHERE event_id=?", (eid,)) == 0  # solde insuffisant
        wallet.credit(aid, "coins_bought", 500, "test", 0, "seed:tk")
    a.post(f"/events/{eid}/ticket", data=dict(csrf_token=T(a, "/events")))
    a.post(f"/events/{eid}/ticket", data=dict(csrf_token=T(a, "/events")))  # pas de double débit
    with app.app_context():
        assert val("SELECT COUNT(*) FROM tickets WHERE event_id=?", (eid,)) == 1
        assert wallet.coins(aid) == 500 - 200  # 1000 FCFA / 5 FCFA par coin


def test_boost_items_applied_and_cards(app, make_user):
    from afrodate.services import wallet
    c, uid = make_user("b1@test.io", "Bea")
    o, oid = make_user("b2@test.io", "Omar", gender="M", seeking="F")
    with app.app_context():
        wallet.credit(uid, "coins_bought", 1000, "t", 1, "bx")
    t = T(c, "/boost")
    # cadre + couleur
    c.post("/boost", data=dict(csrf_token=t, code="frame_rose"))
    c.post("/boost", data=dict(csrf_token=t, code="color_custom", color="#112233"))
    c.post("/boost", data=dict(csrf_token=t, code="color_custom", color="pas-une-couleur"))
    with app.app_context():
        assert q1("SELECT 1 FROM user_items WHERE user_id=? AND code='frame_rose'", (uid,))
        assert q1("SELECT profile_color c FROM users WHERE id=?", (uid,))["c"] == "#112233"
    html = o.get(f"/profile/{uid}").get_data(as_text=True)
    assert "frame-rose" in html and "#112233" in html
    # carte romantique : débit + message rendu
    before = None
    with app.app_context():
        before = wallet.coins(uid)
    r = c.post(f"/cards/new/{oid}", data=dict(csrf_token=t, code="card_romantic", style="gold", text="Je pense à toi", title="", emoji="💌"))
    assert r.status_code == 302
    with app.app_context():
        assert wallet.coins(uid) == before - 30
        assert q1("SELECT kind FROM messages WHERE sender_id=? AND recipient_id=?", (uid, oid))["kind"] == "card"
    assert "Je pense à toi" in o.get(f"/messages/{uid}").get_data(as_text=True)
    # lien interdit : pas de débit
    c.post(f"/cards/new/{oid}", data=dict(csrf_token=t, code="card_romantic", style="rose", text="va sur http://x.io", title="", emoji="💌"))
    with app.app_context():
        assert wallet.coins(uid) == before - 30
