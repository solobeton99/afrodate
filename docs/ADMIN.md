# Guide admin
- `/admin/` tableau de bord · `/admin/m/<module>` CRUD (pays, devises, packs, cadeaux, badges, boosts, IA, campagnes, blog, SEO, pages, modèles, codes promo, groupes, modules ON/OFF).
- Réglages `/admin/settings` : clés chiffrées (SaaSPay, OpenRouter, Publiax), commissions, seuils. Passage en production des paiements : saisir ACTIVER.
- Retraits : activer `feature.withdrawals` ET `finance_enabled` du pays ; approbation exige identité + compte Mobile Money vérifiés.
- Clés API/MCP : `/admin/apikeys` (scopes read, write, conversion, admin:write). Actions sensibles MCP : `confirm=true`.
