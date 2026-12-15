"""Profile Generator : crée des profils 100 % fictifs, par lots, reproductibles (seed), reprenables et sans doublons."""
import glob
import json
import os
import random
import secrets
from datetime import date, timedelta

from flask import current_app
from werkzeug.security import generate_password_hash

from ..db import ex, now, q, q1
from ..security import encrypt, sha
from ..services import wallet
from . import data

EMAIL_DOMAIN = "sim.afrodate.invalid"  # TLD réservé (RFC 2606) : jamais routable
ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "simlab_assets", "portraits")


def allocate(base, n):
    """Répartit n personnes proportionnellement à `base` ({clé: poids}) par plus forts restes ; la somme vaut exactement n."""
    tot = sum(base.values()) or 1
    raw = {k: v * n / tot for k, v in base.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[: n - sum(out.values())]:
        out[k] += 1
    return out


def default_config(**over):
    c = dict(n=500, male_ratio=0.5, age_min=21, age_max=58, regions={k: v[0] for k, v in data.REGIONS.items()}, archetypes=dict(data.ARCHETYPES),
             targets=dict(data.DAILY_TARGETS), days=7, mode="accelerated", step_minutes=60, concurrency=4, budget_usd=5.0, daily_budget_usd=1.0,
             model="openai/gpt-4o-mini", fallback_model="meta-llama/llama-3.1-8b-instruct", max_tokens=120, price_per_1k_tokens=0.0006, llm=False,
             photo_dir="", identity_share=0.3, wa_share=0.35)
    c.update(over)
    return c


def _plan(cfg, seed):
    """Listes déterministes (région, archétype, genre) pour chaque indice de persona."""
    n = cfg["n"]
    rng = random.Random(seed)
    reg = [k for k, v in allocate(cfg["regions"], n).items() for _ in range(v)]
    arc = [k for k, v in allocate(cfg["archetypes"], n).items() for _ in range(v)]
    nm = round(n * cfg["male_ratio"])
    gen = ["man"] * nm + ["woman"] * (n - nm)
    for lst in (reg, arc, gen):
        rng.shuffle(lst)
    return reg, arc, gen


def _pool(cfg):
    d = cfg.get("photo_dir") or ASSETS
    return {"man": sorted(glob.glob(os.path.join(d, "m*.jpg"))), "woman": sorted(glob.glob(os.path.join(d, "f*.jpg")))}


def _photo(cid, idx, gender, pool, rng):
    """Photo synthétique : portrait IA du pool (variantes de cadrage/luminosité), ou avatar généré si le pool est vide."""
    from PIL import Image, ImageEnhance, ImageDraw
    up = os.path.join(current_app.config["UPLOAD_DIR"], "public")
    os.makedirs(up, exist_ok=True)
    name = f"sim-c{cid}-{idx}.jpg"
    files = pool.get(gender) or []
    if files:
        im = Image.open(rng.choice(files)).convert("RGB")
        w, h = im.size
        k = rng.uniform(0, 0.07)
        im = im.crop((int(w * k * rng.random()), int(h * k * rng.random()), w - int(w * k * rng.random()), h - int(h * k * rng.random())))
        if rng.random() < 0.5:
            im = im.transpose(Image.FLIP_LEFT_RIGHT)
        im = ImageEnhance.Brightness(im).enhance(rng.uniform(0.92, 1.08))
        im = ImageEnhance.Color(im).enhance(rng.uniform(0.92, 1.08)).resize((480, 600))
    else:
        im = Image.new("RGB", (480, 600), (rng.randint(60, 200), rng.randint(60, 200), rng.randint(60, 200)))
        ImageDraw.Draw(im).ellipse((140, 120, 340, 320), fill=(235, 235, 235))
    im.save(os.path.join(up, name), quality=86)
    return name


def create_persona(cid, idx, region, archetype, gender, cfg, seed, pool, pwd_hash):
    rng = random.Random(seed * 1_000_003 + idx)
    base, cities, langw = data.REGIONS[region]
    country, towns, tz = rng.choice(cities)
    city = rng.choice(towns)
    lang = rng.choices(list(langw), weights=list(langw.values()))[0]
    g = "m" if gender == "man" else "f"
    name = rng.choice(data.FIRST[g].get(lang) or data.FIRST[g]["fr"])
    tr = data.TRAITS[archetype]
    age = int(min(cfg["age_max"], max(cfg["age_min"], rng.gauss(33, 7))))
    bd = date.today() - timedelta(days=age * 365 + rng.randint(0, 364))
    seeking = "woman" if gender == "man" else "man"
    if rng.random() < 0.06:
        seeking = "both"
    ints = rng.sample(data.INTEREST_KEYS, rng.randint(3, 6))
    labels = data.INTEREST_LABEL["fr"]
    bio = rng.choice(data.BIO.get(lang) or data.BIO["fr"]).format(i1=labels[ints[0]] if lang == "fr" else ints[0], i2=labels[ints[1]] if lang == "fr" else ints[1])
    spoken = [data.LANG_SPOKEN[lang]] + ([data.LANG_SPOKEN["en"]] if lang != "en" and rng.random() < 0.5 else [])
    email = f"sim{idx:03d}.c{cid}@{EMAIL_DOMAIN}"
    goal = rng.choice(tr["goal"])
    wa_policy, wa = "private", None
    if rng.random() < cfg.get("wa_share", 0.35):
        wa = encrypt(f"+99900{cid % 10}{idx:06d}")  # numéro non routable : jamais un vrai abonné
        wa_policy = rng.choices(["free", "paid"], weights=[0.8, 0.2])[0]
    ident = 1 if rng.random() < cfg.get("identity_share", 0.3) else 0  # « identité de test » : aucune pièce réelle
    photo = _photo(cid, idx, gender, pool, rng)
    ts = now()
    uid = ex("""INSERT INTO users(email,password_hash,display_name,birthdate,gender,seeking,country_res,country_origin,city,profession,marital,languages,interests,bio,goal,main_photo,
                wa_enc,wa_policy,wa_price,role,status,email_verified,photo_verified,identity_verified,diaspora,pref_age_min,pref_age_max,terms_at,referral_code,reg_fp,lang,
                created_at,last_seen,is_synthetic,sim_campaign)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'user','active',1,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
             (email, pwd_hash, name, bd.isoformat(), gender, seeking, country, country, city, rng.choice(data.JOBS.get(lang) or data.JOBS["fr"]),
              rng.choices(["single", "divorced", "widowed"], weights=[0.8, 0.15, 0.05])[0], ",".join(spoken), ",".join(ints), bio, goal, photo,
              wa, wa_policy, 5000 if wa_policy == "paid" else 0, 1 if rng.random() < 0.4 else 0, ident, 1 if region in ("us", "europe", "latam", "caribbean") else 0,
              max(18, age - 8), min(99, age + 10), ts, secrets.token_hex(4), sha("sim" + email), lang, ts, ts, cid))
    ex("INSERT INTO photos(user_id,file,private,status,is_main,created_at) VALUES(?,?,0,'ok',1,?)", (uid, photo, ts))
    wallet.grant_promo(uid, 50, "simlab", uid, f"simlab:{cid}:{uid}", "Crédit de laboratoire")  # promo : jamais retirable
    pid = ex("INSERT INTO sim_personas(campaign_id,user_id,idx,archetype,region,lang,tz,traits) VALUES(?,?,?,?,?,?,?,?)",
             (cid, uid, idx, archetype, region, lang, tz, json.dumps({"problem": rng.choice(data.PROBLEM_BEHAVIOURS) if archetype == "problematique" else None,
                                                                      "identity_test": bool(ident)})))
    return pid


def generate(cid, limit=None):
    """Génère (ou reprend) les profils de la campagne. Idempotent : les indices déjà créés sont ignorés."""
    c = q1("SELECT * FROM sim_campaigns WHERE id=?", (cid,))
    cfg = json.loads(c["config"])
    reg, arc, gen = _plan(cfg, c["seed"])
    have = {r["idx"] for r in q("SELECT idx FROM sim_personas WHERE campaign_id=?", (cid,))}
    pool, made = _pool(cfg), 0
    pwd = generate_password_hash(secrets.token_urlsafe(24))  # mot de passe aléatoire jamais conservé : l'accès se fait par la session de laboratoire
    for i in range(cfg["n"]):
        if i in have:
            continue
        if limit is not None and made >= limit:
            break
        create_persona(cid, i, reg[i], arc[i], gen[i], cfg, c["seed"], pool, pwd)
        made += 1
    total = len(have) + made
    ex("UPDATE sim_campaigns SET status=CASE WHEN status='draft' AND ?>=? THEN 'ready' ELSE status END, note=? WHERE id=?", (total, cfg["n"], f"{total}/{cfg['n']} profils", cid))
    return {"created": made, "total": total, "target": cfg["n"]}
