# Déploiement
1. Pousser sur GitHub (auto-deploy selon votre hébergeur) ; variables : voir `.env.example` (SECRET_KEY obligatoire en HTTPS).
2. `flask --app afrodate init-db` puis `create-admin`.
3. Cron horaire : `flask --app afrodate jobs`. Sauvegarde : Admin → Système.
4. Brancher SMTP, SaaSPay (URL, chemin, gabarit JSON selon la doc officielle), webhook `/webhooks/saaspay`.
