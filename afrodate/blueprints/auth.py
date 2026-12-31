import hmac
import hashlib
import json
import secrets
import urllib.parse
import urllib.request
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import audit, consent_log, ex, now, parse_dt, q, q1, setting, setting_int, val
from ..i18n import _
from ..security import (EMAIL_RE, client_ip, encrypt, save_image, login_required, new_totp_secret, norm_phone, rate_limit, sha, throttle, verify_totp)
from ..services import funnel, metaads, notify, wallet
from ..services.core import age_of, refresh_badges

bp = Blueprint("auth", __name__)


def start_session(user_id):
    token = secrets.token_urlsafe(24)
    ex("INSERT INTO user_sessions(token,user_id,ua,ip,created_at,last_seen) VALUES(?,?,?,?,?,?)",
       (token, user_id, request.headers.get("User-Agent", "")[:200], client_ip(), now(), now()))
    src = session.get("src")  # provenance de la visite : conservée pour relier l'inscription à la publicité
    session.clear()
    if src:
        session["src"] = src
    session["sid"] = token
    session.permanent = True
    ex("UPDATE users SET last_seen=? WHERE id=?", (now(), user_id))


def safe_next(n):
    return n if n and n.startswith("/") and not n.startswith("//") else None


# ------------------------------------------------------------------ OTP
def issue_otp(target, purpose):
    if not rate_limit(f"otp:{target}", 5, 3600):
        abort(429)
    code = f"{secrets.randbelow(10**6):06d}"
    ex("INSERT INTO otp_codes(target,purpose,code_hash,expires_at) VALUES(?,?,?,?)", (target, purpose, sha(code + current_app.config["SECRET_KEY"]), now(delta_minutes=10)))
    msg = f"AfroDate : votre code est {code} (valable 10 min)."
    if "@" in target:
        notify.send_email(target, "Votre code AfroDate", msg)
    else:
        notify.send_sms(target, msg)
    return code if current_app.config["OTP_ECHO"] else None


def check_otp(target, purpose, code):
    r = q1("SELECT * FROM otp_codes WHERE target=? AND purpose=? AND used=0 AND expires_at>? ORDER BY id DESC LIMIT 1", (target, purpose, now()))
    if not r or r["attempts"] >= 5:
        return False
    ex("UPDATE otp_codes SET attempts=attempts+1 WHERE id=?", (r["id"],))
    if sha((code or "").strip() + current_app.config["SECRET_KEY"]) == r["code_hash"]:
        ex("UPDATE otp_codes SET used=1 WHERE id=?", (r["id"],))
        return True
    return False


def make_token(uid, kind, hours=48):
    t = secrets.token_urlsafe(24)
    ex("INSERT INTO tokens(token,user_id,kind,expires_at) VALUES(?,?,?,?)", (t, uid, kind, now(delta_hours=hours)))
    return t


# --------------------------------------------------------------- inscription
MONTHS = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]


def read_birthdate(f):
    """Date AAAA-MM-JJ à partir de trois listes (jour, mois, année) ou d'un champ date. None si impossible (31 février…).
    Trois listes : le calendrier d'Android s'ouvre sur aujourd'hui et oblige à remonter 20 ou 30 ans mois par mois."""
    if f.get("birthdate"):
        return f["birthdate"].strip()[:10]
    try:
        return datetime(int(f.get("birth_y", "")), int(f.get("birth_m", "")), int(f.get("birth_d", ""))).strftime("%Y-%m-%d")
    except ValueError:
        return None


def birth_error(birthdate):
    age = age_of(birthdate)
    if age is None or age > 100 or age < 0:
        return "birth_invalid"
    return "underage" if age < 18 else None


def _reg_msgs():
    return {
        "email_missing": _("Indiquez votre e-mail."), "email_invalid": _("E-mail invalide."), "phone_invalid": _("Numéro invalide (format international, ex. +237...)."),
        "password_short": _("Mot de passe : 8 caractères minimum."), "name_missing": _("Indiquez votre prénom."), "birth_invalid": _("Date de naissance invalide."),
        "underage": _("AfroDate est réservé aux personnes de 18 ans et plus."), "terms": _("Vous devez accepter les conditions générales."),
        "exists": _("Ce compte existe déjà. Connectez-vous."), "limit": _("Trop d'inscriptions depuis cet appareil. Réessayez plus tard."),
        "session": _("La page était restée ouverte trop longtemps. Saisissez de nouveau votre mot de passe et validez."), "bot": _("Inscription refusée. Rechargez la page et réessayez."),
    }


def register_limit_reached():
    """Anti-abus par APPAREIL (cookie), avec un plafond large par adresse IP.
    L'ancienne règle comptait « adresse IP + navigateur » : les opérateurs mobiles partagent une adresse entre des milliers d'abonnés et tous les
    Chrome Android récents se présentent de la même façon. Trois inscrits suffisaient donc à bloquer tout un quartier pendant 24 h."""
    day = now(delta_days=-1)
    vid = (request.cookies.get("vid") or "")[:40]
    per_device = setting_int("reg.max_per_device_day", 3)
    if vid:
        if val("SELECT COUNT(*) FROM users WHERE reg_vid=? AND created_at>?", (vid, day)) >= per_device:
            return True
    elif val("SELECT COUNT(*) FROM users WHERE reg_fp=? AND created_at>?", (_fp(), day)) >= per_device:
        return True  # navigateur sans cookie : profil type d'un robot, l'ancienne règle stricte s'applique
    return False


def _fp():
    return sha(client_ip() + request.headers.get("User-Agent", ""))


def _form_page(f, codes=(), status=200):
    msgs = _reg_msgs()
    y = datetime.utcnow().year
    return render_template("auth/register.html", f=f, codes=list(codes), errors=[(c, msgs[c]) for c in codes], months=MONTHS, years=range(y - 18, y - 100, -1),
                           chrome_url=chrome_intent("/register")), status


def chrome_intent(path):
    """Lien qui rouvre la page dans Chrome (Android) : Google interdit sa connexion dans les navigateurs intégrés à Facebook et Instagram."""
    if "android" not in request.headers.get("User-Agent", "").lower():
        return None
    base = urllib.parse.urlparse(current_app.config["BASE_URL"])
    src = session.get("src") or {}
    args = {k: v for k, v in (("utm_source", src.get("s")), ("utm_medium", src.get("m")), ("utm_campaign", src.get("c")), ("ref", session.get("ref"))) if v}
    url = path + ("?" + urllib.parse.urlencode(args) if args else "")
    full = f"{base.scheme}://{base.netloc}{url}"
    return f"intent://{base.netloc}{url}#Intent;scheme={base.scheme};package=com.android.chrome;S.browser_fallback_url={urllib.parse.quote(full, safe='')};end"


@bp.route("/register", methods=["GET", "POST"])
def register():
    """Inscription en une seule étape : prénom, e-mail, date de naissance, mot de passe, conditions. Le reste se complète après (/onboarding)."""
    if g.user:
        return redirect(url_for("me.dashboard"))
    if request.args.get("ref"):
        session["ref"] = request.args["ref"][:20]
    if request.method == "GET":
        return _form_page({})
    f = request.form
    if g.get("csrf_expired"):
        funnel.errors(["session"])
        return _form_page(f, ["session"], 400)
    funnel.record("registration_submitted")
    if (f.get("site_web") or "").strip():  # champ invisible : seul un robot le remplit
        funnel.errors(["bot"])
        return _form_page({}, ["bot"], 400)
    vid = (request.cookies.get("vid") or "")[:40]
    if not rate_limit(f"register:ip:{client_ip()}", setting_int("reg.max_per_ip_hour", 80), 3600) or not rate_limit(f"register:dev:{vid or _fp()}", 15, 3600):
        funnel.errors(["limit"])
        return _form_page(f, ["limit"], 429)
    codes = []
    name = (f.get("display_name") or "").strip()[:40]
    email = (f.get("email") or "").strip().lower() or None
    phone = norm_phone(f.get("phone")) if f.get("phone") else None
    birth = read_birthdate(f)
    if len(name) < 2:
        codes.append("name_missing")
    if not email and not phone:
        codes.append("email_missing")
    if email and (not EMAIL_RE.match(email) or len(email) > 150):
        codes.append("email_invalid")
    if f.get("phone") and not phone:
        codes.append("phone_invalid")
    if birth_error(birth):
        codes.append(birth_error(birth))
    if len(f.get("password", "")) < 8:
        codes.append("password_short")
    if not f.get("terms"):
        codes.append("terms")
    if not codes and (email and q1("SELECT 1 FROM users WHERE email=?", (email,)) or phone and q1("SELECT 1 FROM users WHERE phone=?", (phone,))):
        codes.append("exists")
    if not codes and register_limit_reached():
        codes.append("limit")
    if codes:
        funnel.errors(codes)
        return _form_page(f, codes, 400)
    # genre, préférence, pays : facultatifs ici (demandés juste après) ; acceptés s'ils sont envoyés
    gender = f.get("gender") if f.get("gender") in ("man", "woman") else None
    seeking = f.get("seeking") if f.get("seeking") in ("man", "woman", "both") else None
    country = f.get("country") if f.get("country") and q1("SELECT 1 FROM countries WHERE code=?", (f["country"],)) else None
    uid = ex("""INSERT INTO users(email,phone,password_hash,display_name,birthdate,gender,seeking,country_res,country_origin,city,pref_age_min,pref_age_max,wa_policy,newsletter,terms_at,
                referral_code,reg_fp,reg_vid,lang,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,18,99,'private',?,?,?,?,?,?,?,?)""",
             (email, phone, generate_password_hash(f["password"]), name, birth, gender, seeking, country, country, (f.get("city") or "").strip()[:60] or None,
              1 if f.get("marketing") else 0, now(), secrets.token_hex(4), _fp(), vid or None, g.lang, now(), now()))
    _post_register(uid, email)
    start_session(uid)
    account_completed(uid, email, f)
    return redirect(url_for("me.onboarding"))


def account_completed(uid, email, f, origin="inscription"):
    """Le compte est réellement utilisable (18 ans et conditions acceptées) : accords datés, entonnoir, puis conversion publicitaire si acceptée."""
    consent_log(uid, "terms", True, origin)
    consent_log(uid, "marketing", bool(f.get("marketing")), origin)
    if f.get("social"):
        from ..services import profile_share
        profile_share.set_optin(uid, True)
    funnel.record("registration_completed", user_id=uid, detail=origin)
    try:
        metaads.registration_completed(uid, email)
    except Exception:  # noqa — la publicité ne doit jamais bloquer une inscription
        current_app.logger.exception("metaads")


def _post_register(uid, email):
    bonus = setting_int("welcome.bonus_coins", 0)
    if bonus:
        wallet.grant_promo(uid, bonus, "welcome", uid, f"welcome:{uid}", "Bonus de bienvenue")
    ref = session.pop("ref", None)
    if ref:
        r = q1("SELECT id FROM users WHERE referral_code=?", (ref,))
        if r and r["id"] != uid:
            ex("UPDATE users SET referred_by=? WHERE id=?", (r["id"], uid))
            ex("INSERT OR IGNORE INTO referrals(referrer_id,referred_id,created_at) VALUES(?,?,?)", (r["id"], uid, now()))
    if email:
        t = make_token(uid, "verify_email")
        notify.send_email(email, "Confirmez votre e-mail AfroDate", f"Bienvenue sur AfroDate ! Confirmez votre e-mail : {current_app.config['BASE_URL']}/verify-email/{t}")
    refresh_badges(uid)
    if uid <= 100:
        from ..services.core import grant_badge
        grant_badge(uid, "founder")
    from ..services.core import ad_stats  # noqa
    # conversion Afroly (inscription AfroDate attribuée à une campagne) : gérée côté Afroly via /api/v1/ads/conversion


@bp.route("/me/email/resend", methods=["POST"])
@login_required
def resend_verify_email():
    u = g.user
    throttle("resend_verify", 3, 3600, per="user")
    if u["email_verified"] or not u["email"]:
        return redirect(request.referrer or url_for("me.dashboard"))
    t = make_token(u["id"], "verify_email")
    notify.send_email(u["email"], "Confirmez votre e-mail AfroDate", f"Confirmez votre e-mail AfroDate : {current_app.config['BASE_URL']}/verify-email/{t}")
    flash(_("E-mail de confirmation renvoyé. Pensez à vérifier vos courriers indésirables."), "ok")
    return redirect(request.referrer or url_for("me.dashboard"))


@bp.route("/verify-email/<token>")
def verify_email(token):
    t = q1("SELECT * FROM tokens WHERE token=? AND kind='verify_email' AND used=0 AND expires_at>?", (token, now()))
    if not t:
        flash(_("Lien invalide ou expiré."), "error")
        return redirect(url_for("public.home"))
    ex("UPDATE tokens SET used=1 WHERE token=?", (token,))
    was = val("SELECT email_verified FROM users WHERE id=?", (t["user_id"],))
    ex("UPDATE users SET email_verified=1 WHERE id=?", (t["user_id"],))
    if not was:
        funnel.once("email_verified", t["user_id"])
    bonus = setting_int("email.verify_bonus_coins", 10)
    if not was and bonus > 0:
        wallet.grant_promo(t["user_id"], bonus, "email_verify", t["user_id"], f"emailverify:{t['user_id']}", "Bonus confirmation e-mail")
        flash(_("E-mail confirmé. +{n} AfroCoins offerts !", n=bonus), "ok")
    else:
        flash(_("E-mail confirmé."), "ok")
    return redirect(url_for("me.dashboard"))


# --------------------------------------------------------------------- login
@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("me.dashboard"))
    if request.method == "POST":
        ident = (request.form.get("identifier") or "").strip().lower()
        if g.get("csrf_expired"):
            flash(_("La page était restée ouverte trop longtemps. Saisissez de nouveau votre mot de passe et validez."), "error")
            return render_template("auth/login.html", next=safe_next(request.form.get("next"))), 400
        if not rate_limit(f"login:{client_ip()}", 80, 600) or not rate_limit(f"login:{ident}", 8, 600):
            abort(429)
        u = q1("SELECT * FROM users WHERE (email=? OR phone=?) AND status!='deleted'", (ident, norm_phone(ident) or "-"))
        if u and u["password_hash"] and check_password_hash(u["password_hash"], request.form.get("password", "")):
            if u["totp_enabled"]:
                session["pre2fa"] = u["id"]
                session["pre2fa_next"] = safe_next(request.form.get("next"))
                return redirect(url_for("auth.login_2fa"))
            start_session(u["id"])
            return redirect(safe_next(request.form.get("next")) or url_for("me.dashboard"))
        flash(_("Identifiants incorrects."), "error")
        return render_template("auth/login.html", next=request.form.get("next")), 400
    dev_key = None
    k = request.args.get("dev", "")
    if k and _dev_enabled() and rate_limit(f"devview:{client_ip()}", 20, 600) and hmac.compare_digest(k.encode(), current_app.config["DEV_LOGIN_KEY"].encode()):
        dev_key = k  # mode développement : boutons de connexion rapide visibles seulement avec la clé dans l'adresse
    return render_template("auth/login.html", next=safe_next(request.args.get("next")), dev_key=dev_key,
                           dev_admin=current_app.config.get("DEV_LOGIN_ADMIN") == "1")


@bp.route("/login/2fa", methods=["GET", "POST"])
def login_2fa():
    uid = session.get("pre2fa")
    if not uid:
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        if not rate_limit(f"2fa:{uid}", 6, 600):
            abort(429)
        u = q1("SELECT * FROM users WHERE id=?", (uid,))
        if u and verify_totp(u["totp_secret"], request.form.get("code")):
            nxt = session.get("pre2fa_next")
            start_session(uid)
            return redirect(nxt or url_for("me.dashboard"))
        flash(_("Code invalide."), "error")
    return render_template("auth/twofa.html")


@bp.route("/impersonate/stop", methods=["POST"])
def impersonate_stop():
    """Quitte le compte emprunté et retrouve la session admin d'origine."""
    admin_id, admin_sid = session.get("imp_admin"), session.get("imp_sid")
    if not admin_id:
        return redirect(url_for("public.home"))
    target = g.user["id"] if g.user else None
    if session.get("sid"):
        ex("UPDATE user_sessions SET revoked=1 WHERE token=?", (session["sid"],))
    session.clear()
    ok = admin_sid and q1("SELECT 1 FROM user_sessions WHERE token=? AND user_id=? AND revoked=0", (admin_sid, admin_id))
    if ok:
        session["sid"] = admin_sid
        session.permanent = True
        audit(admin_id, "user.impersonate_end", target or "")
        return redirect(url_for("admin.user_detail", uid=target) if target else "/admin/")
    return redirect(url_for("auth.login"))


@bp.route("/logout", methods=["POST", "GET"])
def logout():
    if session.get("imp_admin") and request.method == "POST":
        return impersonate_stop()
    if g.user and session.get("sid"):
        ex("UPDATE user_sessions SET revoked=1 WHERE token=?", (session["sid"],))
    session.clear()
    return redirect(url_for("public.home"))


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        throttle("forgot", 5, 3600)
        ident = (request.form.get("identifier") or "").strip().lower()
        u = q1("SELECT * FROM users WHERE email=? OR phone=?", (ident, norm_phone(ident) or "-"))
        if u and u["email"]:
            t = make_token(u["id"], "reset", hours=2)
            notify.send_email(u["email"], "Réinitialisation du mot de passe", f"Réinitialisez votre mot de passe : {current_app.config['BASE_URL']}/reset/{t}")
        elif u and u["phone"]:
            issue_otp(u["phone"], "reset")
        flash(_("Si ce compte existe, vous allez recevoir les instructions."), "ok")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html")


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    t = q1("SELECT * FROM tokens WHERE token=? AND kind='reset' AND used=0 AND expires_at>?", (token, now()))
    if not t:
        flash(_("Lien invalide ou expiré."), "error")
        return redirect(url_for("auth.forgot"))
    if request.method == "POST":
        if len(request.form.get("password", "")) < 8:
            flash(_("Mot de passe : 8 caractères minimum."), "error")
        else:
            ex("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(request.form["password"]), t["user_id"]))
            ex("UPDATE tokens SET used=1 WHERE token=?", (token,))
            ex("UPDATE user_sessions SET revoked=1 WHERE user_id=?", (t["user_id"],))
            notify.send(t["user_id"], "security", name="Votre mot de passe a été modifié.")
            flash(_("Mot de passe modifié."), "ok")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html")


# --------------------------------------------------------------- téléphone OTP
@bp.route("/verify/phone", methods=["GET", "POST"])
@login_required
def verify_phone():
    code_echo = None
    if request.method == "POST":
        act = request.form.get("act")
        if act == "send":
            ph = norm_phone(request.form.get("phone"))
            if not ph:
                flash(_("Numéro invalide (format international, ex. +237...)."), "error")
            elif q1("SELECT 1 FROM users WHERE phone=? AND id!=?", (ph, g.user["id"])):
                flash(_("Ce numéro est déjà utilisé."), "error")
            else:
                session["verify_phone"] = ph
                code_echo = issue_otp(ph, "verify_phone")
                flash(_("Code envoyé."), "ok")
        elif act == "check":
            ph = session.get("verify_phone") or g.user["phone"]
            if ph and check_otp(ph, "verify_phone", request.form.get("code")):
                ex("UPDATE users SET phone=?, phone_verified=1 WHERE id=?", (ph, g.user["id"]))
                refresh_badges(g.user["id"])
                notify.send(g.user["id"], "verif_ok", name=_("Téléphone vérifié"), link="/me/verify")
                flash(_("Téléphone vérifié."), "ok")
                return redirect(url_for("me.verify"))
            flash(_("Code invalide."), "error")
    return render_template("auth/verify_phone.html", code_echo=code_echo)


# --------------------------------------------------------------- 2FA & sessions
@bp.route("/settings/2fa", methods=["GET", "POST"])
@login_required
def twofa():
    u = g.user
    if request.method == "POST":
        act = request.form.get("act")
        if act == "enable":
            if verify_totp(session.get("totp_tmp", ""), request.form.get("code")):
                ex("UPDATE users SET totp_secret=?, totp_enabled=1 WHERE id=?", (session.pop("totp_tmp"), u["id"]))
                flash(_("Authentification à deux facteurs activée."), "ok")
                return redirect(url_for("me.settings"))
            flash(_("Code invalide."), "error")
        elif act == "disable":
            if u["password_hash"] and not check_password_hash(u["password_hash"], request.form.get("password", "")):
                flash(_("Mot de passe incorrect."), "error")
            else:
                ex("UPDATE users SET totp_enabled=0, totp_secret=NULL WHERE id=?", (u["id"],))
                flash(_("2FA désactivée."), "ok")
                return redirect(url_for("me.settings"))
    if not u["totp_enabled"] and "totp_tmp" not in session:
        session["totp_tmp"] = new_totp_secret()
    sec = session.get("totp_tmp")
    uri = f"otpauth://totp/AfroDate:{u['email'] or u['phone']}?secret={sec}&issuer=AfroDate" if sec else None
    qr = None
    if uri:
        import segno, io, base64
        buf = io.BytesIO()
        segno.make(uri).save(buf, kind="png", scale=5)
        qr = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return render_template("auth/twofa_setup.html", secret=sec, qr=qr)


@bp.route("/settings/sessions", methods=["GET", "POST"])
@login_required
def sessions():
    if request.method == "POST":
        tok = request.form.get("token")
        if tok == "all":
            ex("UPDATE user_sessions SET revoked=1 WHERE user_id=? AND token!=?", (g.user["id"], session.get("sid")))
        else:
            ex("UPDATE user_sessions SET revoked=1 WHERE user_id=? AND token=?", (g.user["id"], tok))
        flash(_("Session(s) déconnectée(s)."), "ok")
    return render_template("auth/sessions.html", rows=q("SELECT * FROM user_sessions WHERE user_id=? AND revoked=0 ORDER BY last_seen DESC", (g.user["id"],)), cur=session.get("sid"))


@bp.route("/appeal", methods=["GET", "POST"])
@login_required
def appeal():
    if request.method == "POST":
        ex("INSERT INTO appeals(user_id,text,created_at) VALUES(?,?,?)", (g.user["id"], (request.form.get("text") or "")[:2000], now()))
        flash(_("Votre appel a été transmis à un modérateur."), "ok")
    return render_template("auth/appeal.html")


# ------------------------------------------------------------------- OAuth
OAUTH = {
    "google": dict(auth="https://accounts.google.com/o/oauth2/v2/auth", token="https://oauth2.googleapis.com/token",
                   info="https://openidconnect.googleapis.com/v1/userinfo", scope="openid email profile", idk="GOOGLE_CLIENT_ID", sk="GOOGLE_CLIENT_SECRET"),
    "facebook": dict(auth="https://www.facebook.com/v19.0/dialog/oauth", token="https://graph.facebook.com/v19.0/oauth/access_token",
                     info="https://graph.facebook.com/me?fields=id,name,email", scope="email,public_profile", idk="FACEBOOK_APP_ID", sk="FACEBOOK_APP_SECRET"),
}


def oauth_keys(prov):
    """(id, secret) : réglages admin (google.client_id…) prioritaires, sinon variables d'environnement."""
    cfg = OAUTH[prov]
    return (setting(f"{prov}.client_id", "") or current_app.config[cfg["idk"]], setting(f"{prov}.client_secret", "") or current_app.config[cfg["sk"]])


@bp.route("/auth/<prov>")
def oauth_start(prov):
    cfg = OAUTH.get(prov) or abort(404)
    cid = oauth_keys(prov)[0]
    if not cid:
        flash(_("Connexion {p} non configurée.", p=prov.title()), "error")
        return redirect(url_for("auth.login"))
    if prov == "google" and funnel.inapp_of(request.headers.get("User-Agent")):  # Google afficherait « Erreur 403 : disallowed_useragent »
        funnel.errors(["google_inapp"])
        flash(_("Google ne fonctionne pas dans ce navigateur. Inscrivez-vous avec votre e-mail, ou ouvrez la page dans Chrome ou Safari."), "error")
        return redirect(url_for("auth.register"))
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    params = {"client_id": cid, "redirect_uri": current_app.config["BASE_URL"] + f"/auth/{prov}/callback", "response_type": "code", "scope": cfg["scope"], "state": state}
    return redirect(cfg["auth"] + "?" + urllib.parse.urlencode(params))


@bp.route("/auth/<prov>/callback")
def oauth_callback(prov):
    cfg = OAUTH.get(prov) or abort(404)
    if request.args.get("state") != session.pop("oauth_state", None) or not request.args.get("code"):
        funnel.errors(["google_failed"])
        flash(_("La connexion n'a pas abouti. Réessayez, ou continuez avec votre e-mail."), "error")
        return redirect(url_for("auth.register"))
    try:
        data = urllib.parse.urlencode({"code": request.args["code"], "client_id": oauth_keys(prov)[0], "client_secret": oauth_keys(prov)[1],
                                       "redirect_uri": current_app.config["BASE_URL"] + f"/auth/{prov}/callback", "grant_type": "authorization_code"}).encode()
        with urllib.request.urlopen(urllib.request.Request(cfg["token"], data=data), timeout=15) as r:
            tok = json.loads(r.read())["access_token"]
        req = urllib.request.Request(cfg["info"], headers={"Authorization": "Bearer " + tok})
        with urllib.request.urlopen(req, timeout=15) as r:
            info = json.loads(r.read())
    except Exception:
        funnel.errors(["google_failed"])
        flash(_("Échec de la connexion sociale."), "error")
        return redirect(url_for("auth.login"))
    oid = str(info.get("sub") or info.get("id"))
    email = (info.get("email") or "").lower() or None
    u = q1("SELECT * FROM users WHERE oauth_provider=? AND oauth_id=?", (prov, oid)) or (email and q1("SELECT * FROM users WHERE email=?", (email,)))
    if not u:
        if register_limit_reached():
            funnel.errors(["limit"])
            flash(_("Trop d'inscriptions depuis cet appareil. Réessayez plus tard."), "error")
            return redirect(url_for("auth.register"))
        uid = ex("INSERT INTO users(reg_fp,reg_vid,email,display_name,oauth_provider,oauth_id,email_verified,referral_code,lang,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (_fp(), (request.cookies.get("vid") or "")[:40] or None, email, (info.get("name") or "Membre").split(" ")[0][:40], prov, oid, 1 if email else 0, secrets.token_hex(4), g.lang, now(), now()))
        _post_register(uid, None)
    else:
        uid = u["id"]
        if not u["oauth_id"]:
            ex("UPDATE users SET oauth_provider=?, oauth_id=? WHERE id=?", (prov, oid, uid))
    start_session(uid)
    return redirect(url_for("me.dashboard" if u and u["birthdate"] else "me.onboarding"))


# ------------------------------------------------------------------ connexion en un clic (démo / admin de démonstration)
DEMO_USER = "demo@afrodate.org"
DEMO_ADMIN = "demo-admin@afrodate.org"


DEMO_WOMAN = "woman@demo.afrodate.org"
DEMO_MAN = "man@demo.afrodate.org"
DEMO_DOMAIN = "@demo.afrodate.org"
# (email, nom, genre, recherche, naissance, pays, ville, communauté, profession, bio, photo)
_FAKES = [
    ("f1", "Mireille", "woman", "man", "1996-03-14", "CM", "Douala", "african", "Infirmière", "J'aime la cuisine, la musique et les voyages.", "f1"),
    ("f2", "Beatriz", "woman", "man", "1993-07-21", "BR", "São Paulo", "afro_brazilian", "Architecte", "Samba, plage et bons livres.", "f2"),
    ("f3", "Shanice", "woman", "man", "1999-11-02", "JM", "Kingston", "afro_caribbean", "Étudiante", "Positive vibes only.", "f3"),
    ("f4", "Tiffany", "woman", "man", "1989-05-30", "US", "Atlanta", "afro_american", "Product manager", "Brunch le dimanche, randonnée le samedi.", "f4"),
    ("f5", "Aïssatou", "woman", "man", "1995-09-09", "FR", "Paris", "afro_european", "Avocate", "Entre Paris et Dakar, curieuse de tout.", "f5"),
    ("m1", "Kouadio", "man", "woman", "1992-01-18", "CI", "Abidjan", "african", "Ingénieur", "Foot, bonne humeur et projets.", "m1"),
    ("m2", "Thiago", "man", "woman", "1997-04-25", "BR", "Rio de Janeiro", "afro_brazilian", "Photographe", "Je cherche quelqu'un pour rire.", "m2"),
    ("m3", "Marlon", "man", "woman", "1988-12-12", "JM", "Kingston", "afro_caribbean", "Chef cuisinier", "Cuisine, reggae et sérieux dans les projets.", "m3"),
    ("m4", "Daniel", "man", "woman", "1994-06-06", "GB", "Londres", "afro_european", "Développeur", "Tech le jour, jazz le soir.", "m4"),
    ("m5", "Ousmane", "man", "woman", "1996-10-10", "SN", "Dakar", "african", "Entrepreneur", "Famille, foi et ambition.", "m5"),
]


def _install_photo(key):
    """Copie une photo de démo (repo: demo_assets/) vers le dossier public des médias. Retourne le nom du fichier ou None."""
    import os
    import shutil
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "demo_assets", key + ".jpg")
    if not os.path.exists(src):
        return None
    d = os.path.join(current_app.config["UPLOAD_DIR"], "public")
    os.makedirs(d, exist_ok=True)
    name = f"demo-{key}.jpg"
    shutil.copyfile(src, os.path.join(d, name))
    return name


def _upsert_demo(email, name, gender, seeking, birth, country, city, community, job, bio, photo, role="user", invisible=0):
    ph = _install_photo(photo) if photo else None
    u = q1("SELECT id FROM users WHERE email=?", (email,))
    if not u:
        uid = ex("""INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,country_res,country_origin,city,community,profession,bio,main_photo,
                    role,status,invisible,public_profile,email_verified,phone_verified,terms_at,referral_code,lang,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'active',?,0,1,1,?,?, 'fr',?,?)""",
                 (email, generate_password_hash(secrets.token_urlsafe(32)), name, birth, gender, seeking, country, country, city, community, job, bio, ph, role, invisible,
                  now(), secrets.token_hex(4), now(), now()))
    else:
        uid = u["id"]
        ex("UPDATE users SET display_name=?, gender=?, seeking=?, birthdate=?, country_res=?, city=?, community=?, profession=?, bio=?, main_photo=COALESCE(?,main_photo), role=?, status='active', "
           "invisible=?, public_profile=0, totp_enabled=0 WHERE id=?", (name, gender, seeking, birth, country, city, community, job, bio, ph, role, invisible, uid))
    return uid


def ensure_demo_accounts(reset=False):
    """Crée (ou répare) les comptes de test : un homme, une femme (visibles seulement des comptes de démo), 10 profils factices et un admin de démo.
    Les comptes @demo.afrodate.org ne sont JAMAIS visibles pour de vrais membres ; `flask purge-demo` les supprime tous."""
    out = {}
    out["woman"] = _upsert_demo(DEMO_WOMAN, "Amina (démo)", "woman", "man", "1995-04-12", "FR", "Paris", "african", "Designer", "Compte de démonstration (femme).", "demo-woman")
    out["man"] = _upsert_demo(DEMO_MAN, "Marc (démo)", "man", "woman", "1993-08-20", "FR", "Paris", "afro_european", "Consultant", "Compte de démonstration (homme).", "demo-man")
    out["admin"] = _upsert_demo(DEMO_ADMIN, "Admin Démo", "man", "both", "1992-01-01", "FR", "Paris", None, None, None, None, role="admin", invisible=1)
    out["fakes"] = [_upsert_demo(f"{k}{DEMO_DOMAIN}", nm, g, sk, bd, c, ci, cm, job, bio, ph) for k, nm, g, sk, bd, c, ci, cm, job, bio, ph in _FAKES]
    out["user"] = out["woman"]  # alias de l'ancienne route /dev-login/user
    # solde de démonstration (AfroCoins promo : jamais convertibles en cash), crédité une seule fois
    for key in ("woman", "man"):
        wallet.grant_promo(out[key], 100, "demo", out[key], f"demo:{out[key]}", "Crédit de démonstration")
    return out


def purge_demo_accounts():
    """Supprime tous les comptes de démo et leurs données (à lancer avant la mise en ligne publique)."""
    ids = [r["id"] for r in q("SELECT id FROM users WHERE email LIKE ?", ("%" + DEMO_DOMAIN,))] + [r["id"] for r in q("SELECT id FROM users WHERE email IN (?,?,?)", ("demo@afrodate.org", DEMO_ADMIN, DEMO_ADMIN))]
    ids = sorted(set(ids))
    for uid in ids:
        for tbl, col in (("user_sessions", "user_id"), ("photos", "user_id"), ("likes", "from_id"), ("likes", "to_id"), ("notifications", "user_id"), ("blocks", "user_id")):
            try:
                ex(f"DELETE FROM {tbl} WHERE {col}=?", (uid,))
            except Exception:  # noqa
                pass
        ex("DELETE FROM users WHERE id=?", (uid,))
    return len(ids)


def _dev_enabled():
    return bool(current_app.config.get("DEV_LOGIN_KEY"))


@bp.route("/dev-login/<which>")
def dev_login(which):
    """Connexion directe réservée à l'exploitant : exige DEV_LOGIN_KEY (variable d'environnement). Absente => 404. Tout est journalisé."""
    from ..security import throttle
    if not _dev_enabled() or which not in ("user", "woman", "man", "admin"):
        abort(404)
    throttle("devlogin", 10, 600)
    key = request.args.get("key", "")
    if not hmac.compare_digest(key.encode(), current_app.config["DEV_LOGIN_KEY"].encode()):
        audit(None, "devlogin.denied", which, "clé invalide")
        abort(404)
    if which == "admin" and current_app.config.get("DEV_LOGIN_ADMIN") != "1":
        audit(None, "devlogin.denied", which, "admin désactivé (DEV_LOGIN_ADMIN)")
        abort(404)
    ids = ensure_demo_accounts()
    uid = ids["admin" if which == "admin" else {"user": "woman"}.get(which, which)]
    start_session(uid)
    audit(uid, "devlogin.ok", which, "")
    return redirect("/admin" if which == "admin" else "/discover")


@bp.route("/dev-login")
def dev_login_index():
    abort(404)
