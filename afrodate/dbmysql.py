"""Couche MySQL / MariaDB : traduit le SQL « SQLite » de l'application et expose la même interface (execute, fetchone, lastrowid, rowcount).

Activation : variables d'environnement MYSQL_DATABASE (+ MYSQL_USER, MYSQL_PASSWORD, MYSQL_HOST, MYSQL_PORT) ou DATABASE_URL=mysql://user:pass@host/base.
"""
import re
from urllib.parse import unquote, urlparse


class Row(dict):
    """Ligne accessible par nom (r["x"]) ou par position (r[0]), comme sqlite3.Row."""
    def __getitem__(self, k):
        if isinstance(k, int):
            return list(self.values())[k]
        return dict.__getitem__(self, k)


def settings_from_env(env):
    url = env.get("DATABASE_URL", "")
    if url.startswith(("mysql://", "mysql+pymysql://", "mariadb://")):
        u = urlparse(url)
        return dict(host=u.hostname or "localhost", port=u.port or 3306, user=unquote(u.username or ""), password=unquote(u.password or ""), database=(u.path or "/").lstrip("/"))
    if env.get("MYSQL_DATABASE"):
        return dict(host=env.get("MYSQL_HOST", "localhost"), port=int(env.get("MYSQL_PORT", "3306") or 3306), user=env.get("MYSQL_USER", ""), password=env.get("MYSQL_PASSWORD", ""), database=env["MYSQL_DATABASE"])
    return None


# ---------------------------------------------------------------- traduction des requêtes
_RE_IGN = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.I)
_RE_REP = re.compile(r"\bINSERT\s+OR\s+REPLACE\s+INTO\b", re.I)
_RE_NOTHING = re.compile(r"\s*ON\s+CONFLICT\s*\([^)]*\)\s*DO\s+NOTHING", re.I)
_RE_UPD = re.compile(r"ON\s+CONFLICT\s*\([^)]*\)\s*DO\s+UPDATE\s+SET", re.I)
_RE_EXC = re.compile(r"\bexcluded\.(\w+)", re.I)


def translate(sql):
    s = _RE_IGN.sub("INSERT IGNORE INTO", sql)
    s = _RE_REP.sub("REPLACE INTO", s)
    if _RE_NOTHING.search(s):
        s = _RE_NOTHING.sub("", s)
        s = re.sub(r"\bINSERT\s+INTO\b", "INSERT IGNORE INTO", s, count=1, flags=re.I)
    s = _RE_UPD.sub("ON DUPLICATE KEY UPDATE", s)
    s = _RE_EXC.sub(r"VALUES(\1)", s)
    return s.replace("%", "%%").replace("?", "%s")


# ---------------------------------------------------------------- schéma
def _split_top(s):
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def convert_schema(schema):
    """Renvoie la liste des instructions MySQL équivalentes au SCHEMA SQLite."""
    stmts = [x.strip() for x in schema.split(";") if x.strip()]
    tables, indexes = {}, []
    for st in stmts:
        m = re.match(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*)\)\s*$", st, re.S | re.I)
        if m:
            tables[m.group(1)] = _split_top(m.group(2))
            continue
        m = re.match(r"CREATE (UNIQUE )?INDEX IF NOT EXISTS (\w+) ON (\w+)\s*\(([^)]*)\)", st, re.I)
        if m:
            indexes.append((m.group(1) or "", m.group(2), m.group(3), [c.strip() for c in m.group(4).split(",")]))
    keyed = {t: set() for t in tables}
    for _u, _n, t, cols in indexes:
        keyed[t].update(cols)
    for t, defs in tables.items():
        for d in defs:
            m = re.match(r"(PRIMARY KEY|UNIQUE)\s*\(([^)]*)\)", d, re.I)
            if m:
                keyed[t].update(c.strip() for c in m.group(2).split(","))
            elif re.search(r"\b(PRIMARY KEY|UNIQUE)\b", d, re.I):
                keyed[t].add(d.split()[0])
    out = []
    for t, defs in tables.items():
        cols = []
        for d in defs:
            if re.match(r"(PRIMARY KEY|UNIQUE)\s*\(", d, re.I):
                cols.append(d)
                continue
            name, typ, rest = d.split(None, 2) if len(d.split(None, 2)) == 3 else (*d.split(None, 1), "") if len(d.split(None, 1)) == 2 else (d, "TEXT", "")
            typ_u = typ.upper()
            if typ_u == "INTEGER" and re.search(r"PRIMARY KEY", rest, re.I) and not any(re.match(r"PRIMARY KEY\s*\(", x, re.I) for x in defs):
                cols.append(f"`{name}` BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY")
                continue
            if typ_u == "INTEGER":
                my = "BIGINT"
            elif typ_u == "REAL":
                my = "DOUBLE"
            elif typ_u == "TEXT":
                if name in keyed[t]:
                    my = "VARCHAR(160)"
                elif re.search(r"\bDEFAULT\b", rest, re.I):
                    my = "VARCHAR(255)"
                else:
                    my = "TEXT"
            else:
                my = typ
            if name in keyed[t] and re.search(r"PRIMARY KEY", rest, re.I):
                rest = re.sub(r"PRIMARY KEY", "NOT NULL PRIMARY KEY", rest, flags=re.I)
            cols.append(f"`{name}` {my} {rest}".strip())
        out.append(f"CREATE TABLE IF NOT EXISTS `{t}` (" + ", ".join(cols) + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    for u, n, t, cols in indexes:
        out.append(f"CREATE {u}INDEX {n} ON {t}({', '.join(cols)})")
    return out


# ---------------------------------------------------------------- connexion
class Cur:
    def __init__(self, cur):
        self._c = cur
        self.lastrowid = getattr(cur, "lastrowid", None)  # absent sur un curseur neuf (PyMySQL >= 1.2)
        self.rowcount = getattr(cur, "rowcount", -1)

    def fetchone(self):
        r = self._c.fetchone()
        return Row(r) if r is not None else None

    def fetchall(self):
        return [Row(r) for r in self._c.fetchall()]


class MyConn:
    is_mysql = True

    def __init__(self, cfg):
        import pymysql
        self._pm = pymysql
        from pymysql.constants import FIELD_TYPE
        from pymysql.converters import conversions

        def _num(x):  # SUM()/AVG() renvoient DECIMAL : même comportement que SQLite (int ou float)
            f = float(x)
            return int(f) if f == int(f) else f
        conv = dict(conversions)
        conv[FIELD_TYPE.NEWDECIMAL] = _num
        conv[FIELD_TYPE.DECIMAL] = _num
        self.conn = pymysql.connect(host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"], database=cfg["database"],
                                    charset="utf8mb4", autocommit=True, conv=conv, cursorclass=pymysql.cursors.DictCursor, connect_timeout=15)
        with self.conn.cursor() as c:
            c.execute("SET SESSION sql_mode=(SELECT REPLACE(REPLACE(@@sql_mode,'ONLY_FULL_GROUP_BY',''),'NO_ZERO_DATE',''))")

    def execute(self, sql, args=()):
        s = sql.strip()
        up = s.upper()
        if up == "BEGIN IMMEDIATE":
            self.conn.begin()
            return Cur(self.conn.cursor())
        if up.startswith("PRAGMA"):
            return Cur(self.conn.cursor())
        cur = self.conn.cursor()
        try:
            cur.execute(translate(s), tuple(args))
        except self._pm.err.OperationalError as e:
            if e.args and e.args[0] in (2006, 2013):  # connexion perdue : une reconnexion puis un seul rejeu
                self.conn.ping(reconnect=True)
                cur = self.conn.cursor()
                cur.execute(translate(s), tuple(args))
            else:
                raise
        return Cur(cur)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def executescript(self, schema):
        for st in convert_schema(schema):
            try:
                self.execute(st)
            except self._pm.err.Error as e:
                if e.args and e.args[0] in (1061, 1050):  # index / table déjà présents
                    continue
                if st.upper().startswith("CREATE INDEX") and e.args and e.args[0] in (1071, 1170, 1069):
                    continue  # un index de confort trop large : on l'ignore, l'appli fonctionne sans
                raise RuntimeError("schéma MySQL : %s -> %s" % (st[:300], e)) from e

    def columns(self, table):
        return [r["COLUMN_NAME"] for r in self.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=?", (table,)).fetchall()]

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass
