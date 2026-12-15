# Rapport Simulation Lab — Phase 1 - 500 profils (campagne 1)

- État : terminée · seed 2026 · version du code `d5937f5`
- Profils : 500 · jours simulés : 7.0 · coût IA : 0 $
- Actions : 79532 · erreurs : 0 (0.00 %) · latence p50/p95/p99 : 68/119/149 ms

## Volumes

- likes : 5077
- matchs_emergents : 137
- messages : 23771
- cadeaux : 1160
- recharges_reussies : 363
- retraits : 0
- signalements : 196

## Scénarios exécutés

| Scénario | Résultat | Détail |
|---|---|---|
| Inscription et validations | passed | 5 cas invalides refusés (400), inscription valide créée, doublon refusé |
| Isolation synthétique ↔ réel | passed | mur étanche : découverte, profil, like et message bloqués dans les deux sens |
| Match émergent et blocage | passed | match émergent (like réciproque), message OK, blocage → messages et profil refusés |
| Plafond de messages sans réponse | passed | plafond de 3 messages sans réponse respecté pour des non-matchs |
| Unicode, emoji, très long, HTML | passed | Unicode/emoji/très long/HTML sans erreur 5xx (codes [200, 400]), HTML échappé |
| AfroCoins et cadeaux (promo non convertible) | passed | débit exact (10), crédits promo ⇒ 0 FCFA d'AfroCash, refus ⇒ remboursement intégral |
| Commission 25 000 → 2 500 / 22 500 | passed | 25 000 FCFA → commission 2 500, net 22 500 |
| Retraits AfroCash (refus, approbation) | passed | sans compte/non vérifié/sous minimum ⇒ refus ; 25 000 ⇒ 2 500 + 22 500 ; refus ⇒ restitution ; approbation ⇒ solde 0 (aucun virement réel) |
| Paiements : succès/échec/annulé/remboursé/rappels | anomaly | succès (1 seul crédit malgré 3 rappels), échec, annulation, remboursement : OK. Anomalie à investiguer : aucun état « expiré » pour les paiements abandonnés |
| WhatsApp sur consentement | passed | aucun débit ni numéro exposé avant accord ; cycle réel : pending → unlocked → unlocked |
| Badges et boosts | passed | badge payant refusé sans solde ; badge de vérification non vendable ; boost « boost_1h » débité exactement 20 |
| Communauté et modération | passed | publication saine publiée, publication à lien/arnaque mise en attente (pending) |
| Sécurité (CSRF, accès admin) | passed | CSRF exigé, /admin* interdit aux membres, portefeuille protégé |
| Publicité : exclusion des clics synthétiques | passed | les clics synthétiques (sim-…) sont exclus des statistiques publicitaires |
| Limitation de débit | passed | rafale de 160 signalements : limitation atteinte (429) après 20 requêtes, aucune erreur 5xx |
| Réconciliation comptable | passed | aucun solde négatif, 1 crédit max par paiement, commission+net=brut, promo jamais convertie |
| Intégrations externes | external | Non testé (intégrations externes) : paiements réels (Stripe/PayPal/MoMo/Orange), SMS, e-mails, traduction IA, publication Facebook/Publiax. Remplacés par le bac à sable / un collecteur local. |

## Anomalies

### #1 Anomalie à investiguer — paiement.expire (low)
- Attendu : un état « expiré » existe pour les paiements abandonnés
- Observé : settle() n'accepte que success/failed/cancelled/refunded ; un paiement abandonné reste « pending »
- Étapes : payments.settle(pid,'expired')
- Seed 0 · code `d5937f5` · 2026-12-15 20:16:21

### #2 Anomalie à investiguer — Paiements : succès/échec/annulé/remboursé/rappels (medium)
- Attendu : scénario réussi
- Observé : succès (1 seul crédit malgré 3 rappels), échec, annulation, remboursement : OK. Anomalie à investiguer : aucun état « expiré » pour les paiements abandonnés
- Étapes : scénario « Paiements : succès/échec/annulé/remboursé/rappels »
- Seed 0 · code `d5937f5` · 2026-12-15 20:16:21

### #3 Intégration externe non testée — Intégrations externes (info)
- Attendu : -
- Observé : Non testé (intégrations externes) : paiements réels (Stripe/PayPal/MoMo/Orange), SMS, e-mails, traduction IA, publication Facebook/Publiax. Remplacés par le bac à sable / un collecteur local.
- Étapes : -
- Seed 0 · code `d5937f5` · 2026-12-15 20:16:22

