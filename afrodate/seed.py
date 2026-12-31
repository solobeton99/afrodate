"""Données de référence (idempotent). AUCUN faux utilisateur ni faux chiffre ici."""
from .db import ex, q1, now, set_setting

COUNTRIES = [  # code, nom, slug, devise, indicatif, diaspora
    ("CM", "Cameroun", "cameroun", "XAF", "+237", 0), ("SN", "Sénégal", "senegal", "XOF", "+221", 0),
    ("CI", "Côte d'Ivoire", "cote-d-ivoire", "XOF", "+225", 0), ("NG", "Nigeria", "nigeria", "NGN", "+234", 0),
    ("GH", "Ghana", "ghana", "GHS", "+233", 0), ("KE", "Kenya", "kenya", "KES", "+254", 0),
    ("MA", "Maroc", "maroc", "MAD", "+212", 0), ("CD", "RDC", "rdc", "CDF", "+243", 0),
    ("ZA", "Afrique du Sud", "afrique-du-sud", "ZAR", "+27", 0), ("GA", "Gabon", "gabon", "XAF", "+241", 0),
    ("CG", "Congo", "congo", "XAF", "+242", 0), ("BJ", "Bénin", "benin", "XOF", "+229", 0),
    ("BF", "Burkina Faso", "burkina-faso", "XOF", "+226", 0), ("ML", "Mali", "mali", "XOF", "+223", 0),
    ("TG", "Togo", "togo", "XOF", "+228", 0), ("GN", "Guinée", "guinee", "GNF", "+224", 0),
    ("TN", "Tunisie", "tunisie", "TND", "+216", 0), ("DZ", "Algérie", "algerie", "DZD", "+213", 0),
    ("EG", "Égypte", "egypte", "EGP", "+20", 0), ("ET", "Éthiopie", "ethiopie", "ETB", "+251", 0),
    ("TZ", "Tanzanie", "tanzanie", "TZS", "+255", 0), ("UG", "Ouganda", "ouganda", "UGX", "+256", 0),
    ("RW", "Rwanda", "rwanda", "RWF", "+250", 0), ("MG", "Madagascar", "madagascar", "MGA", "+261", 0),
    ("FR", "France", "france", "EUR", "+33", 1), ("GB", "Royaume-Uni", "royaume-uni", "GBP", "+44", 1),
    ("BE", "Belgique", "belgique", "EUR", "+32", 1), ("US", "États-Unis", "etats-unis", "USD", "+1", 1),
    ("CA", "Canada", "canada", "CAD", "+1", 1), ("DE", "Allemagne", "allemagne", "EUR", "+49", 1),
    ("PT", "Portugal", "portugal", "EUR", "+351", 1), ("ES", "Espagne", "espagne", "EUR", "+34", 1),
    ("IT", "Italie", "italie", "EUR", "+39", 1), ("CH", "Suisse", "suisse", "CHF", "+41", 1),
    ("BR", "Brésil", "bresil", "BRL", "+55", 1), ("AO", "Angola", "angola", "AOA", "+244", 0),
    ("MZ", "Mozambique", "mozambique", "MZN", "+258", 0),
    # Diaspora et marchés internationaux (devise d'affichage USD/EUR : à ajuster dans Admin > Devises)
    ("JM", "Jamaïque", "jamaique", "USD", "+1876", 1), ("HT", "Haïti", "haiti", "USD", "+509", 1),
    ("MQ", "Martinique", "martinique", "EUR", "+596", 1), ("GP", "Guadeloupe", "guadeloupe", "EUR", "+590", 1),
    ("DO", "République dominicaine", "republique-dominicaine", "USD", "+1809", 1), ("TT", "Trinité-et-Tobago", "trinite-et-tobago", "USD", "+1868", 1),
    ("CO", "Colombie", "colombie", "USD", "+57", 1), ("EC", "Équateur", "equateur", "USD", "+593", 1), ("VE", "Venezuela", "venezuela", "USD", "+58", 1),
    ("NL", "Pays-Bas", "pays-bas", "EUR", "+31", 1), ("AU", "Australie", "australie", "USD", "+61", 1),
    ("AE", "Émirats arabes unis", "emirats-arabes-unis", "USD", "+971", 1), ("QA", "Qatar", "qatar", "USD", "+974", 1),
]
# Taux INDICATIFS (1 XAF = n unités) — à mettre à jour depuis Admin > Devises.
CURRENCIES = [("XAF", "FCFA", 1, 0), ("XOF", "FCFA", 1, 0), ("EUR", "€", 0.00152, 2), ("USD", "$", 0.0017, 2), ("GBP", "£", 0.0013, 2),
              ("CAD", "CA$", 0.0023, 2), ("CHF", "CHF", 0.0014, 2), ("NGN", "₦", 2.4, 0), ("GHS", "GH₵", 0.02, 2), ("KES", "KSh", 0.22, 0),
              ("MAD", "MAD", 0.0165, 2), ("CDF", "FC", 4.7, 0), ("ZAR", "R", 0.031, 2), ("GNF", "FG", 14, 0), ("TND", "DT", 0.0052, 2),
              ("DZD", "DA", 0.22, 0), ("EGP", "E£", 0.083, 2), ("ETB", "Br", 0.23, 0), ("TZS", "TSh", 4.3, 0), ("UGX", "USh", 6.3, 0),
              ("RWF", "FRw", 2.4, 0), ("MGA", "Ar", 7.7, 0), ("BRL", "R$", 0.0097, 2), ("AOA", "Kz", 1.5, 0), ("MZN", "MT", 0.11, 2)]
PACKS = [(100, 500), (200, 1000), (450, 2000), (1200, 5000), (2500, 10000), (5500, 20000)]
GIFTS = [("rose", "Rose", "🌹", 10), ("heart", "Cœur", "❤️", 20), ("kiss", "Bisou", "💋", 25), ("teddy", "Nounours", "🧸", 50),
         ("chocolates", "Chocolats", "🍫", 50), ("bouquet", "Bouquet de fleurs", "💐", 100), ("perfume", "Parfum", "🧴", 150),
         ("cake", "Gâteau d'anniversaire", "🎂", 150), ("dinner", "Dîner romantique", "🍽️", 200), ("champagne", "Champagne virtuel", "🍾", 250),
         ("crown", "Couronne", "👑", 300), ("ring", "Bague", "💍", 500), ("diamond", "Diamant", "💎", 1000), ("car", "Voiture virtuelle", "🚗", 1500),
         ("trip", "Voyage romantique virtuel", "✈️", 2000), ("yacht", "Yacht virtuel", "🛥️", 3000), ("palace", "Palais royal virtuel", "🏰", 5000)]
SEASONAL = [("valentine", "Cœur de Saint-Valentin", "💘", 40, "saint-valentin"), ("xmas", "Sapin de Noël", "🎄", 40, "noel"), ("newyear", "Feux d'artifice", "🎆", 40, "nouvel-an"),
            ("birthday", "Ballons d'anniversaire", "🎈", 30, "anniversaire"), ("wedding", "Alliances de mariage", "💒", 120, "mariage"),
            ("flag", "Drapeau de fête nationale", "🏳️", 30, "fete-nationale"), ("special", "Étoile spéciale", "🌟", 60, "evenement")]
BADGES = [  # code, categorie, nom, icône, couleur, prix_xaf, durée, seuil
    ("silver", "premium", "Silver", "🥈", "#9aa0a6", 500, 30, 0), ("gold", "premium", "Gold", "🥇", "#d4a017", 1000, 30, 0),
    ("vip", "premium", "VIP", "👑", "#8e24aa", 2500, 30, 0), ("diamond_vip", "premium", "Diamond VIP", "💎", "#00acc1", 5000, 30, 0),
    ("g_romantic", "generosity", "Romantique", "🌹", "#e91e63", 0, 0, 500), ("g_generous", "generosity", "Généreux", "🎁", "#ff7043", 0, 0, 2500),
    ("g_silver", "generosity", "Silver Giver", "🥈", "#9aa0a6", 0, 0, 5000), ("g_gold", "generosity", "Gold Giver", "🥇", "#d4a017", 0, 0, 10000),
    ("g_diamond", "generosity", "Diamond Giver", "💎", "#00acc1", 0, 0, 25000), ("g_royal", "generosity", "Royal Giver", "👑", "#6a1b9a", 0, 0, 50000),
    ("g_legend", "generosity", "Legend", "🏆", "#c2185b", 0, 0, 100000),
    ("new_member", "auto", "Nouveau membre", "🌱", "#43a047", 0, 0, 0), ("founder", "auto", "Membre fondateur", "🏛️", "#6d4c41", 0, 0, 0),
    ("loyal", "auto", "Membre fidèle", "🤝", "#1e88e5", 0, 0, 0), ("birthday", "auto", "Anniversaire", "🎂", "#f06292", 0, 0, 0),
    ("profile_complete", "auto", "Profil complet", "✅", "#00897b", 0, 0, 0), ("diaspora", "auto", "Diaspora déclarée", "🌍", "#3949ab", 0, 0, 0),
    ("serious", "auto", "Recherche relation sérieuse", "💞", "#d81b60", 0, 0, 0), ("marriage", "auto", "Recherche mariage", "💍", "#ad1457", 0, 0, 0),
    ("ambassador", "auto", "Ambassadeur AfroDate", "📣", "#ef6c00", 0, 0, 0),
    ("phone_verified", "verification", "Téléphone vérifié", "📱", "#2e7d32", 0, 0, 0), ("photo_verified", "verification", "Photo vérifiée", "✔️", "#1976d2", 0, 0, 0),
    ("identity_verified", "verification", "Identité vérifiée", "🛡️", "#0d47a1", 0, 0, 0),
]
BOOSTS = [("boost_1h", "Boost 1 heure", 20, 1, "global", "boost"), ("boost_24h", "Boost 24 heures", 100, 24, "global", "boost"),
          ("boost_7d", "Boost 7 jours", 500, 168, "global", "boost"), ("city_24h", "Mise en avant dans ma ville (24 h)", 150, 24, "city", "boost"),
          ("country_24h", "Mise en avant dans mon pays (24 h)", 300, 24, "country", "boost"), ("diaspora_24h", "Mise en avant diaspora (24 h)", 300, 24, "diaspora", "boost"),
          ("superlike", "Super Like", 20, 0, "", "superlike"), ("frame_gold", "Cadre photo doré (30 j)", 80, 720, "", "frame"),
          ("theme_rose", "Thème de profil Rose Royal (30 j)", 60, 720, "", "theme"), ("featured_post", "Publication mise en avant (24 h)", 100, 24, "", "post"),
          ("frame_rose", "Cadre photo rose (30 j)", 60, 720, "", "frame"), ("frame_diamond", "Cadre photo diamant (30 j)", 150, 720, "", "frame"),
          ("theme_night", "Thème de profil Nuit étoilée (30 j)", 60, 720, "", "theme"), ("theme_gold", "Thème de profil Or africain (30 j)", 80, 720, "", "theme"),
          ("anim_hearts", "Animation de profil : cœurs (30 j)", 70, 720, "", "animation"), ("anim_glow", "Animation de profil : halo lumineux (30 j)", 70, 720, "", "animation"),
          ("color_custom", "Couleur de profil personnalisée (30 j)", 40, 720, "", "color"),
          ("card_romantic", "Carte romantique (envoi)", 30, 0, "", "card"), ("gift_custom", "Cadeau personnalisé (envoi)", 150, 0, "", "card")]

COUNTRY_SEO = {
 "monde": ("Black dating worldwide", "Meet Black and African-descent singles worldwide. Free to join, free to search, free to chat.", "AfroDate connects Black singles across Africa, the Americas, Europe and the Caribbean. Joining, searching and messaging are free. Choose your country and city, then meet people who share your culture, your values and your language."),
 "etats-unis": ("Black dating in the USA", "Free Black dating site for African American, African and Caribbean singles in the United States. Meet Black singles near you.", "Looking for Black love in the USA? Meet African American, African and Caribbean singles in New York, Atlanta, Houston, Chicago and beyond. Free to join, free to search, free messaging."),
 "royaume-uni": ("Black dating in the UK", "Black dating UK: meet Black singles in London, Manchester, Birmingham and across the United Kingdom. Free messaging.", "Black singles in London, Manchester, Birmingham or Leeds: create your free profile and meet African, Caribbean and Black British members near you."),
 "canada": ("Black singles in Canada", "Meet Black singles in Toronto, Montréal, Ottawa and across Canada. Free to join and to chat.", "From Toronto to Montréal, Ottawa to Calgary, meet Black and African-descent singles in Canada. Joining and messaging are free."),
 "bresil": ("Namoro negro gratuito no Brasil", "Aplicativo de namoro negro: conheça pessoas negras e afrodescendentes em todo o Brasil. Cadastro, busca e mensagens grátis.", "Em São Paulo, Rio de Janeiro, Salvador ou Belo Horizonte: encontre o amor negro. Crie seu perfil grátis e converse com pessoas afrodescendentes do Brasil e do mundo."),
 "colombie": ("Citas afrodescendientes en Colombia", "Conoce a personas afrodescendientes en Colombia: Cali, Cartagena, Medellín y Bogotá. Registro y mensajes gratis.", "Si buscas el amor afro, conoce a solteros afrocolombianos y de toda la diáspora en Cali, Cartagena, Quibdó, Medellín o Bogotá. Es gratis registrarse, buscar y escribir."),
 "jamaique": ("Jamaican singles", "Meet Jamaican and Caribbean singles in Kingston, Montego Bay and around the world. Free messaging.", "Kingston, Montego Bay, Spanish Town or the Jamaican diaspora in London, Toronto and New York: meet Jamaican and Caribbean singles for free."),
 "caraibes": ("Caribbean dating", "Caribbean dating without borders: Jamaica, Haiti, Martinique, Guadeloupe, Dominican Republic, Trinidad. Free to join.", "Meet Caribbean singles from Jamaica, Haiti, Martinique, Guadeloupe, the Dominican Republic and Trinidad, at home or abroad. Joining and messaging are free."),
 "france": ("Site de rencontre afro gratuit en France", "Rencontres afro et afrodescendantes en France : Paris, Lyon, Marseille, Lille. Inscription et messagerie gratuites.", "Paris, Lyon, Marseille, Lille, Bordeaux : rencontrez des célibataires africains, antillais et afrodescendants en France. Inscription, recherche et messagerie gratuites."),
 "cameroun": ("Rencontres au Cameroun", "Rencontrez des célibataires à Douala, Yaoundé et partout au Cameroun, gratuitement.", "Que vous soyez à Douala, Yaoundé, Bafoussam ou Garoua, AfroDate vous permet de discuter gratuitement avec des célibataires camerounais et de la diaspora."),
 "senegal": ("Rencontres au Sénégal", "Rencontres sérieuses au Sénégal : Dakar, Thiès, Saint-Louis. Messagerie gratuite.", "Dakar, Thiès, Saint-Louis ou Ziguinchor : découvrez des profils sénégalais vérifiés et échangez sans limite."),
 "cote-d-ivoire": ("Rencontres en Côte d'Ivoire", "Célibataires ivoiriens à Abidjan, Bouaké, Yamoussoukro. Inscription gratuite.", "Abidjan, Yamoussoukro, Bouaké ou San-Pédro : créez votre profil et rencontrez des célibataires ivoiriens près de chez vous."),
 "nigeria": ("Dating in Nigeria", "Meet Nigerian singles in Lagos, Abuja and beyond. Free to join, free to chat.", "From Lagos to Abuja, Port Harcourt and Kano, connect with Nigerian singles and the Nigerian diaspora for free."),
 "ghana": ("Dating in Ghana", "Meet Ghanaian singles in Accra, Kumasi and beyond. Free messaging.", "Accra, Kumasi, Takoradi: meet Ghanaian singles and members of the Ghanaian diaspora, free to chat."),
 "kenya": ("Dating in Kenya", "Meet Kenyan singles in Nairobi, Mombasa and Kisumu. Free messaging.", "Nairobi, Mombasa or Kisumu: find Kenyan singles looking for friendship or a serious relationship."),
 "maroc": ("Rencontres au Maroc", "Célibataires marocains à Casablanca, Rabat, Marrakech. Inscription gratuite.", "Casablanca, Rabat, Marrakech ou Tanger : rencontrez des célibataires marocains et de la diaspora marocaine."),
 "rdc": ("Rencontres en RDC", "Célibataires congolais à Kinshasa, Lubumbashi, Goma. Messagerie gratuite.", "Kinshasa, Lubumbashi, Goma ou Kisangani : rencontrez des célibataires congolais et de la diaspora congolaise."),
 "afrique-du-sud": ("Dating in South Africa", "Meet African singles in Johannesburg, Cape Town and Durban.", "Johannesburg, Cape Town, Durban or Pretoria: meet African singles living in South Africa."),
 "diaspora": ("Rencontres dans la diaspora africaine", "Célibataires africains en Europe, Amérique du Nord et ailleurs. Gratuit.", "Vous vivez loin du continent ? Retrouvez des célibataires qui partagent vos racines, votre culture et vos langues."),
 "londres": ("Rencontres africaines à Londres", "Célibataires africains à Londres : soirées, événements et rencontres.", "Londres compte l'une des plus grandes communautés africaines d'Europe. Rencontrez des célibataires près de chez vous et participez aux événements."),
 "paris": ("Rencontres africaines à Paris", "Célibataires africains à Paris et en Île-de-France.", "Paris et sa région : rencontrez des célibataires africains et afro-descendants, discutez gratuitement et organisez des sorties."),
 "bruxelles": ("Rencontres africaines à Bruxelles", "Célibataires africains à Bruxelles et en Belgique.", "Matongé et au-delà : trouvez des célibataires africains à Bruxelles, Liège ou Anvers."),
}

PAGES = {
 "about": ("À propos d'AfroDate", "AfroDate est une plateforme de rencontres gratuite pour les célibataires africains et la diaspora. Inscription, recherche, messagerie et vérification des profils sont gratuits. Les extras (cadeaux virtuels, badges, boosts) sont facultatifs. Édité par NexaServe Ltd."),
 "how": ("Comment ça marche", "1. Créez votre profil gratuitement. 2. Parcourez les profils, likez, trouvez vos matchs. 3. Discutez sans limite. Les options payantes sont facultatives et décrites sur la page Cadeaux et crédits."),
 "safety": ("Centre de sécurité", "Vérifiez toujours un profil avant de partager vos informations. Ne versez jamais d'argent à quelqu'un que vous n'avez pas rencontré. Un badge de vérification n'est pas une garantie absolue de sécurité ou d'honnêteté. Signalez et bloquez en un clic. Rencontrez-vous dans un lieu public et prévenez un proche."),
 "help": ("Centre d'aide", "Consultez la FAQ, le centre de sécurité ou contactez le support depuis la page Assistance de votre compte."),
 "terms": ("Conditions générales d'utilisation", "Document de travail à faire valider juridiquement avant la mise en production.\n\n1. Réservé aux personnes de 18 ans et plus.\n2. Un seul compte par personne ; les informations doivent être exactes.\n3. Sont interdits : comptes de mineurs, exploitation sexuelle, services sexuels commerciaux, escroqueries sentimentales, chantage, usurpation d'identité, publication de données privées sans consentement, faux comptes présentés comme de vrais célibataires.\n4. La messagerie texte est gratuite. Les options payantes sont facultatives et ne donnent aucun droit à une relation, une réponse ou une rencontre.\n5. AfroDate peut suspendre un compte en cas de violation, avec possibilité d'appel.\n6. Actualités et offres : si vous l'avez accepté (case facultative à l'inscription ou dans vos paramètres), vous recevez de temps en temps, par e-mail et dans l'application, les actualités, conseils et offres d'AfroDate. Chaque message contient un lien pour vous désinscrire en un clic, et vous pouvez aussi le faire dans vos paramètres. Les messages liés à votre compte (sécurité, messages reçus) restent envoyés.\n7. Mise en avant : uniquement si vous l'avez accepté (case facultative), votre profil (prénom, âge, ville, photo principale) peut être présenté sur l'accueil et les réseaux sociaux d'AfroDate pour promouvoir le service. Aucun numéro de téléphone ni e-mail n'est jamais publié. Vous pouvez demander le retrait à tout moment depuis vos paramètres ou en nous écrivant."),
 "privacy": ("Politique de confidentialité", "Document de travail à faire valider juridiquement.\n\nDonnées collectées : compte, profil, messages, journaux techniques. Les documents d'identité et selfies sont chiffrés au repos, accessibles uniquement aux personnes habilitées, consultations journalisées, et supprimés après la décision de vérification. Aucun numéro WhatsApp n'est affiché sans votre accord. Les données de rencontre ne sont jamais transmises à Afroly ni aux annonceurs. Vous pouvez télécharger ou supprimer vos données depuis Paramètres."),
 "cookies": ("Politique de cookies", "AfroDate utilise des cookies de session (indispensables), de préférence de langue/thème et une mesure d'audience anonyme. Un cookie publicitaire de Meta (Facebook, Instagram) n'est déposé que si vous l'acceptez ; il sert à mesurer nos publicités et vous pouvez changer d'avis en bas de page. Le site fonctionne de la même façon si vous refusez."),
 "rules": ("Règles de la communauté", "Respect, honnêteté, consentement. Aucune demande d'argent, aucun contenu sexuel non consenti, aucun harcèlement. Les contenus publics sont modérés."),
 "refund": ("Politique de remboursement", "Document de travail. Les recharges d'AfroCoins non utilisées peuvent être remboursées sur demande selon les conditions du prestataire de paiement. Les AfroCoins dépensés ne sont pas remboursables, sauf erreur technique avérée."),
 "credits": ("Politique des crédits et cadeaux", "Les AfroCoins sont une monnaie virtuelle interne. Les cadeaux virtuels ne sont pas des objets physiques livrés. Les AfroCoins promotionnels ne sont jamais convertibles en argent. Le paiement n'accorde aucun droit à une relation, à une réponse ou à une rencontre."),
 "withdrawals": ("Politique des retraits", "Document de travail soumis à validation réglementaire. Les retraits d'AfroCash exigent une identité vérifiée et un compte Mobile Money vérifié. Une commission de 10 % est prélevée sur chaque retrait ; les frais éventuels du prestataire sont affichés séparément. Les retraits peuvent être désactivés par pays."),
 "legal": ("Mentions légales", "Éditeur : NexaServe Ltd, société enregistrée au Royaume-Uni (n° 16706560), 66 Bastable Avenue, IG11 0LF, Londres. Site : nexaserve.io. Hébergeur, directeur de la publication et contact : à compléter par l'éditeur avant la mise en production."),
 "contact": ("Contact", "Pour nous écrire : utilisez la page Assistance de votre compte, ou l'adresse e-mail officielle indiquée dans les mentions légales. Les coordonnées légales sont renseignées par l'administration."),
 "data": ("Protection des données et consentement", "Document de travail à faire valider juridiquement.\n\nAfroDate traite vos données pour fournir le service de rencontres (profil, messages, vérifications), sur la base de votre consentement et de l'exécution du contrat. Vous pouvez à tout moment : consulter, télécharger (Paramètres > Télécharger mes données), rectifier, restreindre la visibilité de vos données, retirer votre consentement ou supprimer votre compte. Les données privées (numéro WhatsApp, album privé, documents) ne sont jamais publiées sans votre accord. Aucune donnée de rencontre ni conversation n'est transmise à Afroly ou à des annonceurs."),
 "biometrics": ("Données biométriques et vérification du visage", "Document de travail à faire valider juridiquement.\n\nLa vérification de photo et d'identité est facultative et gratuite. Votre selfie et votre document sont chiffrés, accessibles uniquement à un modérateur habilité (chaque consultation est journalisée) ou à un service de vérification que vous avez accepté, et supprimés après examen dans le délai de conservation configuré. Un profil vérifié n'est pas une garantie absolue de sécurité ou d'honnêteté. Une alternative manuelle est toujours proposée."),
 "vulnerable": ("Protection des adultes vulnérables", "Document de travail.\n\nAfroDate est réservé aux adultes. Nous protégeons les personnes vulnérables contre l'exploitation : détection des demandes d'argent suspectes, signalement immédiat, blocage, et examen humain des cas sensibles. Si vous pensez qu'une personne est en danger ou victime d'escroquerie, signalez le profil depuis la conversation et contactez les autorités locales."),
 "age": ("Vérification de l'âge", "Les comptes de mineurs sont interdits. L'âge est déclaré à l'inscription (18 ans minimum) et fait l'objet de contrôles proportionnés au risque : signalements, vérification de l'identité obligatoire avant toute fonction financière sensible. Tout compte mineur détecté est suspendu."),
 "antifraud": ("Lutte contre la fraude et les escroqueries", "Aucune demande d'argent n'est autorisée entre membres. Nous surveillons les signaux d'escroquerie sentimentale, les comptes multiples, les transferts circulaires de cadeaux et les retraits suspects. Les retraits sont soumis à une identité vérifiée, un compte Mobile Money vérifié, un délai de disponibilité et une analyse antifraude, avec validation humaine possible."),
 "tax": ("Obligations financières et fiscales", "Document de travail à faire valider avec un conseil comptable et juridique pays par pays.\n\nLe traitement comptable des recharges, cadeaux monétisables, commissions et retraits dépend de chaque pays. Les fonctionnalités financières peuvent être désactivées par pays. Les utilisateurs restent responsables de leurs obligations fiscales sur d'éventuels gains."),
 "providers": ("Conditions des prestataires de paiement", "Les paiements Mobile Money sont traités par des prestataires tiers (par exemple SaaSPay) selon leurs propres conditions. L'intégration technique d'un paiement ne constitue pas une validation réglementaire : les paiements réels ne sont activés qu'après accord explicite du prestataire sur les rencontres, les cadeaux virtuels monétisables et les retraits."),
 "delete": ("Suppression du compte", "Vous pouvez supprimer votre compte à tout moment depuis Paramètres > Supprimer mon compte. Vos données personnelles sont effacées ou anonymisées, sauf obligations légales de conservation (transactions)."),
}

AFROLY_CAMPAIGNS = [
 ("Boutique gratuite", "Créez votre boutique gratuitement sur Afroly.org", "Lancez votre boutique en ligne en quelques minutes.", "boutique-gratuite"),
 ("Produits numériques", "Vendez des produits numériques", "E-books, formations, modèles : vendez en ligne depuis l'Afrique.", "produits-numeriques"),
 ("Produits prêts à vendre", "Découvrez les produits prêts à vendre", "Des produits clés en main pour démarrer votre activité.", "prets-a-vendre"),
 ("Mobile Money", "Recevez vos paiements par Mobile Money", "Encaissez par Orange Money et MTN MoMo.", "mobile-money"),
 ("Liens de paiement", "Créez vos liens de paiement", "Un lien, un paiement. Simple et rapide.", "liens-paiement"),
 ("Formations", "Vendez vos formations", "Mettez vos formations en vente et livrez-les automatiquement.", "formations"),
 ("Services", "Vendez vos services", "Proposez vos services et recevez vos paiements.", "services"),
 ("Business Afrique", "Développez votre business en Afrique", "Les outils pour vendre et encaisser en Afrique.", "business-afrique"),
]
PLACEMENTS = "dashboard,discover,feed,gifts,wallet,recharge_ok,withdraw_ok,public,menu"

AI_FEATURES_MODEL = "openai/gpt-4o-mini"


OPTIN_WORDING = [
    ("terms", "6. Actualités et offres : en créant un compte, vous acceptez de recevoir de temps en temps, par e-mail et dans l'application, les actualités, conseils et offres d'AfroDate.",
     "6. Actualités et offres : si vous l'avez accepté (case facultative à l'inscription ou dans vos paramètres), vous recevez de temps en temps, par e-mail et dans l'application, les actualités, conseils et offres d'AfroDate."),
    ("terms", "7. Mise en avant : votre profil (prénom, âge, ville, photo principale) peut être présenté sur les pages et réseaux sociaux d'AfroDate pour promouvoir le service.",
     "7. Mise en avant : uniquement si vous l'avez accepté (case facultative), votre profil (prénom, âge, ville, photo principale) peut être présenté sur l'accueil et les réseaux sociaux d'AfroDate pour promouvoir le service."),
    ("cookies", "une mesure d'audience anonyme sans publicité ciblée.",
     "une mesure d'audience anonyme. Un cookie publicitaire de Meta (Facebook, Instagram) n'est déposé que si vous l'acceptez ; il sert à mesurer nos publicités et vous pouvez changer d'avis en bas de page. Le site fonctionne de la même façon si vous refusez."),
]


def seed_reference():
    for c in COUNTRIES:
        ex("INSERT OR IGNORE INTO countries(code,name,slug,currency,dial,diaspora,active,finance_enabled) VALUES(?,?,?,?,?,?,1,0)", c)
    for c in CURRENCIES:
        ex("INSERT OR IGNORE INTO currencies(code,symbol,per_xaf,decimals) VALUES(?,?,?,?)", c)
    for i, (coins, xaf) in enumerate(PACKS):
        if not q1("SELECT 1 FROM packs WHERE coins=? AND price_xaf=?", (coins, xaf)):
            ex("INSERT INTO packs(coins,price_xaf,sort) VALUES(?,?,?)", (coins, xaf, i))
    for i, (slug, name, emo, price) in enumerate(GIFTS):
        ex("INSERT OR IGNORE INTO gifts(slug,name,emoji,price,category,sort,descr) VALUES(?,?,?,?, 'classique',?,?)", (slug, name, emo, price, i, f"{name} — cadeau virtuel."))
    for i, (slug, name, emo, price, cat) in enumerate(SEASONAL):
        ex("INSERT OR IGNORE INTO gifts(slug,name,emoji,price,category,sort,descr) VALUES(?,?,?,?,?,?,?)", (slug, name, emo, price, cat, 100 + i, f"{name} — cadeau saisonnier."))
    for i, b in enumerate(BADGES):
        ex("INSERT OR IGNORE INTO badges(code,category,name,icon,color,price_xaf,duration_days,threshold_xaf,sort) VALUES(?,?,?,?,?,?,?,?,?)", (*b, i))
    for b in BOOSTS:
        ex("INSERT OR IGNORE INTO boost_products(code,name,price_coins,hours,scope,kind) VALUES(?,?,?,?,?,?)", b)
    ex("UPDATE boost_products SET active=0 WHERE kind=?", ("video",))  # pas de vidéo dans AfroDate
    from .services.core import DEFAULT_AI
    from .services import support as _sp
    _sp.seed_kb()
    for code, label, prompt in DEFAULT_AI:
        ex("INSERT OR IGNORE INTO ai_features(code,label,model,fallback_model,system_prompt,daily_free,coin_cost) VALUES(?,?,?,?,?,3,10)",
           (code, label, AI_FEATURES_MODEL, "meta-llama/llama-3.1-8b-instruct", prompt))
    for slug, (title, meta, intro) in COUNTRY_SEO.items():
        ex("INSERT OR IGNORE INTO seo_pages(slug,kind,title,meta_descr,intro) VALUES(?,?,?,?,?)", (slug, "diaspora" if slug in ("diaspora", "londres", "paris", "bruxelles") else "country", title, meta, intro))
    for slug, (title, body) in PAGES.items():
        ex("INSERT OR IGNORE INTO pages(slug,lang,title,body) VALUES(?,?,?,?)", (slug, "fr", title, body))
    _t = q1("SELECT body FROM pages WHERE slug='terms' AND lang='fr'")
    if _t is not None and "Mise en avant" not in (_t["body"] or "") and "Actualités et offres" in (_t["body"] or ""):
        ex("UPDATE pages SET body=? WHERE slug='terms' AND lang='fr'", ((_t["body"] or "") + "\n" + PAGES["terms"][1][PAGES["terms"][1].index("7. Mise en avant"):],))
    elif _t is not None and "Actualités et offres" not in (_t["body"] or ""):
        _full = PAGES["terms"][1]  # texte complet (déjà avec la clause 6) ; restaure aussi un corps abîmé
        _old = _t["body"] or ""
        ex("UPDATE pages SET body=? WHERE slug='terms' AND lang='fr'", (_full if len(_old) < 100 else _old + "\n" + _full[_full.index("6. Actualités"):],))
    # textes déjà en base : seules les phrases d'origine, non modifiées par l'administrateur, sont mises à jour
    for _slug, _old_s, _new_s in OPTIN_WORDING:
        _p = q1("SELECT body FROM pages WHERE slug=? AND lang='fr'", (_slug,))
        if _p is not None and _old_s in (_p["body"] or ""):
            ex("UPDATE pages SET body=? WHERE slug=? AND lang='fr'", (_p["body"].replace(_old_s, _new_s), _slug))
    for g in q_countries():
        ex("INSERT INTO groups(name,kind,country) SELECT ?, 'country', ? WHERE NOT EXISTS(SELECT 1 FROM groups WHERE kind='country' AND country=?)", (f"Célibataires — {g[1]}", g[0], g[0]))
    ex("INSERT INTO groups(name,kind) SELECT 'Diaspora africaine','diaspora' WHERE NOT EXISTS(SELECT 1 FROM groups WHERE kind='diaspora')")
    for name, title, body, utm in AFROLY_CAMPAIGNS:
        if not q1("SELECT 1 FROM campaigns WHERE utm_campaign=?", (utm,)):
            ex("""INSERT INTO campaigns(name,owner_type,title,body,url,placements,countries,langs,freq_cap,weight,active,status,utm_campaign,created_at)
                  VALUES(?,'admin',?,?,'https://afroly.org',?,'','',3,1,1,'approved',?,?)""", (name, title, body, PLACEMENTS, utm, now()))
    ex("INSERT OR IGNORE INTO premium_features(code,label,price_coins,mode,vip_included,enabled) VALUES('astro_full','Compatibilité astrale détaillée',100,'threshold',1,1)")
    defaults = {
        "premium.threshold": "1000", "referral.commission_pct": "10", "referral.months": "12", "referral.hold_days": "14", "referral.monthly_cap_xaf": "100000", "album.enabled": "1", "album.creator_share": "0.7", "album.min_price": "20", "album.max_price": "2000", "album.min_photos": "3", "premium.force": "auto", "site.name": "AfroDate", "site.slogan": "L'amour sans frontières.",
        "legal.company": "NexaServe Ltd", "legal.company_no": "16706560", "legal.address": "66 Bastable Avenue, IG11 0LF, Londres",
        "legal.contact_email": "", "payments.mode": "sandbox", "payments.live_enabled": "0",
        "cash.coin_value_xaf": "5", "cash.creator_share": "0.5", "cash.hold_days": "30", "fraud.new_days": "14", "fraud.new_daily_xaf": "30000", "fraud.new_weekly_xaf": "60000", "fraud.big_buy_xaf": "100000", "fraud.new_gift_cap_coins": "2000", "fraud.suspend_on_chargeback": "1",
        "withdraw.commission_pct": "10", "withdraw.min_xaf": "5000", "withdraw.auto_approve": "0",
        "reg.max_per_device_day": "3", "reg.max_per_ip_hour": "80", "social.facebook": "", "social.instagram": "", "social.x": "", "social.telegram": "", "social.tiktok": "",
        "ai.monthly_budget_usd": "0", "verif.retention_days": "7", "welcome.bonus_coins": "20", "referral.bonus_coins": "50", "referral.cap": "20",
        "msg.unanswered_cap": "3", "wa.min_xaf": "0",
    }
    for k, v in defaults.items():
        ex("INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)", (k, v))
    # Anti-fraude : délai AfroCash porté de 7 à 30 jours (une seule fois ; l'admin peut ensuite le changer librement)
    ex("UPDATE settings SET v='30' WHERE k='cash.hold_days' AND v='7' AND NOT EXISTS(SELECT 1 FROM (SELECT k FROM settings WHERE k='migr.hold30') t)")
    ex("INSERT OR IGNORE INTO settings(k,v) VALUES('migr.hold30','1')")
    ex("UPDATE settings SET v=? WHERE k='site.slogan' AND v=?", ("L'amour sans frontières.", "L'amour n'a pas de prix. Les rencontres non plus."))
    for gname in ("Communauté afro-américaine", "Communauté afro-brésilienne", "Communauté afro-caribéenne", "Communauté afro-latine", "Communauté afro-européenne", "Africains du continent"):
        ex("INSERT INTO groups(name,kind) SELECT ?, 'culture' WHERE NOT EXISTS(SELECT 1 FROM groups WHERE kind='culture' AND name=?)", (gname, gname))
    for k, d in (("feature.withdrawals", "Retraits AfroCash (désactivés jusqu'à validation réglementaire)"), ("feature.wa_paid", "Déblocage WhatsApp payant"),
                 ("feature.social", "Réseau social communautaire"), ("feature.events", "Événements"), ("feature.stories", "Stories 24 h"),
                 ("feature.ai", "Fonctionnalités IA"), ("feature.merchant_ads", "Régie publicitaire commerçants"), ("feature.quizzes", "Quiz et compatibilité"),
                 ("feature.announcements", "Annonces sociales"), ("feature.calls", "Appels audio/vidéo"),
                 ("feature.forums", "Forums et discussions thématiques"), ("feature.polls", "Sondages"), ("feature.rooms", "Salons de discussion"), ("feature.lives", "Lives"),
                 ("feature.speed_dating", "Speed dating virtuel"), ("feature.testimonials", "Témoignages de couples"), ("feature.follow", "Abonnements")):
        ex("INSERT OR IGNORE INTO feature_flags(k,enabled,descr) VALUES(?,?,?)", (k, 0 if k in ("feature.withdrawals", "feature.calls") else 1, d))


def q_countries():
    from .db import q
    return [(r["code"], r["name"]) for r in q("SELECT code,name FROM countries WHERE active=1 AND diaspora=0")]


def seed_social():
    """Structure vide (catégories et salons) — aucun faux contenu ni faux utilisateur."""
    for i, (n, d) in enumerate([("Présentations", "Dites bonjour à la communauté."), ("Conseils de rencontres", "Premiers messages, premiers rendez-vous, confiance."),
                                ("Culture et traditions", "Mariage, familles, coutumes, gastronomie."), ("Vie en diaspora", "Vivre loin de chez soi, rester connecté à ses racines."),
                                ("Sécurité et arnaques", "Reconnaître et signaler les arnaques sentimentales."), ("Relations à distance", "Garder le lien malgré les kilomètres."),
                                ("Idées de sorties", "Où se retrouver, que faire ensemble.")]):
        if not q1("SELECT 1 FROM forum_cats WHERE name=?", (n,)):
            ex("INSERT INTO forum_cats(name,descr,sort) VALUES(?,?,?)", (n, d, i))
    for n, t in [("Salon général", "Discussions libres, dans le respect de tous."), ("Salon diaspora", "Africains d'ailleurs, retrouvons-nous."), ("Salon culture et cuisine", "Recettes, musique, traditions."),
                 ("Salon voyages", "Découvrir le continent et le monde.")]:
        if not q1("SELECT 1 FROM rooms WHERE name=?", (n,)):
            ex("INSERT INTO rooms(name,topic) VALUES(?,?)", (n, t))
