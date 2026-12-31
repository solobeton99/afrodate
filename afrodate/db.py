"""Accès SQLite (isolation_level=None : autocommit, transactions explicites via tx())."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from flask import g, current_app

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY, email TEXT UNIQUE, phone TEXT UNIQUE, password_hash TEXT,
 display_name TEXT NOT NULL, birthdate TEXT, gender TEXT, seeking TEXT,
 country_origin TEXT, country_res TEXT, city TEXT, profession TEXT, education TEXT,
 marital TEXT, languages TEXT, religion TEXT, height INTEGER, interests TEXT, bio TEXT,
 goal TEXT, main_photo TEXT, video_url TEXT, voice_file TEXT,
 wa_enc TEXT, wa_policy TEXT DEFAULT 'private', wa_price INTEGER DEFAULT 0,
 role TEXT DEFAULT 'user', status TEXT DEFAULT 'active',
 invisible INTEGER DEFAULT 0, show_online INTEGER DEFAULT 1, show_last_seen INTEGER DEFAULT 1,
 read_receipts INTEGER DEFAULT 1, public_profile INTEGER DEFAULT 0, show_visitors INTEGER DEFAULT 1,
 lang TEXT DEFAULT 'fr', theme TEXT DEFAULT 'light', notif_prefs TEXT DEFAULT '{}',
 totp_secret TEXT, totp_enabled INTEGER DEFAULT 0,
 email_verified INTEGER DEFAULT 0, phone_verified INTEGER DEFAULT 0,
 photo_verified INTEGER DEFAULT 0, identity_verified INTEGER DEFAULT 0,
 diaspora INTEGER DEFAULT 0, terms_at TEXT, referral_code TEXT UNIQUE, referred_by INTEGER,
 boost_until TEXT, boost_scope TEXT, premium_tier TEXT, premium_until TEXT,
 last_seen TEXT, created_at TEXT, deleted_at TEXT, risk_score INTEGER DEFAULT 0,
 reg_fp TEXT, oauth_provider TEXT, oauth_id TEXT, pause_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_users_search ON users(status, gender, country_res, city);
CREATE TABLE IF NOT EXISTS user_sessions(token TEXT PRIMARY KEY, user_id INTEGER, ua TEXT, ip TEXT, created_at TEXT, last_seen TEXT, revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS tokens(token TEXT PRIMARY KEY, user_id INTEGER, kind TEXT, expires_at TEXT, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS otp_codes(id INTEGER PRIMARY KEY, target TEXT, purpose TEXT, code_hash TEXT, expires_at TEXT, attempts INTEGER DEFAULT 0, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS rate(k TEXT PRIMARY KEY, window_start INTEGER, n INTEGER);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT, secret INTEGER DEFAULT 0, descr TEXT);
CREATE TABLE IF NOT EXISTS photos(id INTEGER PRIMARY KEY, user_id INTEGER, file TEXT, private INTEGER DEFAULT 0, status TEXT DEFAULT 'ok', created_at TEXT);
CREATE TABLE IF NOT EXISTS album_access(owner_id INTEGER, viewer_id INTEGER, status TEXT DEFAULT 'pending', PRIMARY KEY(owner_id, viewer_id));
CREATE TABLE IF NOT EXISTS likes(from_id INTEGER, to_id INTEGER, kind TEXT DEFAULT 'like', created_at TEXT, PRIMARY KEY(from_id, to_id));
CREATE TABLE IF NOT EXISTS passes(from_id INTEGER, to_id INTEGER, PRIMARY KEY(from_id, to_id));
CREATE TABLE IF NOT EXISTS favorites(user_id INTEGER, fav_id INTEGER, created_at TEXT, PRIMARY KEY(user_id, fav_id));
CREATE TABLE IF NOT EXISTS blocks(user_id INTEGER, blocked_id INTEGER, created_at TEXT, PRIMARY KEY(user_id, blocked_id));
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, reporter_id INTEGER, target_type TEXT, target_id INTEGER, reason TEXT, detail TEXT, status TEXT DEFAULT 'open', reviewer_id INTEGER, decision TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS appeals(id INTEGER PRIMARY KEY, user_id INTEGER, text TEXT, status TEXT DEFAULT 'open', created_at TEXT);
CREATE TABLE IF NOT EXISTS visits(visitor_id INTEGER, visited_id INTEGER, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_visits ON visits(visited_id, created_at);
CREATE TABLE IF NOT EXISTS saved_searches(id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, query TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, sender_id INTEGER, recipient_id INTEGER, body TEXT, kind TEXT DEFAULT 'text', media TEXT, reply_to INTEGER, reaction TEXT, created_at TEXT, read_at TEXT, deleted_sender INTEGER DEFAULT 0, deleted_all INTEGER DEFAULT 0, flagged INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_msg_pair ON messages(sender_id, recipient_id, id);
CREATE TABLE IF NOT EXISTS conv_flags(user_id INTEGER, other_id INTEGER, archived INTEGER DEFAULT 0, favorite INTEGER DEFAULT 0, typing_at TEXT, PRIMARY KEY(user_id, other_id));
CREATE TABLE IF NOT EXISTS verifications(id INTEGER PRIMARY KEY, user_id INTEGER, kind TEXT, file1 TEXT, file2 TEXT, challenge TEXT, status TEXT DEFAULT 'pending', reviewer_id INTEGER, note TEXT, created_at TEXT, decided_at TEXT, purged INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, user_id INTEGER, bucket TEXT, amount INTEGER, ref_type TEXT, ref_id INTEGER, idem TEXT UNIQUE, note TEXT, release_at TEXT, released INTEGER DEFAULT 0, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_ledger_user ON ledger(user_id, bucket);
CREATE TABLE IF NOT EXISTS countries(code TEXT PRIMARY KEY, name TEXT, slug TEXT, currency TEXT, dial TEXT, active INTEGER DEFAULT 1, finance_enabled INTEGER DEFAULT 0, diaspora INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS currencies(code TEXT PRIMARY KEY, symbol TEXT, per_xaf REAL, decimals INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS packs(id INTEGER PRIMARY KEY, coins INTEGER, price_xaf INTEGER, bonus INTEGER DEFAULT 0, active INTEGER DEFAULT 1, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, user_id INTEGER, purpose TEXT DEFAULT 'coins', ref_id INTEGER, provider TEXT, operator TEXT, msisdn TEXT, amount_xaf INTEGER, currency TEXT, amount_local REAL, coins INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', provider_ref TEXT, mode TEXT, idem TEXT UNIQUE, raw TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS webhook_events(id INTEGER PRIMARY KEY, provider TEXT, event_id TEXT, valid INTEGER, body TEXT, created_at TEXT, UNIQUE(provider, event_id));
CREATE TABLE IF NOT EXISTS gifts(id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT, descr TEXT, emoji TEXT, image TEXT, animation TEXT, price INTEGER, convertible INTEGER DEFAULT 1, category TEXT DEFAULT 'classique', active INTEGER DEFAULT 1, avail_from TEXT, avail_to TEXT, translations TEXT DEFAULT '{}', sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS gift_sends(id INTEGER PRIMARY KEY, from_id INTEGER, to_id INTEGER, gift_id INTEGER, price INTEGER, promo_part INTEGER DEFAULT 0, bought_part INTEGER DEFAULT 0, cash_xaf INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', note TEXT, created_at TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS badges(id INTEGER PRIMARY KEY, code TEXT UNIQUE, category TEXT, name TEXT, icon TEXT, color TEXT, price_xaf INTEGER DEFAULT 0, duration_days INTEGER DEFAULT 30, threshold_xaf INTEGER DEFAULT 0, active INTEGER DEFAULT 1, descr TEXT, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS user_badges(user_id INTEGER, badge_id INTEGER, expires_at TEXT, created_at TEXT, PRIMARY KEY(user_id, badge_id));
CREATE TABLE IF NOT EXISTS boost_products(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, price_coins INTEGER, hours INTEGER, scope TEXT, active INTEGER DEFAULT 1, kind TEXT DEFAULT 'boost');
CREATE TABLE IF NOT EXISTS wa_requests(id INTEGER PRIMARY KEY, requester_id INTEGER, owner_id INTEGER, status TEXT DEFAULT 'pending', price INTEGER DEFAULT 0, created_at TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS payout_accounts(id INTEGER PRIMARY KEY, user_id INTEGER, operator TEXT, msisdn TEXT, holder TEXT, verified INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS withdrawals(id INTEGER PRIMARY KEY, user_id INTEGER, gross_xaf INTEGER, commission_xaf INTEGER, net_xaf INTEGER, account_id INTEGER, status TEXT DEFAULT 'pending', reviewer_id INTEGER, note TEXT, fraud_flags TEXT, created_at TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, user_id INTEGER, kind TEXT, title TEXT, body TEXT, link TEXT, read INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS notif_templates(kind TEXT, lang TEXT, subject TEXT, body TEXT, PRIMARY KEY(kind, lang));
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, channel TEXT, target TEXT, subject TEXT, body TEXT, status TEXT DEFAULT 'queued', error TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS push_subs(id INTEGER PRIMARY KEY, user_id INTEGER, endpoint TEXT UNIQUE, data TEXT);
CREATE TABLE IF NOT EXISTS campaigns(id INTEGER PRIMARY KEY, name TEXT, owner_type TEXT DEFAULT 'admin', owner_id INTEGER, title TEXT, body TEXT, image TEXT, url TEXT, placements TEXT, countries TEXT, langs TEXT, starts_at TEXT, ends_at TEXT, freq_cap INTEGER DEFAULT 3, weight INTEGER DEFAULT 1, active INTEGER DEFAULT 1, status TEXT DEFAULT 'approved', budget_xaf INTEGER DEFAULT 0, utm_campaign TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS ad_events(id INTEGER PRIMARY KEY, campaign_id INTEGER, kind TEXT, placement TEXT, country TEXT, click_id TEXT, value_xaf INTEGER DEFAULT 0, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_adev ON ad_events(campaign_id, kind);
CREATE TABLE IF NOT EXISTS announcements(id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT, body TEXT, template TEXT, slug TEXT UNIQUE, status TEXT DEFAULT 'draft', consent INTEGER DEFAULT 0, scheduled_at TEXT, published_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS fb_posters(id INTEGER PRIMARY KEY, image TEXT, poster TEXT, headline TEXT, tagline TEXT, caption TEXT, dest_url TEXT, link TEXT, template TEXT, status TEXT DEFAULT 'draft', scheduled_at TEXT, published_at TEXT, http_status INTEGER, response TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS blog_shares(id INTEGER PRIMARY KEY, slug TEXT, lang TEXT, title TEXT, link TEXT, status TEXT, http_status INTEGER, response TEXT, day TEXT, published_at TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_blogshares ON blog_shares(slug);
CREATE TABLE IF NOT EXISTS referral_earnings(id INTEGER PRIMARY KEY, referrer_id INTEGER, referred_id INTEGER, payment_id INTEGER UNIQUE, base_xaf INTEGER, amount_xaf INTEGER, status TEXT DEFAULT 'pending', release_at TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_refearn ON referral_earnings(referrer_id);
CREATE TABLE IF NOT EXISTS album_purchases(owner_id INTEGER, viewer_id INTEGER, coins INTEGER DEFAULT 0, created_at TEXT, PRIMARY KEY(owner_id, viewer_id));
CREATE TABLE IF NOT EXISTS premium_features(code TEXT PRIMARY KEY, label TEXT, price_coins INTEGER DEFAULT 0, mode TEXT DEFAULT 'threshold', vip_included INTEGER DEFAULT 1, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS feature_unlocks(user_id INTEGER, feature TEXT, target_id INTEGER DEFAULT 0, coins INTEGER DEFAULT 0, created_at TEXT, PRIMARY KEY(user_id, feature, target_id));
CREATE TABLE IF NOT EXISTS groups(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, country TEXT, city TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS group_members(group_id INTEGER, user_id INTEGER, PRIMARY KEY(group_id, user_id));
CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, user_id INTEGER, group_id INTEGER, body TEXT, image TEXT, kind TEXT DEFAULT 'post', status TEXT DEFAULT 'ok', expires_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS post_likes(post_id INTEGER, user_id INTEGER, PRIMARY KEY(post_id, user_id));
CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY, post_id INTEGER, user_id INTEGER, body TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS follows(follower_id INTEGER, followed_id INTEGER, PRIMARY KEY(follower_id, followed_id));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, organizer_id INTEGER, title TEXT, descr TEXT, kind TEXT, city TEXT, country TEXT, starts_at TEXT, price_xaf INTEGER DEFAULT 0, capacity INTEGER DEFAULT 0, public INTEGER DEFAULT 1, pay_link TEXT, status TEXT DEFAULT 'pending', created_at TEXT);
CREATE TABLE IF NOT EXISTS event_rsvps(event_id INTEGER, user_id INTEGER, status TEXT DEFAULT 'going', PRIMARY KEY(event_id, user_id));
CREATE TABLE IF NOT EXISTS referrals(id INTEGER PRIMARY KEY, referrer_id INTEGER, referred_id INTEGER UNIQUE, rewarded INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS promo_codes(code TEXT PRIMARY KEY, coins INTEGER, max_uses INTEGER DEFAULT 100, uses INTEGER DEFAULT 0, expires_at TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS promo_uses(code TEXT, user_id INTEGER, PRIMARY KEY(code, user_id));
CREATE TABLE IF NOT EXISTS quiz_results(id INTEGER PRIMARY KEY, user_id INTEGER, quiz TEXT, result TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS ai_features(code TEXT PRIMARY KEY, label TEXT, model TEXT, fallback_model TEXT, system_prompt TEXT, daily_free INTEGER DEFAULT 3, coin_cost INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS ai_usage(id INTEGER PRIMARY KEY, user_id INTEGER, feature TEXT, coins INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, actor_id INTEGER, action TEXT, target TEXT, detail TEXT, ip TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS support_tickets(id INTEGER PRIMARY KEY, ref TEXT UNIQUE, token TEXT, user_id INTEGER, name TEXT, email TEXT, subject TEXT, status TEXT DEFAULT 'open', source TEXT DEFAULT 'form', created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS support_messages(id INTEGER PRIMARY KEY, ticket_id INTEGER, author TEXT, body TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS help_articles(id INTEGER PRIMARY KEY, question TEXT, keywords TEXT, answer TEXT, link TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS help_log(id INTEGER PRIMARY KEY, user_id INTEGER, question TEXT, answered INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS app_installs(id INTEGER PRIMARY KEY, dev TEXT UNIQUE, user_id INTEGER, platform TEXT, how TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS pageviews(id INTEGER PRIMARY KEY, path TEXT, vid TEXT, user_id INTEGER, country TEXT, device TEXT, browser TEXT, source TEXT, utm TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_pv ON pageviews(created_at);
CREATE INDEX IF NOT EXISTS ix_pv_vid ON pageviews(vid);
CREATE TABLE IF NOT EXISTS funnel_events(id INTEGER PRIMARY KEY, event TEXT, vid TEXT, user_id INTEGER, country TEXT, device TEXT, browser TEXT, source TEXT, medium TEXT, utm TEXT, content TEXT, detail TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_fe_date ON funnel_events(created_at);
CREATE INDEX IF NOT EXISTS ix_fe_user ON funnel_events(user_id);
CREATE TABLE IF NOT EXISTS consents(id INTEGER PRIMARY KEY, user_id INTEGER, kind TEXT, granted INTEGER, origin TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_consents ON consents(user_id);
CREATE TABLE IF NOT EXISTS capi_queue(id INTEGER PRIMARY KEY, event_id TEXT, payload TEXT, status TEXT, tries INTEGER DEFAULT 0, error TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS blog_posts(id INTEGER PRIMARY KEY, slug TEXT, lang TEXT DEFAULT 'fr', title TEXT, body TEXT, meta_descr TEXT, published INTEGER DEFAULT 0, created_at TEXT, UNIQUE(slug, lang));
CREATE TABLE IF NOT EXISTS pages(slug TEXT, lang TEXT DEFAULT 'fr', title TEXT, body TEXT, PRIMARY KEY(slug, lang));
CREATE TABLE IF NOT EXISTS seo_pages(slug TEXT PRIMARY KEY, kind TEXT, country TEXT, city TEXT, title TEXT, meta_descr TEXT, intro TEXT, body TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS short_links(id INTEGER PRIMARY KEY, code TEXT UNIQUE, url TEXT, clicks INTEGER DEFAULT 0, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS api_keys(id INTEGER PRIMARY KEY, name TEXT, key_hash TEXT UNIQUE, scopes TEXT, active INTEGER DEFAULT 1, last_used TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS error_log(id INTEGER PRIMARY KEY, path TEXT, error TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS user_items(user_id INTEGER, code TEXT, kind TEXT, expires_at TEXT, PRIMARY KEY(user_id, code));
CREATE TABLE IF NOT EXISTS feature_flags(k TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, descr TEXT);
CREATE TABLE IF NOT EXISTS forum_cats(id INTEGER PRIMARY KEY, name TEXT, descr TEXT, sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS forum_topics(id INTEGER PRIMARY KEY, cat_id INTEGER, user_id INTEGER, title TEXT, body TEXT, status TEXT DEFAULT 'ok', pinned INTEGER DEFAULT 0, locked INTEGER DEFAULT 0, created_at TEXT, last_at TEXT);
CREATE TABLE IF NOT EXISTS forum_replies(id INTEGER PRIMARY KEY, topic_id INTEGER, user_id INTEGER, body TEXT, status TEXT DEFAULT 'ok', created_at TEXT);
CREATE TABLE IF NOT EXISTS polls(id INTEGER PRIMARY KEY, user_id INTEGER, group_id INTEGER, question TEXT, closes_at TEXT, status TEXT DEFAULT 'ok', created_at TEXT);
CREATE TABLE IF NOT EXISTS poll_options(id INTEGER PRIMARY KEY, poll_id INTEGER, label TEXT);
CREATE TABLE IF NOT EXISTS poll_votes(poll_id INTEGER, user_id INTEGER, option_id INTEGER, PRIMARY KEY(poll_id, user_id));
CREATE TABLE IF NOT EXISTS rooms(id INTEGER PRIMARY KEY, name TEXT, topic TEXT, country TEXT, group_id INTEGER, slow_seconds INTEGER DEFAULT 3, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS room_messages(id INTEGER PRIMARY KEY, room_id INTEGER, user_id INTEGER, body TEXT, status TEXT DEFAULT 'ok', created_at TEXT);
CREATE TABLE IF NOT EXISTS lives(id INTEGER PRIMARY KEY, host_id INTEGER, title TEXT, descr TEXT, starts_at TEXT, stream_url TEXT, status TEXT DEFAULT 'pending', created_at TEXT);
CREATE TABLE IF NOT EXISTS live_messages(id INTEGER PRIMARY KEY, live_id INTEGER, user_id INTEGER, body TEXT, status TEXT DEFAULT 'ok', created_at TEXT);
CREATE TABLE IF NOT EXISTS speed_sessions(id INTEGER PRIMARY KEY, title TEXT, descr TEXT, starts_at TEXT, round_seconds INTEGER DEFAULT 180, rounds INTEGER DEFAULT 6, capacity INTEGER DEFAULT 24, city TEXT, country TEXT, status TEXT DEFAULT 'open', created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS speed_entries(session_id INTEGER, user_id INTEGER, joined_at TEXT, PRIMARY KEY(session_id, user_id));
CREATE TABLE IF NOT EXISTS speed_choices(session_id INTEGER, from_id INTEGER, to_id INTEGER, interested INTEGER, PRIMARY KEY(session_id, from_id, to_id));
CREATE TABLE IF NOT EXISTS speed_msgs(id INTEGER PRIMARY KEY, session_id INTEGER, round INTEGER, from_id INTEGER, to_id INTEGER, body TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS testimonials(id INTEGER PRIMARY KEY, user_id INTEGER, partner_name TEXT, body TEXT, since TEXT, status TEXT DEFAULT 'pending', created_at TEXT);
CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, event_id INTEGER, user_id INTEGER, qty INTEGER DEFAULT 1, price_xaf INTEGER DEFAULT 0, code TEXT UNIQUE, status TEXT DEFAULT 'valid', paid_coins INTEGER DEFAULT 0, checked_in_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS event_invites(event_id INTEGER, user_id INTEGER, invited_by INTEGER, status TEXT DEFAULT 'sent', created_at TEXT, PRIMARY KEY(event_id, user_id));
CREATE TABLE IF NOT EXISTS user_cards(id INTEGER PRIMARY KEY, from_id INTEGER, to_id INTEGER, kind TEXT, body TEXT, style TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sim_campaigns(id INTEGER PRIMARY KEY, name TEXT, status TEXT DEFAULT 'draft', seed INTEGER DEFAULT 1, config TEXT, sim_clock TEXT, created_at TEXT, started_at TEXT, ended_at TEXT, cost_usd REAL DEFAULT 0, note TEXT, report TEXT);
CREATE TABLE IF NOT EXISTS sim_personas(id INTEGER PRIMARY KEY, campaign_id INTEGER, user_id INTEGER UNIQUE, idx INTEGER, archetype TEXT, region TEXT, lang TEXT, tz INTEGER DEFAULT 0, traits TEXT, UNIQUE(campaign_id, idx));
CREATE TABLE IF NOT EXISTS sim_tasks(id INTEGER PRIMARY KEY, campaign_id INTEGER, persona_id INTEGER, agent TEXT, action TEXT, run_at TEXT, status TEXT DEFAULT 'pending', idem TEXT UNIQUE, payload TEXT, result TEXT, attempts INTEGER DEFAULT 0, latency_ms INTEGER DEFAULT 0, created_at TEXT, done_at TEXT);
CREATE INDEX IF NOT EXISTS ix_sim_tasks_due ON sim_tasks(campaign_id, status, run_at);
CREATE TABLE IF NOT EXISTS sim_log(id INTEGER PRIMARY KEY, campaign_id INTEGER, persona_id INTEGER, agent TEXT, action TEXT, ok INTEGER DEFAULT 1, status_code INTEGER DEFAULT 0, latency_ms INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, sim_at TEXT, detail TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_sim_log_c ON sim_log(campaign_id, created_at);
CREATE TABLE IF NOT EXISTS sim_conv(id INTEGER PRIMARY KEY, campaign_id INTEGER, a_id INTEGER, b_id INTEGER, summary TEXT, state TEXT DEFAULT 'new', msgs INTEGER DEFAULT 0, last_at TEXT, UNIQUE(campaign_id, a_id, b_id));
CREATE TABLE IF NOT EXISTS sim_anomalies(id INTEGER PRIMARY KEY, campaign_id INTEGER, scenario TEXT, kind TEXT DEFAULT 'investigate', severity TEXT DEFAULT 'medium', expected TEXT, observed TEXT, steps TEXT, seed INTEGER, code_version TEXT, logs TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sim_results(id INTEGER PRIMARY KEY, campaign_id INTEGER, scenario TEXT, status TEXT, detail TEXT, duration_ms INTEGER DEFAULT 0, code_version TEXT, created_at TEXT);
"""


def now(delta_days=0, delta_minutes=0, delta_hours=0):
    return (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=delta_days, minutes=delta_minutes, hours=delta_hours)).strftime("%Y-%m-%d %H:%M:%S")


def parse_dt(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def is_mysql():
    return bool(current_app.config.get("MYSQL"))


def get_db():
    if "db" not in g and current_app.config.get("MYSQL"):
        from .dbmysql import MyConn
        g.db = MyConn(current_app.config["MYSQL"])
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=20, isolation_level=None)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=OFF")
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA busy_timeout=20000")
    return g.db


def close_db(_=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def q(sql, args=()):
    return get_db().execute(sql, args).fetchall()


def q1(sql, args=()):
    return get_db().execute(sql, args).fetchone()


def ex(sql, args=()):
    return get_db().execute(sql, args).lastrowid


def val(sql, args=(), default=0):
    r = get_db().execute(sql, args).fetchone()
    return r[0] if r and r[0] is not None else default


@contextmanager
def tx():
    """Transaction atomique (BEGIN IMMEDIATE : verrou d'écriture, protège des doubles débits)."""
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT") if not is_mysql() else db.commit()
    except BaseException:
        db.execute("ROLLBACK") if not is_mysql() else db.rollback()
        raise


def lock_user(db, uid):
    """MySQL : verrou de ligne sur le membre (équivalent du verrou d'écriture global de SQLite) pour les opérations d'argent."""
    if is_mysql():
        db.execute("SELECT id FROM users WHERE id=? FOR UPDATE", (uid,))


MIGRATIONS = [("photos", "risk", "INTEGER DEFAULT 0"), ("users", "digest_at", "TEXT"), ("users", "album_price", "INTEGER DEFAULT 0"), ("users", "visits_seen_at", "TEXT"), ("users", "visits_notified_at", "TEXT"), ("pageviews", "lang", "TEXT"), ("pageviews", "os", "TEXT"), ("pageviews", "ref_url", "TEXT"), ("pageviews", "utmm", "TEXT"),
              ("conv_flags", "declined", "INTEGER DEFAULT 0"), ("conv_flags", "accepted", "INTEGER DEFAULT 0"), ("events", "invite_only", "INTEGER DEFAULT 0"),
              ("users", "photo_hash", "TEXT"), ("users", "profile_color", "TEXT"), ("users", "last_login_ip", "TEXT"), ("verifications", "file3", "TEXT"), ("verifications", "challenge", "TEXT"), ("verifications", "auto_note", "TEXT"),
              ("posts", "featured_until", "TEXT"), ("users", "video_file", "TEXT"), ("users", "newsletter", "INTEGER DEFAULT 0"),
              ("users", "community", "TEXT"), ("users", "distance_ok", "INTEGER DEFAULT 0"), ("users", "travel_country", "TEXT"),
              ("events", "lang", "TEXT"), ("speed_sessions", "lang", "TEXT"),
              ("users", "pref_age_min", "INTEGER"), ("users", "pref_age_max", "INTEGER"), ("users", "extra", "LONGTEXT"), ("photos", "is_main", "INTEGER DEFAULT 0"), ("photos", "reason", "TEXT"), ("photos", "decided_at", "TEXT"),
              ("users", "is_synthetic", "INTEGER DEFAULT 0"), ("users", "sim_campaign", "INTEGER"),
              ("announcements", "image", "TEXT"), ("announcements", "kind", "TEXT"), ("users", "fb_optin", "INTEGER"), ("users", "goals", "TEXT"), ("users", "gifts_blocked", "INTEGER DEFAULT 0"), ("blog_posts", "image", "TEXT"), ("short_links", "ext", "TEXT"), ("payments", "country", "TEXT"),
              ("users", "reg_vid", "TEXT"), ("users", "onboarded_at", "TEXT")]


def _decl(d):
    if d == "LONGTEXT":  # vrai TEXT sur MySQL (les autres TEXT migrés restent en VARCHAR(255))
        return "TEXT"
    return d.replace("INTEGER", "BIGINT").replace("TEXT", "VARCHAR(255)") if is_mysql() else d


def migrate(db):
    """Ajoute les colonnes manquantes aux bases créées par une version précédente."""
    for table, col, decl in MIGRATIONS:
        cols = db.columns(table) if is_mysql() else [r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()]
        if cols and col not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {_decl(decl)}")


def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    migrate(db)


# ---- paramètres -------------------------------------------------------------
def setting(key, default=None):
    from .security import decrypt
    r = q1("SELECT v, secret FROM settings WHERE k=?", (key,))
    if not r or r["v"] is None:
        return default
    return decrypt(r["v"]) if r["secret"] else r["v"]


def set_setting(key, value, secret=False, descr=None):
    from .security import encrypt
    v = encrypt(value) if (secret and value) else value
    ex("INSERT INTO settings(k,v,secret,descr) VALUES(?,?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, secret=excluded.secret, descr=COALESCE(excluded.descr, descr)",
       (key, v, 1 if secret else 0, descr))


def setting_int(key, default=0):
    try:
        return int(float(setting(key, default)))
    except (TypeError, ValueError):
        return default


def flag(key, default=True):
    r = q1("SELECT enabled FROM feature_flags WHERE k=?", (key,))
    return bool(r["enabled"]) if r else default


def consent_log(user_id, kind, granted, origin):
    """Trace datée d'un accord ou d'un retrait (conditions, actualités, publication sociale)."""
    ex("INSERT INTO consents(user_id,kind,granted,origin,created_at) VALUES(?,?,?,?,?)", (user_id, kind, 1 if granted else 0, origin, now()))


def audit(actor_id, action, target="", detail="", ip=None):
    from flask import request, has_request_context
    if ip is None and has_request_context():
        ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    ex("INSERT INTO audit_log(actor_id,action,target,detail,ip,created_at) VALUES(?,?,?,?,?,?)",
       (actor_id, action, str(target), str(detail)[:2000], ip, now()))
