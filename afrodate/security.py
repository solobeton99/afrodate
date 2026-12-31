"""Sécurité : CSRF, rate limit, chiffrement, TOTP, permissions, URLs signées, uploads."""
import base64
import hashlib
import hmac
import io
import os
import re
import secrets
import struct
import time
from functools import wraps
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer
from PIL import Image, ImageOps

from .db import ex, q1, now

# ---------------------------------------------------------------- chiffrement
def _fernet():
    key = base64.urlsafe_b64encode(hashlib.sha256(("enc:" + current_app.config["SECRET_KEY"]).encode()).digest())
    return Fernet(key)


def encrypt(s):
    return "enc:" + _fernet().encrypt(str(s).encode()).decode() if s else s


def decrypt(s):
    if not s:
        return s
    if not str(s).startswith("enc:"):
        return s
    try:
        return _fernet().decrypt(s[4:].encode()).decode()
    except InvalidToken:
        return ""


def sha(s):
    return hashlib.sha256(str(s).encode()).hexdigest()


# ---------------------------------------------------------------------- CSRF
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
        # sinon le jeton disparaît dès que le téléphone ferme l'appli Facebook en arrière-plan : le formulaire répondait « 400 CSRF »
        session.permanent = True
    return session["csrf"]


CSRF_SOFT = {"auth.register", "auth.login"}  # ces vues réaffichent leur formulaire avec un message clair au lieu d'une page d'erreur


def check_csrf():
    g.csrf_expired = False
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    ep = request.endpoint or ""
    if ep.startswith(("api.", "webhooks.")) or request.path in ("/mcp", "/t/e") or request.path.startswith(("/api/v1/", "/webhooks/", "/unsubscribe/")):
        return
    tok = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
    if not tok or not hmac.compare_digest(tok, session.get("csrf", "")):
        if ep in CSRF_SOFT:
            g.csrf_expired = True  # la vue ne traite RIEN et redonne un jeton neuf
            return
        abort(400, "CSRF")


# ----------------------------------------------------------------- rate limit
def rate_limit(key, limit, seconds):
    """True si autorisé. Fenêtre fixe stockée en base (partagée entre workers)."""
    t = int(time.time())
    r = q1("SELECT window_start, n FROM rate WHERE k=?", (key,))
    if not r or t - r["window_start"] >= seconds:
        ex("INSERT INTO rate(k,window_start,n) VALUES(?,?,1) ON CONFLICT(k) DO UPDATE SET window_start=excluded.window_start, n=1", (key, t))
        return True
    if r["n"] >= limit:
        return False
    ex("UPDATE rate SET n=n+1 WHERE k=?", (key,))
    return True


def client_ip():
    return (request.headers.get("X-Forwarded-For", request.remote_addr or "") or "").split(",")[0].strip()


def throttle(name, limit, seconds, per="ip"):
    ident = client_ip() if per == "ip" else str(getattr(g, "user", None) and g.user["id"])
    if not rate_limit(f"{name}:{ident}", limit, seconds):
        abort(429)


# ---------------------------------------------------------------------- TOTP
def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(10)).decode()


def totp(secret, t=None, step=30, digits=6):
    key = base64.b32decode(secret)
    counter = int((t or time.time()) // step)
    h = hmac.new(key, struct.pack(">Q", counter), "sha1").digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def verify_totp(secret, code):
    code = re.sub(r"\D", "", code or "")
    return any(hmac.compare_digest(totp(secret, time.time() + d * 30), code) for d in (-1, 0, 1))


# -------------------------------------------------------------- URLs signées
def _ser():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="media")


def sign_media(name, viewer_id, ttl=600):
    return url_for("media.private", token=_ser().dumps({"f": name, "u": viewer_id}), _external=False)


def unsign_media(token, ttl=600):
    try:
        return _ser().loads(token, max_age=ttl)
    except BadSignature:
        return None


# ------------------------------------------------------------- permissions
PERMS = {
    "admin": {"*"},
    "moderator": {"moderation", "verification", "users:read", "reports", "blog"},
    "finance": {"finance", "withdrawals", "payments", "users:read"},
    "support": {"users:read", "support", "reports"},
}


def has_perm(user, perm):
    if not user:
        return False
    p = PERMS.get(user["role"], set())
    return "*" in p or perm in p


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not g.user:
            if request.headers.get("X-Requested-With") == "fetch" or request.is_json:
                return jsonify(error="auth"), 401
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        if not g.user["birthdate"] and request.endpoint not in ("me.onboarding", "auth.logout"):
            return redirect(url_for("me.onboarding"))
        return f(*a, **k)
    return w


def needs(perm):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.user:
                return redirect(url_for("auth.login", next=request.path))
            if not has_perm(g.user, perm):
                abort(403)
            return f(*a, **k)
        return w
    return deco


# ------------------------------------------------------------------- uploads
ALLOWED_IMG = {"JPEG", "PNG", "WEBP", "GIF"}


def save_image(file_storage, subdir="public", max_side=1280, quality=82):
    """Valide, nettoie (EXIF) et optimise une image. Retourne le nom de fichier ou None."""
    if not file_storage or not file_storage.filename:
        return None
    data = file_storage.read()
    if not data or len(data) > 8 * 1024 * 1024:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ALLOWED_IMG:
            return None
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        return None
    im.thumbnail((max_side, max_side))
    name = secrets.token_hex(12) + ".jpg"
    d = os.path.join(current_app.config["UPLOAD_DIR"], subdir)
    os.makedirs(d, exist_ok=True)
    im.save(os.path.join(d, name), "JPEG", quality=quality, optimize=False)
    return name


AUDIO_OK = {"audio/webm", "audio/ogg", "audio/mpeg", "audio/mp4", "audio/wav", "audio/x-m4a"}


def save_audio(file_storage, subdir="private"):
    if not file_storage or not file_storage.filename:
        return None
    mt = (file_storage.mimetype or "").split(";")[0]
    data = file_storage.read()
    if mt not in AUDIO_OK or not data or len(data) > 3 * 1024 * 1024:
        return None
    ext = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/wav": ".wav"}[mt]
    name = secrets.token_hex(12) + ext
    d = os.path.join(current_app.config["UPLOAD_DIR"], subdir)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "wb") as fh:
        fh.write(data)
    return name


# ------------------------------------------------------- détection d'arnaques
SCAM_PATTERNS = [
    r"western\s*union", r"money\s*gram", r"gift\s*card", r"carte\s*cadeau", r"bitcoin|crypto|usdt",
    r"envoie[- ]?moi (de )?l'?argent", r"send me money", r"(besoin|need) (d')?(urgent|urgence|money|argent)",
    r"frais (de )?(douane|colis|visa)", r"(transf[eé]r(e|er)|envoy(e|er)) .{0,20}(momo|mobile money|orange money)",
    r"investir|investment opportunity", r"mon (compte|code) (bancaire|pin)",
]
_SCAM_RE = re.compile("|".join(SCAM_PATTERNS), re.I)


def scam_signal(text):
    return bool(text and _SCAM_RE.search(text))


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def norm_phone(p):
    p = re.sub(r"[^\d+]", "", p or "")
    if p.startswith("00"):
        p = "+" + p[2:]
    return p if re.fullmatch(r"\+\d{8,15}", p) else None
