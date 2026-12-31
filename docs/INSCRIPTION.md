# Inscription optimisée — rapport technique (31/12/2026)

## Problèmes trouvés et corrections
| Problème | Correction |
|---|---|
| Les 79 vues de `/offline` : le service worker téléchargeait cette page à son installation et le site la comptait comme une visite | Page exclue des visites ; seules les vraies coupures sont comptées (`offline_page_view`) |
| La copie de `/offline` gardée dans le téléphone pouvait contenir le nom, la photo et un jeton du membre | Page neutre, sans session ni jeton |
| Cache-first permanent sur `/static` : fichiers sans version jamais actualisés | Cache lié au contenu des fichiers, ancien cache supprimé à chaque version |
| Version des fichiers = heure de démarrage de chaque processus : tout était retéléchargé sans raison | Empreinte du contenu |
| 3 inscriptions/jour par « IP + navigateur » : les abonnés d'un même opérateur mobile partagent l'IP et souvent le même identifiant Chrome | Limite par appareil (cookie) ; plafond horaire large par IP (`reg.max_per_ip_hour`) |
| Jeton CSRF perdu à la fermeture de l'appli Facebook → page « 400 CSRF » | Session durable, formulaire réaffiché avec les réponses |
| Google refuse sa connexion dans les navigateurs intégrés | E-mail d'abord, « Ouvrir dans Chrome », blocage expliqué |
| Campagne perdue entre l'accueil et le formulaire (inscriptions en « direct ») | Provenance conservée jusqu'au compte créé et au profil |
| Calendrier Android pénible pour une date de naissance | Trois listes jour / mois / année |
| Accord newsletter et réseaux sociaux inclus d'office dans les CGU | Cases séparées, facultatives, non cochées, datées (`consents`), retirables ; CGU alignées |
| Photos de plus de 8 Mo refusées sans message | Réduction dans le téléphone, message clair |
| Accueil : aucun filtre contre les comptes de simulation | Vrais membres consentants seulement ; coordonnées retirées des textes publics |

## Mise en ligne
1. Sauvegarde : Admin › Système (base) + noter le commit en place (`git rev-parse HEAD`).
2. `git pull origin main && touch tmp/restart.txt`. Les tables (`funnel_events`, `consents`, `capi_queue`) et colonnes (`users.reg_vid`, `users.onboarded_at`) se créent seules au premier affichage.
3. Vérifier `/`, `/register`, `/sw.js`, `/admin/funnel`.
4. Cron `flask --app afrodate jobs` : envoie aussi la file Meta. Meta refuse un évènement de plus de 7 jours.

## Retour arrière
`git reset --hard <ancien commit> && touch tmp/restart.txt`. L'ancien code fonctionne sur la base mise à jour (testé) : aucune colonne n'est supprimée ni modifiée.

## Tableau des conversions
`/admin/funnel` ou outil MCP `conversion_funnel`. Visiteurs uniques par étape ; filtres dates, pays, appareil, navigateur, source, support, campagne ; export CSV. Aucune donnée saisie ni adresse IP. Les données commencent à la mise en ligne.

## Publicités Facebook
Admin › Intégrations › Publicités Facebook : identifiant du Pixel et jeton de l'API Conversions. Rien ne part sans l'accord du visiteur. Aucun budget n'est lu ni modifié.

## Limites
Essais faits sous Chrome avec les identifiants de Facebook et d'Android, pas dans les vraies applications Facebook/Instagram, ni sur Samsung Internet ou Safari iPhone. Connexion Google et envoi réel à Meta non testés (services externes).
Le lien `intent://` vers Chrome peut être ignoré par certaines versions de l'appli Facebook : le bouton « Copier le lien » reste disponible.
