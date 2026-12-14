# AfroDate

Plateforme de rencontres africaines et diaspora — inscription, recherche et messagerie **gratuites** ; extras facultatifs (AfroCoins, cadeaux, badges, boosts). Flask 3 + SQLite. Édité par NexaServe Ltd.

## Démarrage
```bash
pip install -r requirements.txt
cp .env.example .env          # définir SECRET_KEY, BASE_URL…
flask --app afrodate init-db
flask --app afrodate create-admin admin@exemple.com 'MotDePasseSolide'
flask --app afrodate run
pytest -q                     # 45 tests
```
Déploiement cPanel/Passenger : `passenger_wsgi.py` fourni. Tâches planifiées (cron, toutes les heures) : `flask --app afrodate jobs`.
Aucun déploiement production ni paiement réel n'est activé par défaut (`payments.mode=sandbox`, retraits désactivés).

## Modules
Auth (e-mail/téléphone, OTP, Google/Facebook, 2FA TOTP, sessions) · profils + 3 niveaux de vérification (documents chiffrés, consultation journalisée) · recherche, swipe, matchs, favoris · messagerie (texte, vocal, photo, vidéo, stickers, GIF, réactions, traduction IA, anti-arnaque) · AfroCoins (grand livre idempotent), cadeaux, AfroCash, badges, boosts, WhatsApp consenti · SaaSPay (adaptateur configurable, webhooks HMAC) · Afroly (campagnes, UTM, conversions) · communauté, événements, quiz · IA OpenRouter · admin complet (CRUD, modération, finance, analytics, audit, sauvegardes) · API REST + MCP (`/api/docs`) · 7 langues dont arabe RTL · SEO (sitemap, hreflang, pages pays) · PWA.

## Limites connues
Appels audio/vidéo, forums, lives non implémentés · push/SMS/reconnaissance faciale nécessitent des prestataires · OAuth, OpenRouter, SaaSPay, Publiax non testés sans clés · traductions complètes pour fr/en seulement (les autres langues couvrent les textes principaux) · textes légaux = brouillons à valider · taux de change indicatifs.
