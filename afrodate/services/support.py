"""Support : tickets (formulaire de contact et bouton d'aide), base d'aide interrogée par mots-clés puis, si l'IA est configurée,
reformulée par l'IA à partir des seuls articles de la base. Si on ne sait pas : proposition d'ouvrir un ticket."""
import re
import secrets
import unicodedata

from flask import current_app

from ..db import ex, now, q, q1, val
from . import notify

STOP = set("les des une un le la de du et ou en au aux pour sur dans par que qui quoi est suis sont comment pourquoi puis peux peut mon ma mes ton ta tes the and how what can je tu il nous vous ils pas plus avec sans quand ou où ici cela ceci cette ces faire veux voudrais voudrai".split())


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return re.sub(r"[^a-z0-9 ]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn"))


def tokens(s):
    return {t for t in norm(s).split() if len(t) >= 3 and t not in STOP}


def _stem(t):
    return t[:-1] if len(t) > 4 and t.endswith("s") else t


def search(question, n=4):
    qt = {_stem(t) for t in tokens(question)}
    scored = []
    for a in q("SELECT * FROM help_articles WHERE active=1"):
        kw = {_stem(t) for t in tokens(a["keywords"])}
        qq = {_stem(t) for t in tokens(a["question"])}
        sc = sum(2 for t in qt if t in kw) + sum(1 for t in qt if t in qq and t not in kw)
        if sc:
            scored.append((sc, a))
    scored.sort(key=lambda x: -x[0])
    return scored[:n]


def answer(user, question, lang_hint=""):
    """Retourne (texte|None, lien|None). None = on ne sait pas."""
    question = (question or "").strip()[:400]
    hits = search(question)
    if hits and hits[0][0] >= 3:
        return hits[0][1]["answer"], hits[0][1]["link"]
    try:
        from .core import ai_run, AIError
        ctx = "\n\n".join(f"Q: {a['question']}\nR: {a['answer']}" for _s, a in (hits or [])[:4]) or "(aucun article)"
        txt = ai_run(user, "help", f"Articles d'aide :\n{ctx}\n\nQuestion du membre : {question}", lang_hint)
        if txt and "NO_ANSWER" not in txt:
            return txt, (hits[0][1]["link"] if hits else None)
    except Exception:  # noqa — IA non configurée / quota : on retombe sur « je ne sais pas »
        pass
    return None, None


def log_question(uid, question, answered):
    ex("INSERT INTO help_log(user_id,question,answered,created_at) VALUES(?,?,?,?)", (uid, (question or "")[:400], 1 if answered else 0, now()))


# ---------------------------------------------------------------- tickets
def create_ticket(subject, body, email, name="", user_id=None, source="form"):
    tid = ex("INSERT INTO support_tickets(token,user_id,name,email,subject,status,source,created_at,updated_at) VALUES(?,?,?,?,?,'open',?,?,?)",
             (secrets.token_urlsafe(16), user_id, (name or "")[:80], email[:160], (subject or "Question")[:100], source, now(), now()))
    ref = f"AD-{tid:06d}"
    ex("UPDATE support_tickets SET ref=? WHERE id=?", (ref, tid))
    ex("INSERT INTO support_messages(ticket_id,author,body,created_at) VALUES(?,?,?,?)", (tid, "user", (body or "")[:3000], now()))
    t = q1("SELECT * FROM support_tickets WHERE id=?", (tid,))
    notify.send_email(email, f"Votre demande {ref} a bien été reçue",
                      f"Bonjour {name or ''},\n\nNous avons bien reçu votre message. Numéro de ticket : {ref}\nSujet : {t['subject']}\n\n"
                      f"Suivez la réponse ici : {link(t)}\n\nL'équipe AfroDate", shorten=False)
    return t


def link(t):
    return f"{current_app.config['BASE_URL']}/ticket/{t['ref']}?t={t['token']}"


def add_message(t, author, body):
    ex("INSERT INTO support_messages(ticket_id,author,body,created_at) VALUES(?,?,?,?)", (t["id"], author, (body or "")[:3000], now()))
    ex("UPDATE support_tickets SET status=?, updated_at=? WHERE id=?", ("answered" if author == "staff" else "open", now(), t["id"]))
    if author == "staff":
        notify.send_email(t["email"], f"Réponse à votre demande {t['ref']}", f"Bonjour,\n\nNous avons répondu à votre demande {t['ref']} :\n\n{body}\n\nVoir et répondre : {link(t)}\n\nL'équipe AfroDate", shorten=False)
        if t["user_id"]:
            ex("INSERT INTO notifications(user_id,kind,title,body,link,created_at) VALUES(?,?,?,?,?,?)", (t["user_id"], "support", f"Réponse à votre demande {t['ref']}", (body or "")[:200], f"/ticket/{t['ref']}", now()))


KB = [
 ("Comment créer mon compte ?", "inscription inscrire compte creer rejoindre register", "Cliquez sur « S'inscrire gratuitement », renseignez votre profil en 3 étapes (infos, photo, préférences) et confirmez que vous avez 18 ans ou plus. L'inscription est gratuite.", "/register"),
 ("Comment compléter mon profil ?", "completer profil photo bio informations", "Ouvrez Profil → Compléter mon profil : ajoutez une photo principale, des photos supplémentaires et vos informations. Un profil complet reçoit plus de visites.", "/me/profile"),
 ("Pourquoi ma photo n'apparaît pas ?", "photo approbation moderation attente validee refusee visible", "Toute photo est vérifiée par un modérateur avant d'être visible. Les photos de nudité, de contenu sexuel ou violent sont refusées. Vous êtes notifié(e) de la décision.", "/me/profile"),
 ("Comment faire vérifier mon profil (selfie) ?", "verification verifier selfie badge verifie identite geste", "Allez dans Vérification : prenez un selfie en direct en réalisant le geste demandé. Un profil vérifié obtient plus de confiance et moins de limites. Les badges de vérification ne s'achètent jamais.", "/me/verify"),
 ("Quelles sont les limites sans photo ou sans vérification ?", "limite limites quota conversations likes photo verifie restriction", "Pour lutter contre les faux profils, le nombre de conversations, de likes et de profils affichés est limité tant que vous n'avez pas de photo ou que votre photo n'est pas vérifiée. Ajoutez une photo, puis faites-la vérifier pour lever ces limites.", "/me/verify"),
 ("Que sont les AfroCoins ?", "afrocoins coins monnaie points credits", "Les AfroCoins sont la monnaie de l'application. Tout ce qui est payant (boost, cadeaux, albums privés…) se paie en AfroCoins. La conversion en monnaie réelle n'apparaît qu'à la recharge, au crédit et au retrait.", "/wallet"),
 ("Comment recharger mes AfroCoins ?", "recharger recharge acheter afrocoins paiement carte mobile money", "Ouvrez Portefeuille → Recharger, choisissez un pack et un moyen de paiement disponible. Les AfroCoins sont crédités dès la confirmation du paiement.", "/wallet"),
 ("Comment retirer mon argent (AfroCash) ?", "retrait retirer afrocash gains argent virement", "Les gains (parrainage, albums vendus…) arrivent en AfroCash, disponible après un délai de sécurité. Demandez un retrait depuis Portefeuille ; une vérification d'identité peut être demandée.", "/wallet"),
 ("Comment fonctionne le parrainage ?", "parrainage parrain filleul lien commission affiliation inviter", "Partagez votre lien de parrainage (Profil → Parrainage). Vous gagnez 10 % de ce que dépensent en recharges les membres inscrits par votre lien, pendant 12 mois, versés en AfroCash après un délai de sécurité.", "/me/referral"),
 ("Comment vendre mon album privé ?", "album prive vendre prix galerie photos privees", "Il faut avoir 18 ans ou plus, un profil vérifié et au moins 3 photos privées approuvées. Fixez un prix en AfroCoins dans Mon album. Les photos sont filmées avec filigrane et soumises à une modération stricte.", "/me/album"),
 ("Qui a regardé mon profil ?", "visiteurs visites regarde profil vu qui", "Profil → Mes visiteurs liste les personnes qui ont visité votre profil (7 ou 30 jours). Il faut une photo pour voir les détails.", "/me/visitors"),
 ("Qu'est-ce que la compatibilité astrale ?", "astrale compatibilite signe astrologique zodiaque", "Depuis la liste de vos visiteurs, le lien « Compatibilité astrale » compare votre signe à celui de la personne. Cette fonction est gratuite pour le moment ; elle pourra devenir payante en AfroCoins plus tard.", "/me/visitors"),
 ("Comment envoyer un message ?", "message ecrire envoyer conversation chat contacter", "Ouvrez le profil d'un membre puis « Message », ou allez dans Messages. Tant que la personne n'a pas répondu, le nombre de messages est limité et les numéros/liens sont bloqués pour votre sécurité.", "/messages"),
 ("Pourquoi je ne peux pas envoyer mon numéro ?", "numero telephone lien whatsapp bloque coordonnees", "Les numéros, liens et pseudos sont bloqués avant la première réponse de l'autre personne, pour lutter contre les arnaques. Utilisez la demande WhatsApp intégrée pour partager votre contact en confiance.", "/messages"),
 ("Quelqu'un me demande de l'argent, que faire ?", "argent arnaque escroc scam demande virement cadeau suspect", "N'envoyez jamais d'argent ni de code reçu par SMS à quelqu'un que vous n'avez pas rencontré. Signalez le profil avec le bouton Signaler et bloquez-le : notre équipe traite les signalements.", "/page/safety"),
 ("Comment bloquer ou signaler quelqu'un ?", "bloquer signaler bloque signalement harcelement abus", "Sur le profil ou dans la conversation, utilisez « Bloquer » ou « Signaler ». Une personne bloquée ne peut plus vous écrire ni voir votre profil.", "/page/safety"),
 ("Comment augmenter ma visibilité (boost) ?", "boost visibilite mise en avant booster promouvoir", "Boost & VIP propose des boosts d'une heure à 7 jours, payables en AfroCoins, pour apparaître en premier.", "/boost"),
 ("J'ai oublié mon mot de passe", "mot de passe oublie reinitialiser password connexion login", "Sur la page de connexion, cliquez sur « Mot de passe oublié » et suivez le lien reçu par e-mail.", "/forgot"),
 ("Comment changer la langue ?", "langue changer francais anglais portugais espagnol arabe swahili", "Utilisez le menu de langue en haut de l'écran (français, anglais, portugais, espagnol, arabe, swahili).", ""),
 ("Comment supprimer mon compte ou télécharger mes données ?", "supprimer suppression compte donnees exporter telecharger rgpd effacer", "Dans Paramètres, vous pouvez exporter vos données et supprimer votre compte. La suppression est définitive.", "/settings"),
 ("Comment installer l'application sur mon téléphone ?", "installer application appli telephone ecran accueil android iphone", "Ouvrez afrodate.org/installer : bouton d'installation sur Android (Chrome), ou Partager → « Sur l'écran d'accueil » sur iPhone (Safari).", "/installer"),
 ("Comment recevoir moins de notifications ?", "notification notifications email push desactiver alertes", "Dans Paramètres → Notifications, choisissez par type d'événement les e-mails et notifications que vous souhaitez.", "/settings"),
 ("Comment contacter le support ?", "support contact aide assistance probleme ticket equipe", "Utilisez le formulaire Contact : vous recevez un numéro de ticket par e-mail et un lien pour suivre la réponse.", "/contact"),
]


def seed_kb():
    if val("SELECT COUNT(*) FROM help_articles") == 0:
        for qq, kw, a, l in KB:
            ex("INSERT INTO help_articles(question,keywords,answer,link) VALUES(?,?,?,?)", (qq, kw, a, l))
    ex("INSERT OR IGNORE INTO ai_features(code,label,model,fallback_model,system_prompt,daily_free,coin_cost) VALUES(?,?,?,?,?,30,0)",
       ("help", "Aide AfroDate (bouton d'aide)", "openai/gpt-4o-mini", "meta-llama/llama-3.1-8b-instruct",
        "Tu es l'assistant d'aide de l'application de rencontres AfroDate. Réponds en 4 phrases maximum, uniquement à partir des articles fournis. Si la réponse n'est pas dans les articles, réponds exactement NO_ANSWER. Ne demande jamais de mot de passe ni de coordonnées bancaires."))
