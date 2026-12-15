# Déploiement
1. Pousser sur GitHub (auto-deploy selon votre hébergeur) ; variables : voir `.env.example` (SECRET_KEY obligatoire en HTTPS).
2. `flask --app afrodate init-db` puis `create-admin`.
3. Cron horaire : `flask --app afrodate jobs`. Sauvegarde : Admin → Système.
4. Brancher SMTP, SaaSPay (URL, chemin, gabarit JSON selon la doc officielle), webhook `/webhooks/saaspay`.

## MySQL / MariaDB (cPanel) — recommandé en production
1. cPanel → « MySQL Databases » : base + utilisateur avec tous les privilèges (ex. `sonevisa_afrodate`).
2. « Setup Python App » (Python 3.10+) : racine = ce dépôt, fichier WSGI `passenger_wsgi.py`, puis dans le terminal du virtualenv : `pip install -r requirements.txt`.
3. Variables d'environnement (interface cPanel) **ou** fichier `.env` à la racine (jamais commité ; voir `.env.example`) : `SECRET_KEY`, `BASE_URL`, `MYSQL_HOST` (`localhost`), `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, `OTP_ECHO=0`.
4. `flask --app afrodate init-db` (crée les tables et les données de référence), `flask --app afrodate db-check` (doit afficher « MySQL/MariaDB »), puis `flask --app afrodate create-admin email 'MotDePasse'`.
5. Redémarrer l'application, cron `flask --app afrodate jobs` toutes les heures.
Sauvegarde (Admin → Système) : fichier `.sql` restaurable avec `mysql base < fichier.sql`. Migration depuis SQLite : repartir d'une base vide (les données de démonstration ne sont pas à reprendre).
Sans variables `MYSQL_*`/`DATABASE_URL`, l'application utilise SQLite (développement). Tests sur MySQL : `TEST_MYSQL=1 MYSQL_DATABASE=… MYSQL_USER=… MYSQL_PASSWORD=… python -m pytest tests -q` (attention : la base est vidée).
