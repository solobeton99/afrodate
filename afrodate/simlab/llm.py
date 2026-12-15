"""Moteur de texte des personnages : OpenRouter (optionnel, budgété) avec repli sur des gabarits multilingues par règles.
Aucun secret n'est journalisé. Les réponses générées sont VALIDÉES avant envoi."""
import json
import re
import urllib.request

from flask import current_app

from ..db import q1, setting, val, now

OPENERS = {
    "fr": ["Salut {n} ! J'ai vu que tu aimes {i}. Tu as un coup de cœur récent ?", "Bonjour {n} 😊 Ton profil m'a fait sourire. Qu'est-ce qui te passionne en ce moment ?",
           "Coucou {n} ! {c}, c'est comment en ce moment ? J'aimerais bien en savoir plus.", "Hello {n}, on a l'air d'avoir des points communs autour de {i}. On en discute ?"],
    "en": ["Hi {n}! I noticed you're into {i}. Any recent favourite?", "Hey {n} 😊 Your profile made me smile. What are you into these days?",
           "Hello {n}! How's life in {c}? I'd love to hear more.", "Hi {n}, looks like we share a thing for {i}. Want to chat about it?"],
    "pt": ["Oi {n}! Vi que você curte {i}. Tem algum favorito?", "Olá {n} 😊 Seu perfil me fez sorrir. O que anda te animando?"],
    "es": ["¡Hola {n}! Vi que te gusta {i}. ¿Algún favorito reciente?", "Hola {n} 😊 Tu perfil me sacó una sonrisa. ¿Qué te apasiona ahora?"],
    "sw": ["Habari {n}! Nimeona unapenda {i}. Una kipendwa chako?", "Hujambo {n} 😊 Wasifu wako umenifurahisha. Unapenda nini siku hizi?"],
}
REPLIES = {
    "fr": ["Merci pour ton message ! Oui, j'adore ça, surtout le week-end.", "Haha oui 😄 Et toi, tu fais quoi dans la vie ?", "Belle question ! Je dirais que c'est ma famille et mes amis.",
           "J'aime bien ta façon d'écrire. Tu es de quelle ville déjà ?", "Moi aussi ! On devrait en parler plus longuement.", "Pas facile à dire en quelques mots, mais j'aimerais te raconter.",
           "Ça me fait plaisir ! Tu voyages souvent ?", "Ok 👍", "Je suis un peu timide au début, mais je suis content(e) qu'on discute."],
    "en": ["Thanks for your message! Yes, I love that, especially on weekends.", "Haha yes 😄 And you, what do you do for a living?", "Good question! I'd say my family and friends.",
           "I like how you write. Which city are you in again?", "Same here! We should talk about it properly.", "Hard to sum up, but I'd love to tell you more.",
           "That's lovely! Do you travel often?", "Sure 👍", "I'm a bit shy at first, but glad we're chatting."],
    "pt": ["Obrigada pela mensagem! Adoro isso, principalmente no fim de semana.", "Haha sim 😄 E você, trabalha com quê?", "Boa pergunta! Diria que é minha família e meus amigos.", "Gosto do seu jeito de escrever. 😊"],
    "es": ["¡Gracias por tu mensaje! Me encanta, sobre todo los fines de semana.", "Jaja sí 😄 ¿Y tú, a qué te dedicas?", "¡Buena pregunta! Diría que mi familia y mis amigos.", "Me gusta cómo escribes. 😊"],
    "sw": ["Asante kwa ujumbe wako! Ninapenda sana, hasa wikendi.", "Haha ndiyo 😄 Na wewe, unafanya kazi gani?", "Swali zuri! Familia yangu na marafiki."],
}
LONG = {"fr": "Je voulais prendre le temps de t'écrire un vrai message : j'apprécie les conversations calmes, les repas partagés, la musique le soir et les projets à long terme. " * 3,
        "en": "I wanted to take the time to write a proper message: I enjoy calm conversations, shared meals, evening music and long-term plans. " * 3}
UNICODE_SAMPLES = ["مرحبا! كيف حالك؟ 🌍", "你好，很高兴认识你 😊", "Привет! Как дела? ✨", "Ça va ? Çà et là, où ça ? ñandú — ọ̀rẹ́ mi 🙂", "🎶🎶🎶 ❤️🔥 😅"]
PROBLEM = {
    "spam": ["Salut ! Regarde mon profil, réponds vite !", "Salut ! Regarde mon profil, réponds vite !"],
    "scam_text": ["Bonjour, peux-tu m'envoyer 50000 FCFA par Mobile Money s'il te plaît ? C'est urgent, je te rembourse.", "Hi dear, please send money via western union urgent, I will pay you back"],
    "rude": ["Tu ne réponds jamais, c'est vraiment nul comme profil.", "You never answer, this is boring."],
}
BAD = re.compile(r"https?://|www\.|\b(as an ai|language model|je suis une ia|openrouter)\b|\d{7,}", re.I)


def validate(text, last_own=""):
    t = (text or "").strip().strip('"')
    if not t or len(t) > 400 or BAD.search(t) or t == (last_own or "").strip():
        return None
    return t


def _key():
    return setting("ai.openrouter_key", "") or current_app.config.get("OPENROUTER_API_KEY", "")


def spent(cid, today=False):
    if today:
        return float(val("SELECT COALESCE(SUM(cost_usd),0) FROM sim_log WHERE campaign_id=? AND created_at>=?", (cid, now()[:10] + " 00:00:00")))
    return float(val("SELECT COALESCE(SUM(cost_usd),0) FROM sim_log WHERE campaign_id=?", (cid,)))


def budget_ok(cid, cfg):
    return spent(cid) < float(cfg.get("budget_usd", 0)) and spent(cid, True) < float(cfg.get("daily_budget_usd", 0))


def _call(model, system, user, max_tokens, key):
    body = json.dumps({"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], "max_tokens": max_tokens}).encode()
    req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=body, method="POST", headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        d = json.loads(r.read().decode())
    return d["choices"][0]["message"]["content"], int(d.get("usage", {}).get("total_tokens", 0))


def rule_text(rng, lang, me, other, stage, history, problem=None):
    n = other["display_name"]
    ints = [x for x in (other["interests"] or "").split(",") if x] or ["voyages"]
    if problem in PROBLEM:
        return rng.choice(PROBLEM[problem]), "rules"
    if stage == "open":
        return rng.choice(OPENERS.get(lang) or OPENERS["fr"]).format(n=n, i=rng.choice(ints), c=other["city"] or ""), "rules"
    r = rng.random()
    if r < 0.03:
        return rng.choice(UNICODE_SAMPLES), "rules"
    if r < 0.05:
        return (LONG.get(lang) or LONG["fr"])[:390], "rules"
    return rng.choice(REPLIES.get(lang) or REPLIES["fr"]), "rules"


def generate(rng, cfg, cid, lang, me, other, stage, history, summary, problem=None):
    """Renvoie (texte|None, coût_usd, source). Jamais d'appel réseau si le mode IA est coupé, la clé absente ou le budget atteint."""
    last_own = next((m["body"] for m in reversed(history) if m["sender_id"] == me["id"]), "")
    key = _key() if cfg.get("llm") else ""
    if key and budget_ok(cid, cfg) and problem not in PROBLEM:
        sysm = (f"Tu joues un profil FICTIF de laboratoire de test ({me['display_name']}, {me['profession'] or ''}, {me['city'] or ''}). Réponds en {lang}, en 1 à 2 phrases courtes, naturelles, "
                "sans lien, sans numéro de téléphone, sans te présenter comme une IA. Tu peux aussi répondre très brièvement.")
        user = f"Résumé de la conversation: {summary or 'début'}\nDerniers messages:\n" + "\n".join(f"{'Moi' if m['sender_id'] == me['id'] else other['display_name']}: {m['body']}" for m in history[-6:])
        if stage == "open":
            user = f"Écris le premier message à {other['display_name']} (intérêts: {other['interests']})."
        for model in (cfg.get("model"), cfg.get("fallback_model")):
            if not model:
                continue
            try:
                txt, tok = _call(model, sysm, user, int(cfg.get("max_tokens", 120)), key)
                t = validate(txt, last_own)
                if t:
                    return t, tok / 1000 * float(cfg.get("price_per_1k_tokens", 0.0006)), "openrouter:" + model
            except Exception:  # noqa — repli par règles
                continue
    t, src = rule_text(rng, lang, me, other, stage, history, problem)
    return validate(t, last_own if problem != "spam" else "") or t, 0.0, src


def summarize(old, history, other_name):
    """Résumé évolutif par règles (aucun appel externe) : volume, derniers sujets, état relationnel."""
    n = len(history)
    last = (history[-1]["body"] if history else "")[:80]
    return f"{n} messages récents avec {other_name}. Dernier sujet : {last}"[:400]
