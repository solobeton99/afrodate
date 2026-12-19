import hmac
import hashlib
import json
import secrets
import urllib.parse
import urllib.request
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import audit, ex, now, parse_dt, q, q1, setting, setting_int, val
from ..i18n import _
from ..security import (EMAIL_RE, client_ip, encrypt, save_image, login_required, new_totp_secret, norm_phone, rate_limit, sha, throttle, verify_totp)
from ..services import notify, wallet
from ..services.core import age_of, refresh_badges

bp = Blueprint("auth", __name__)


def start_session(user_id):
    token = secrets.token_urlsafe(24)
    ex("INSERT INTO user_sessions(token,user_id,ua,ip,created_at,last_seen) VALUES(?,?,?,?,?,?)",
       (token, user_id, request.headers.get("User-Agent", "")[:200], client_ip(), now(), now()))
    session.clear()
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
@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("me.dashboard"))
    if request.args.get("ref"):
        session["ref"] = request.args["ref"][:20]
    if request.method == "POST":
        throttle("register", 10, 3600)
        f = request.form
        errs = []
        email = (f.get("email") or "").strip().lower() or None
        phone = norm_phone(f.get("phone")) if f.get("phone") else None
        if not email and not phone:
            errs.append(_("Indiquez un e-mail ou un numéro de téléphone."))
        if email and not EMAIL_RE.match(email):
            errs.append(_("E-mail invalide."))
        if f.get("phone") and not phone:
            errs.append(_("Numéro invalide (format international, ex. +237...)."))
        if len(f.get("password", "")) < 8:
            errs.append(_("Mot de passe : 8 caractères minimum."))
        name = (f.get("display_name") or "").strip()[:40]
        if len(name) < 2:
            errs.append(_("Indiquez un prénom ou pseudo."))
        age = age_of(f.get("birthdate"))
        if age is None:
            errs.append(_("Date de naissance invalide."))
        elif age < 18:
            errs.append(_("AfroDate est réservé aux personnes de 18 ans et plus."))
        elif age > 100:
            errs.append(_("Date de naissance invalide."))
        if f.get("gender") not in ("man", "woman") or f.get("seeking") not in ("man", "woman", "both"):
            errs.append(_("Genre et préférence requis."))
        amin, amax = (f.get("age_min") or "").strip(), (f.get("age_max") or "").strip()
        amin = int(amin) if amin.isdigit() and 18 <= int(amin) <= 99 else 18
        amax = int(amax) if amax.isdigit() and 18 <= int(amax) <= 99 else 99
        if amin > amax:
            amin, amax = amax, amin
        marital = f.get("marital") if f.get("marital") in ("single", "married", "other") else None
        wa_raw = (f.get("wa_number") or "").strip()
        wa = norm_phone(wa_raw) if wa_raw else None
        if wa_raw and not wa:
            errs.append(_("Numéro WhatsApp invalide (format international, ex. +237...)."))
        if not f.get("terms"):
            errs.append(_("Vous devez accepter les conditions générales."))
        if email and q1("SELECT 1 FROM users WHERE email=?", (email,)) or phone and q1("SELECT 1 FROM users WHERE phone=?", (phone,)):
            errs.append(_("Ce compte existe déjà. Connectez-vous."))
        fp = sha(client_ip() + request.headers.get("User-Agent", ""))
        if val("SELECT COUNT(*) FROM users WHERE reg_fp=? AND created_at>?", (fp, now(delta_days=-1))) >= setting_int("reg.max_per_device_day", 3):
            errs.append(_("Trop d'inscriptions depuis cet appareil. Réessayez plus tard."))
        if errs:
            for e in errs:
                flash(e, "error")
            return render_template("auth/register.html", f=f, start=_first_step(f, errs)), 400
        uid = ex("""INSERT INTO users(email,phone,password_hash,display_name,birthdate,gender,seeking,country_res,country_origin,city,marital,pref_age_min,pref_age_max,wa_enc,wa_policy,terms_at,referral_code,reg_fp,lang,created_at,last_seen)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'private',?,?,?,?,?,?)""",
                 (email, phone, generate_password_hash(f["password"]), name, f["birthdate"], f["gender"], f["seeking"], f.get("country") or None,
                  f.get("country") or None, (f.get("city") or "").strip()[:60] or None, marital, amin, amax, encrypt(wa) if wa else None,
                  now(), secrets.token_hex(4), fp, g.lang, now(), now()))
        ex("UPDATE users SET newsletter=1 WHERE id=?", (uid,))  # accepté via les CGU (clause actualités), désinscription en un clic
        from ..services import photos as photos_svc
        photos_svc.submit(uid, request.files.get("photo"), main=True)
        _post_register(uid, email)
        start_session(uid)
        return redirect(url_for("me.dashboard"))
    return render_template("auth/register.html", f={}, start=1)


def _first_step(f, errs):
    """Étape de l'assistant d'inscription à rouvrir après une erreur de validation."""
    if not (f.get("display_name") or "").strip() or not (f.get("email") or "").strip() or not f.get("birthdate"):
        return 1
    if f.get("gender") not in ("man", "woman") or f.get("seeking") not in ("man", "woman", "both"):
        return 2
    return 3 if errs else 1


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
        if not rate_limit(f"login:{client_ip()}", 20, 600) or not rate_limit(f"login:{ident}", 8, 600):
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
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    params = {"client_id": cid, "redirect_uri": current_app.config["BASE_URL"] + f"/auth/{prov}/callback", "response_type": "code", "scope": cfg["scope"], "state": state}
    return redirect(cfg["auth"] + "?" + urllib.parse.urlencode(params))


@bp.route("/auth/<prov>/callback")
def oauth_callback(prov):
    cfg = OAUTH.get(prov) or abort(404)
    if request.args.get("state") != session.pop("oauth_state", None) or not request.args.get("code"):
        abort(400)
    try:
        data = urllib.parse.urlencode({"code": request.args["code"], "client_id": oauth_keys(prov)[0], "client_secret": oauth_keys(prov)[1],
                                       "redirect_uri": current_app.config["BASE_URL"] + f"/auth/{prov}/callback", "grant_type": "authorization_code"}).encode()
        with urllib.request.urlopen(urllib.request.Request(cfg["token"], data=data), timeout=15) as r:
            tok = json.loads(r.read())["access_token"]
        req = urllib.request.Request(cfg["info"], headers={"Authorization": "Bearer " + tok})
        with urllib.request.urlopen(req, timeout=15) as r:
            info = json.loads(r.read())
    except Exception:
        flash(_("Échec de la connexion sociale."), "error")
        return redirect(url_for("auth.login"))
    oid = str(info.get("sub") or info.get("id"))
    email = (info.get("email") or "").lower() or None
    u = q1("SELECT * FROM users WHERE oauth_provider=? AND oauth_id=?", (prov, oid)) or (email and q1("SELECT * FROM users WHERE email=?", (email,)))
    if not u:
        uid = ex("INSERT INTO users(email,display_name,oauth_provider,oauth_id,email_verified,referral_code,lang,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?)",
                 (email, (info.get("name") or "Membre").split(" ")[0][:40], prov, oid, 1 if email else 0, secrets.token_hex(4), g.lang, now(), now()))
        _post_register(uid, None)
    else:
        uid = u["id"]
        if not u["oauth_id"]:
            ex("UPDATE users SET oauth_provider=?, oauth_id=? WHERE id=?", (prov, oid, uid))
    start_session(uid)
    return redirect(url_for("me.onboarding"))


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
