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

## Ajouts du lot 2
Forums, sondages, salons de discussion (liens et demandes d'argent refusés, mode lent), lives (intégration YouTube/Twitch/Facebook, validation par l'équipe), speed dating virtuel (manches par horloge, match si intérêt réciproque), témoignages modérés, abonnements (suivre / fil « Abonnements »), billetterie d'événements (billets, QR, contrôle d'entrée, invitations, événements sur invitation), vérification photo par selfie en direct (caméra, empreinte perceptuelle, validation automatique seulement si un prestataire la confirme), demandes de conversation (accepter/refuser), options premium réellement appliquées (cadres, thèmes, animations, couleur de profil, publications mises en avant), cartes romantiques et cadeaux personnalisés, vidéo de présentation (upload MP4/WebM), vue grille/liste, newsletter admin (opt-in), filtres admin de vérification, export CSV analytics, sauvegarde quotidienne automatique + alerte d'erreurs, SEO (JSON-LD, canonical, Open Graph), adaptateurs SMS (Twilio / HTTP) et web-push VAPID (`pywebpush` optionnel), interface traduite à 100 % en fr, en, pt, pt-BR (hérite de pt), es, ar, sw.

Appels audio/vidéo : volontairement non codés (décision du client : le contact se poursuit sur WhatsApp, avec consentement).

## Variables d'environnement optionnelles
`SMS_PROVIDER` (`log` | `twilio` | `http`), `TWILIO_SID`/`TWILIO_TOKEN`/`TWILIO_FROM`, `SMS_HTTP_URL`/`SMS_HTTP_KEY`, `VAPID_PRIVATE_KEY` (+ `pip install -r requirements-optional.txt`), réglages admin `faceverify.url`/`faceverify.key` (service de comparaison faciale externe), `backup.auto`, `alert.errors_per_hour`. OpenCV (`opencv-python-headless`) est facultatif : sans lui, la détection de visage est ignorée et tout passe en modération humaine.

## Limites connues
Messagerie et chats en direct par interrogation périodique (pas de WebSocket) · pas d'appels audio/vidéo (WhatsApp) · SMS, push et reconnaissance faciale nécessitent des prestataires et des clés (adaptateurs fournis, non testés en réel) · OAuth, OpenRouter, SaaSPay (réel), Publiax non testés sans clés · textes légaux = brouillons à valider par un juriste · taux de change indicatifs · détection multi-comptes limitée à l'empreinte d'inscription · le portugais brésilien réutilise le portugais (pas de relecture native) · les traductions sont à faire relire par des locuteurs natifs avant la mise en production.
