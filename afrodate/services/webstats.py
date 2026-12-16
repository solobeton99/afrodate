"""Statistiques web : pays (en-têtes CDN ou base GeoIP hors ligne), classification des sources, enregistrement enrichi.

Vie privée : aucune adresse IP n'est enregistrée. On ne garde que le pays, l'appareil, le navigateur, le système,
la langue, la source de trafic et un identifiant de visiteur anonyme (cookie). Les robots sont exclus.
"""
import re
from urllib.parse import urlparse

from ..seed import COUNTRIES

_geo = {"obj": None, "tried": False}
EXTRA = {"FR": "France", "GB": "Royaume-Uni", "US": "États-Unis", "CA": "Canada", "BE": "Belgique", "CH": "Suisse", "DE": "Allemagne", "IT": "Italie", "ES": "Espagne", "PT": "Portugal",
         "BR": "Brésil", "NL": "Pays-Bas", "IE": "Irlande", "AE": "Émirats arabes unis", "CN": "Chine", "IN": "Inde", "TR": "Turquie", "RU": "Russie", "LU": "Luxembourg", "SE": "Suède",
         "NO": "Norvège", "DK": "Danemark", "PL": "Pologne", "AU": "Australie", "JP": "Japon", "MR": "Mauritanie", "DZ": "Algérie", "TN": "Tunisie", "EG": "Égypte", "AO": "Angola"}
NAMES = {**EXTRA, **{c[0]: c[1] for c in COUNTRIES}}
SOCIAL = {"facebook": "Facebook", "fb": "Facebook", "instagram": "Instagram", "tiktok": "TikTok", "whatsapp": "WhatsApp", "t.me": "Telegram", "telegram": "Telegram", "youtube": "YouTube",
          "youtu.be": "YouTube", "twitter": "X (Twitter)", "t.co": "X (Twitter)", "x.com": "X (Twitter)", "linkedin": "LinkedIn", "pinterest": "Pinterest", "snapchat": "Snapchat", "reddit": "Reddit"}
SEARCH = {"google": "Google", "bing": "Bing", "duckduckgo": "DuckDuckGo", "yahoo": "Yahoo", "ecosia": "Ecosia", "qwant": "Qwant", "yandex": "Yandex", "baidu": "Baidu"}
MEDIUMS = ["Direct", "Réseaux sociaux", "Recherche", "Campagnes", "Autres sites"]


def flag(code):
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in code.upper()) if code and len(code) == 2 and code.isalpha() else "🌐"


def country_name(code):
    return NAMES.get((code or "").upper(), code or "Inconnu")


def country_of(headers, ip=""):
    """Pays du visiteur : en-têtes du CDN/hébergeur d'abord, sinon base GeoIP hors ligne si installée (module `geoip2fast`)."""
    for h in ("CF-IPCountry", "X-Vercel-IP-Country", "X-Country", "CloudFront-Viewer-Country", "X-AppEngine-Country"):
        v = (headers.get(h) or "").strip().upper()
        if len(v) == 2 and v.isalpha() and v not in ("XX", "T1"):
            return v
    if not ip:
        return None
    if not _geo["tried"]:
        _geo["tried"] = True
        try:
            from geoip2fast import GeoIP2Fast  # optionnel : pip install geoip2fast
            _geo["obj"] = GeoIP2Fast(verbose=False)
        except Exception:
            _geo["obj"] = None
    try:
        if _geo["obj"]:
            code = (_geo["obj"].lookup(ip).country_code or "").upper()
            return code if len(code) == 2 and code.isalpha() else None
    except Exception:
        pass
    return None


def os_of(ua):
    ua = ua or ""
    for k, v in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iOS"), ("Mac OS", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux")):
        if k in ua:
            return v
    return "autre"


def lang_of(header):
    m = re.match(r"\s*([A-Za-z]{2})", header or "")
    return m.group(1).lower() if m else None


def host_of(url):
    h = urlparse(url or "").netloc.lower()
    return h[4:] if h.startswith("www.") else h


def ref_url_of(url):
    u = urlparse(url or "")
    return (u.netloc + u.path)[:120] if u.netloc else None


def classify(source, utm_medium=None):
    """(moyen, nom lisible) pour une source de trafic."""
    s = (source or "direct").lower()
    if s == "direct":
        return "Direct", "Direct"
    if utm_medium and utm_medium.lower() in ("cpc", "paid", "ppc", "ad", "ads", "paidsocial"):
        return "Campagnes", s
    for k, v in SOCIAL.items():
        if k in s:
            return "Réseaux sociaux", v
    for k, v in SEARCH.items():
        if k in s:
            return "Recherche", v
    if "." not in s:  # utm_source=newsletter, etc.
        return "Campagnes", s
    return "Autres sites", s


def normalize_path(p):
    p = (p or "/").split("?")[0]
    p = re.sub(r"^/p/[^/]+", "/p/…", p)
    p = re.sub(r"^/a/[^/]+", "/a/…", p)
    p = re.sub(r"^/s/[^/]+", "/s/…", p)
    return re.sub(r"/\d+", "/#", p)[:80] or "/"


# ------------------------------------------------------------------ tableau de bord
from datetime import datetime, timedelta  # noqa: E402

from ..db import q, val  # noqa: E402


def _fmt(d):
    return d.strftime("%Y-%m-%d %H:%M:%S")


def _where(since, until, country, source):
    w, a = ["created_at>=?", "created_at<?"], [since, until]
    if country:
        w.append("country=?")
        a.append(country.upper())
    if source:
        w.append("source=?")
        a.append(source)
    return " AND ".join(w), a


def _pct(cur, prev):
    if not prev:
        return None
    return round(100 * (cur - prev) / prev, 1)


def overview(days=30, country="", source="", tz=0):
    """Toutes les statistiques d'une période (24 h, 7, 30, 90 j), comparées à la période précédente. Heures décalées de `tz` heures (UTC par défaut)."""
    days = days if days in (1, 7, 30, 90) else 30
    end = datetime.utcnow() + timedelta(seconds=1)
    start = end - timedelta(days=days)
    pstart = start - timedelta(days=days)
    S, E, PS = _fmt(start), _fmt(end), _fmt(pstart)
    w, a = _where(S, E, country, source)
    pw, pa = _where(PS, S, country, source)
    pv = val(f"SELECT COUNT(*) FROM pageviews WHERE {w}", a) or 0
    vis = val(f"SELECT COUNT(DISTINCT vid) FROM pageviews WHERE {w}", a) or 0
    ppv = val(f"SELECT COUNT(*) FROM pageviews WHERE {pw}", pa) or 0
    pvis = val(f"SELECT COUNT(DISTINCT vid) FROM pageviews WHERE {pw}", pa) or 0
    new = val(f"SELECT COUNT(DISTINCT vid) FROM pageviews p WHERE {w} AND NOT EXISTS(SELECT 1 FROM pageviews o WHERE o.vid=p.vid AND o.created_at<?)", a + [S]) or 0
    bounce = val(f"SELECT COUNT(*) FROM (SELECT vid FROM pageviews WHERE {w} GROUP BY vid HAVING COUNT(*)=1) t", a) or 0
    uw, ua = "COALESCE(is_synthetic,0)=0 AND created_at>=? AND created_at<?", [S, E]
    if country:
        uw += " AND country_res=?"
        ua.append(country.upper())
    signups = val(f"SELECT COUNT(*) FROM users WHERE {uw}", ua) or 0
    psignups = val(f"SELECT COUNT(*) FROM users WHERE {uw}", [PS, S] + ua[2:]) or 0
    completed = val(f"SELECT COUNT(*) FROM users WHERE {uw} AND main_photo IS NOT NULL AND bio IS NOT NULL AND bio!=''", ua) or 0
    engaged = val(f"SELECT COUNT(*) FROM users u WHERE {uw} AND (EXISTS(SELECT 1 FROM messages WHERE sender_id=u.id) OR EXISTS(SELECT 1 FROM likes WHERE from_id=u.id))", ua) or 0
    live = val("SELECT COUNT(DISTINCT vid) FROM pageviews WHERE created_at>=?", (_fmt(datetime.utcnow() - timedelta(minutes=5)),)) or 0

    # série temporelle (heures si 24 h, sinon jours), zéros inclus
    if days == 1:
        rows = q(f"SELECT substr(created_at,1,13) b, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} GROUP BY b", a)
        keys = [(end - timedelta(hours=23 - i)).strftime("%Y-%m-%d %H") for i in range(24)]
        labels = [k[11:13] + " h" for k in keys]
    else:
        rows = q(f"SELECT substr(created_at,1,10) b, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} GROUP BY b", a)
        keys = [(end - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d") for i in range(days)]
        labels = [k[8:10] + "/" + k[5:7] for k in keys]
    m = {r["b"]: r for r in rows}
    trend = dict(labels=labels, views=[m[k]["n"] if k in m else 0 for k in keys], visitors=[m[k]["u"] if k in m else 0 for k in keys])

    # heures de la journée + carte de chaleur (décalage horaire demandé)
    hours, heat = [0] * 24, [[0] * 24 for _ in range(7)]
    hrows = q(f"SELECT substr(created_at,1,13) b, COUNT(*) n FROM pageviews WHERE {w} GROUP BY b", a)
    for r in hrows:
        try:
            d = datetime.strptime(r["b"], "%Y-%m-%d %H") + timedelta(hours=tz)
        except ValueError:
            continue
        hours[d.hour] += r["n"]
        heat[d.weekday()][d.hour] += r["n"]

    # pays
    crow = q(f"SELECT COALESCE(country,'') c, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} GROUP BY c ORDER BY u DESC, n DESC LIMIT 25", a)
    su = {r["c"]: r["n"] for r in q("SELECT UPPER(COALESCE(country_res,'')) c, COUNT(*) n FROM users WHERE COALESCE(is_synthetic,0)=0 AND created_at>=? AND created_at<? GROUP BY c", (S, E))}
    countries = [dict(code=r["c"], name=country_name(r["c"]) if r["c"] else "Inconnu", flag=flag(r["c"]), views=r["n"], visitors=r["u"], share=round(100 * r["u"] / vis, 1) if vis else 0,
                      signups=su.get(r["c"], 0), conv=round(100 * su.get(r["c"], 0) / r["u"], 1) if r["u"] else 0) for r in crow]
    known = sum(1 for c in countries if c["code"])

    # sources
    srows = q(f"SELECT COALESCE(source,'direct') s, MAX(utmm) mm, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} GROUP BY s ORDER BY u DESC LIMIT 200", a)
    mediums, sources, socials = {k: 0 for k in MEDIUMS}, [], {}
    for r in srows:
        med, nm = classify(r["s"], r["mm"])
        mediums[med] += r["u"]
        ex_ = next((x for x in sources if x["name"] == nm and x["medium"] == med), None)
        if ex_:  # l.facebook.com + m.facebook.com + facebook => une seule ligne « Facebook »
            ex_["visitors"] += r["u"]
            ex_["views"] += r["n"]
            ex_["raw"] = None
        else:
            sources.append(dict(raw=r["s"], name=nm, medium=med, visitors=r["u"], views=r["n"]))
        if med == "Réseaux sociaux":
            socials[nm] = socials.get(nm, 0) + r["u"]
    refs = [dict(url=r["ref_url"], visitors=r["u"]) for r in q(f"SELECT ref_url, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} AND ref_url IS NOT NULL GROUP BY ref_url ORDER BY u DESC LIMIT 12", a)]
    camps = [dict(name=r["utm"], visitors=r["u"], views=r["n"]) for r in q(f"SELECT utm, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} AND utm IS NOT NULL AND utm!='' GROUP BY utm ORDER BY u DESC LIMIT 12", a)]

    # pages
    pages = {}
    for r in q(f"SELECT path, COUNT(*) n, COUNT(DISTINCT vid) u FROM pageviews WHERE {w} GROUP BY path ORDER BY n DESC LIMIT 300", a):
        k = normalize_path(r["path"])
        d = pages.setdefault(k, dict(path=k, views=0, visitors=0))
        d["views"] += r["n"]
        d["visitors"] = max(d["visitors"], r["u"]) if k == r["path"] else d["visitors"] + r["u"]
    pages = sorted(pages.values(), key=lambda d: -d["views"])[:12]

    def grp(col, n=8):
        return [(r["k"] or "inconnu", r["n"]) for r in q(f"SELECT COALESCE({col},'') k, COUNT(DISTINCT vid) n FROM pageviews WHERE {w} GROUP BY k ORDER BY n DESC LIMIT {n}", a)]

    live_rows = [dict(path=r["path"], country=r["country"], flag=flag(r["country"]), source=r["source"], device=r["device"], at=r["created_at"][11:19])
                 for r in q("SELECT * FROM pageviews ORDER BY id DESC LIMIT 12")]
    shorts = [dict(code=r["code"], url=r["url"], clicks=r["clicks"]) for r in q("SELECT code, url, clicks FROM short_links WHERE clicks>0 ORDER BY clicks DESC LIMIT 10")]
    return dict(
        days=days, country=country.upper(), source=source, tz=tz, period=dict(start=S[:10], end=E[:10]),
        kpi=dict(visitors=vis, views=pv, visitors_delta=_pct(vis, pvis), views_delta=_pct(pv, ppv), pages_per_visitor=round(pv / vis, 2) if vis else 0, new=new,
                 new_pct=round(100 * new / vis) if vis else 0, bounce_pct=round(100 * bounce / vis) if vis else 0, signups=signups, signups_delta=_pct(signups, psignups),
                 conversion=round(100 * signups / vis, 2) if vis else 0, live=live, countries_known=known),
        trend=trend, hours=hours, heat=heat, countries=countries, mediums=mediums, sources=sorted(sources, key=lambda x: -x["visitors"])[:12], socials=sorted(socials.items(), key=lambda x: -x[1]), referrers=refs, campaigns=camps,
        pages=pages, devices=grp("device"), browsers=grp("browser"), systems=grp("os"), languages=grp("lang"),
        funnel=[("Visiteurs", vis), ("Inscrits", signups), ("Profil complété", completed), ("Actifs (like/message)", engaged)], live_feed=live_rows, short_links=shorts,
    )


def escape_name(x):
    from markupsafe import escape
    return escape(x)
