# AfroDate Simulation Lab

Module d'administration **permanent mais inactif par défaut** qui fait vivre 500 profils 100 % fictifs sur un environnement **de test** (jamais la production) pour valider les parcours fonctionnels, financiers et la charge avant l'ouverture au public.

> **Ne l'activez jamais en production.** Le code refuse de démarrer si la configuration ressemble à la production, et ne se déploie sur aucun serveur sans autorisation explicite.

## Garde-fous (tous obligatoires)

Le lab ne démarre que si **toutes** ces conditions sont vraies (sinon `create_app` lève une erreur et les commandes retournent le code 2) :

| Condition | Variable / réglage |
|---|---|
| Lab activé explicitement | `SIMLAB_ENABLED=1` |
| Marqueur d'environnement de test (côté serveur) | `APP_ENV=test` |
| URL publique non-production | `BASE_URL` ≠ `afrodate.org` / `www.afrodate.org` |
| Clé du lab (≥ 24 caractères) | `SIMLAB_KEY` |
| Aucun envoi d'e-mail réel | `SMTP_HOST` vide |
| Aucun SMS réel | `SMS_PROVIDER=log` |
| Paiements en bac à sable, clés réelles bloquées | réglage `payments.mode=sandbox`, `payments.live_enabled≠1` |

Sans `SIMLAB_ENABLED=1`, le module **n'est même pas enregistré** (les URL `/admin/simlab/*` répondent 404) et l'onglet est invisible.

Isolation données : base, dossier `UPLOAD_DIR`, clés et files **dédiés au test** (utilisez une base séparée, ex. `test.afrodate.org` avec sa propre base MySQL).

## Isolation synthétique / réel
- Tous les comptes du lab : `is_synthetic=1`, `sim_campaign=<id>`, e-mail `…@sim.afrodate.invalid`, numéros WhatsApp non routables `+99900…`, photos synthétiques.
- « Mur » synthétique ↔ réel : découverte, profils, likes, messages, cadeaux/WhatsApp (`sim_wall`) refusés dans les deux sens.
- Exclus des statistiques commerciales (tableau de bord, analytics, MCP, compteurs publics) et des conversions Afroly (clics `sim-…`).
- Aucun profil IA n'est présenté comme un vrai célibataire.
- E-mails/SMS : collectés dans l'outbox locale, jamais envoyés. Publications Facebook/Publiax : non appelées. Paiements : prestataire `sandbox` uniquement.

## Installation (environnement de test)
```bash
export APP_ENV=test SIMLAB_ENABLED=1 SIMLAB_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
export BASE_URL=https://test.afrodate.org DATABASE=/chemin/test.sqlite3   # ou MYSQL_* d'une base de TEST
export UPLOAD_DIR=/chemin/uploads-test SMS_PROVIDER=log                    # SMTP_HOST vide
flask --app afrodate init-db
flask --app afrodate simlab check
```
Variables optionnelles : `OPENROUTER_API_KEY` (ou réglage `ai.openrouter_key`) — **jamais** dans le frontend, les logs ou git.

## Lancer une campagne
```bash
flask --app afrodate simlab create --name "Phase 1" --n 500 --days 7 --seed 2026 [--llm --budget 5 --daily-budget 1]
flask --app afrodate simlab run 1            # simulation accélérée (reprenable)
flask --app afrodate simlab scenarios 1      # scénarios fonctionnels + financiers
flask --app afrodate simlab report 1 --format md
flask --app afrodate simlab stop 1           # arrêt d'urgence
flask --app afrodate simlab clean 1          # aperçu ; puis --confirm "NETTOYER 1"
```
Ou via l'interface : **Admin → 🧪 Simulation Lab** (créer, générer, démarrer, pause, reprendre, un pas, arrêt d'urgence, interrupteur global, scénarios, rapports, exports CSV/JSON, nettoyage avec aperçu + confirmation).

- `--force` (commande `run`) : urgence pour tester sans attendre (exécute même en pause ; **jamais** si l'interrupteur global `simlab.kill=1` est actif).
- États : brouillon → prête → en cours ⇄ pause → terminée / arrêtée / erreur.
- Horloge de simulation explicite (`sim_clock`) : mode **accéléré** (pas de 60 min par défaut) ou **temps réel**. Fuseau horaire par personnage ; courbe d'activité horaire locale.
- Tâches : file `sim_tasks` avec clé d'idempotence unique (replanifier la même fenêtre ne duplique rien) ; prise atomique `UPDATE … WHERE status='pending'` (pas de double exécution) ; workers à concurrence bornée.
- Les likes sont émis selon la compatibilité et la sélectivité de l'archétype ; **les matchs émergent des likes réciproques, ils ne sont jamais forcés**.

## Agents
| Agent | Rôle |
|---|---|
| Profile Generator | `generator.py` : identités fictives, photos synthétiques, graine, reprise, anti-doublon |
| Behaviour | connexion, visites, recherche, likes/favoris, publications, commentaires |
| Conversation | ouverture/réponses, rythme et silences, résumé évolutif, validation avant envoi |
| Finance | recharges (succès/échec/annulé/rappel dupliqué), cadeaux, WhatsApp, retraits |
| Security | signalements, comportements problématiques simulés (spam, arnaque, rafales) |
| QA | enregistre les anomalies (scénario, horodatage, version du code, seed, étapes, attendu/observé, logs expurgés) |

Toutes les actions passent par les **vraies routes** de l'application (mêmes validations, mêmes limites).

## OpenRouter (optionnel)
Réservé aux bios/conversations/décisions contextuelles ; les actions simples restent en règles Python. Réglages par campagne : `model`, `fallback_model`, `max_tokens`, `budget_usd` (global), `daily_budget_usd`. Quand un plafond est atteint, la campagne passe **automatiquement en pause**. Sans clé ou budget épuisé : repli sur gabarits multilingues, sans appel réseau. Les réponses générées sont validées (longueur, pas de lien/numéro, pas de doublon) avant envoi. Le coût est journalisé sans aucun secret.

## Photos synthétiques
`simlab_assets/portraits/` contient 22 portraits réalistes générés par IA (Z-Image Turbo, Hugging Face). Pour 500 profils, elles sont déclinées en variantes ; **pour plus de diversité**, ajoutez des images dans ce dossier (ou `photo_dir` de la campagne) : elles sont reprises au prochain `generate`. Aucune photo de personne réelle. Pas de nudité.

## Nettoyage
`clean` supprime, **par identifiant de campagne** : comptes, médias, messages, transactions et toutes les lignes liées aux comptes `…@sim.afrodate.invalid` de cette campagne — jamais d'autres données. Aperçu obligatoire, confirmation exacte (`NETTOYER <id>`), entrée d'audit ; le rapport anonymisé (sans e-mail ni nom) est conservé dans la campagne.

## Montée en charge
```bash
# serveur de test (gunicorn) lancé avec le même environnement, puis :
python -m afrodate.simlab.loadtest --host http://127.0.0.1:8081 --tiers 10,50,100,250,500
```
Paliers 10/50/100/250/500 sessions ; arrêt automatique si erreurs > 5 %, p95 > 3 s ou CPU > 98 % ; mesure p50/p95/p99, débit, erreurs HTTP, CPU, RAM. `/simlab/session/<id>?key=…` (actif uniquement quand les garde-fous sont satisfaits) ouvre la session d'un personnage pour Locust ou Playwright. **Les chiffres d'un serveur de test ne représentent pas la capacité de production.**

## Ce que le lab ne teste pas (intégrations externes)
Paiements réels (Stripe, PayPal, Mobile Money), SMS, e-mails, traduction par IA, publications Facebook/Publiax, WhatsApp réel. Ils sont signalés « non testé » dans le rapport. L'état « expiré » des paiements n'existe pas dans l'application : signalé comme anomalie à investiguer.

## Plan de validation
1. 500 profils fictifs (cette phase) → 2. simulation 7 jours → 3. corrections + rejeu → 4. 100 bêta-testeurs humains → 5. 500 vrais utilisateurs → 6. lancement public. Seules les phases 1–3 sont couvertes par le lab ; les suivantes demandent de vraies personnes.
