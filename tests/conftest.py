import os
import re
import tempfile

import pytest

from afrodate import create_app
from afrodate.db import ex, q1, now


def _reset_mysql():
    """Tests sur MySQL/MariaDB (TEST_MYSQL=1 + variables MYSQL_*) : base vidée avant chaque test."""
    import pymysql
    from afrodate.dbmysql import settings_from_env
    c = settings_from_env(os.environ)
    con = pymysql.connect(host=c["host"], port=c["port"], user=c["user"], password=c["password"], database=c["database"], autocommit=True)
    cur = con.cursor()
    cur.execute("SET FOREIGN_KEY_CHECKS=0")
    cur.execute("SHOW TABLES")
    for (t,) in cur.fetchall():
        cur.execute(f"DROP TABLE `{t}`")
    con.close()


@pytest.fixture()
def app(tmp_path):
    if os.environ.get("TEST_MYSQL"):
        _reset_mysql()
    a = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite3"), "UPLOAD_DIR": str(tmp_path / "up"), "SECRET_KEY": "test-secret", "OTP_ECHO": True})
    os.makedirs(a.config["UPLOAD_DIR"], exist_ok=True)
    a.config["LIMITS_OFF_FOR_TESTS"] = True
    return a


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_of(client, path="/login"):
    r = client.get(path)
    m = re.search(r'name="csrf" content="([^"]+)"', r.get_data(as_text=True))
    return m.group(1)


def register(client, email, name="Test", gender="man", seeking="woman", birth="1995-05-05", pw="motdepasse1"):
    tok = csrf_of(client, "/register")
    return client.post("/register", data=dict(csrf_token=tok, email=email, display_name=name, password=pw, birthdate=birth, gender=gender, seeking=seeking, terms="1"), follow_redirects=False)


def login(client, ident, pw="motdepasse1"):
    tok = csrf_of(client, "/login")
    return client.post("/login", data=dict(csrf_token=tok, identifier=ident, password=pw), follow_redirects=False)


@pytest.fixture()
def make_user(app):
    """Crée un utilisateur actif et vérifié directement en base ; renvoie (client connecté, id)."""
    from werkzeug.security import generate_password_hash

    def _mk(email, name="User", gender="man", seeking="woman", role="user", birth="1994-03-03", country="CM", city="Douala", phone_verified=1):
        with app.app_context():
            from afrodate.db import ex as _ex, q1 as _q1
            from afrodate import ensure_schema
            ensure_schema(app)
            from afrodate.db import set_setting as _ss, setting as _st
            if _st('gifts.recv_min_days') is None:
                _ss('gifts.recv_min_days', '0')
            uid = _ex("""INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,country_res,city,role,status,email_verified,phone_verified,terms_at,referral_code,created_at,bio,main_photo)
                         VALUES(?,?,?,?,?,?,?,?,?,'active',1,?,?,?,?,?,?)""",
                       (email, generate_password_hash("motdepasse1"), name, birth, gender, seeking, country, city, role, phone_verified, now(), email[:6] + "RF", now(), "Bonjour", None))
        c = app.test_client()
        r = login(c, email)
        assert r.status_code in (302, 303), r.get_data(as_text=True)[:300]
        return c, uid
    return _mk
