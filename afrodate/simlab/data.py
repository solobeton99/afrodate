"""Données de génération : régions, archétypes, prénoms, textes. Tout est fictif et configurable."""

# région -> (effectif de base, [(pays, [villes], fuseau UTC)], langues possibles (pondérées))
REGIONS = {
    "africa_fr": (150, [("CM", ["Douala", "Yaoundé", "Bafoussam"], 1), ("CI", ["Abidjan", "Bouaké"], 0), ("SN", ["Dakar", "Thiès"], 0), ("CD", ["Kinshasa", "Lubumbashi"], 1),
                        ("BF", ["Ouagadougou"], 0), ("BJ", ["Cotonou"], 1), ("GA", ["Libreville"], 1), ("TG", ["Lomé"], 0), ("ML", ["Bamako"], 0), ("GN", ["Conakry"], 0)], {"fr": 1.0}),
    "africa_en": (100, [("NG", ["Lagos", "Abuja"], 1), ("GH", ["Accra", "Kumasi"], 0), ("KE", ["Nairobi", "Mombasa"], 3), ("ZA", ["Johannesburg", "Le Cap"], 2),
                        ("UG", ["Kampala"], 3), ("TZ", ["Dar es Salaam"], 3)], {"en": 0.85, "sw": 0.15}),
    "us": (80, [("US", ["Atlanta", "Houston", "New York", "Chicago", "Washington", "Los Angeles"], -5)], {"en": 1.0}),
    "europe": (70, [("FR", ["Paris", "Lyon", "Marseille"], 1), ("GB", ["Londres", "Manchester"], 0), ("BE", ["Bruxelles"], 1), ("DE", ["Berlin"], 1),
                    ("PT", ["Lisbonne"], 0), ("ES", ["Madrid"], 1), ("IT", ["Milan"], 1), ("NL", ["Amsterdam"], 1)], {"fr": 0.45, "en": 0.3, "pt": 0.12, "es": 0.13}),
    "latam": (60, [("BR", ["Salvador", "São Paulo", "Rio de Janeiro"], -3), ("CO", ["Cali", "Cartagena"], -5), ("EC", ["Quito"], -5), ("VE", ["Caracas"], -4)], {"pt": 0.55, "es": 0.45}),
    "caribbean": (40, [("JM", ["Kingston"], -5), ("HT", ["Port-au-Prince"], -5), ("MQ", ["Fort-de-France"], -4), ("GP", ["Pointe-à-Pitre"], -4),
                       ("DO", ["Saint-Domingue"], -4), ("TT", ["Port of Spain"], -4)], {"en": 0.4, "fr": 0.4, "es": 0.2}),
}

# archétype -> effectif de base ; traits : multiplicateurs d'activité par action + comportement
ARCHETYPES = {
    "romantique": 80, "mariage": 80, "sociable": 70, "timide": 60, "selectif": 60, "tres_actif": 50, "occasionnel": 40, "peu_actif": 40, "problematique": 20,
}
# mult : like, visit, message, gift, login, ... ; reply : proba de répondre ; delay : (min, max) minutes ; selectivity : seuil de compatibilité (0-100)
TRAITS = {
    "romantique":    dict(mult=1.2, like=1.3, message=1.3, gift=1.8, reply=0.90, delay=(5, 90), selectivity=45, goal=["serious", "dating"]),
    "mariage":       dict(mult=1.0, like=0.8, message=1.0, gift=0.8, reply=0.85, delay=(10, 240), selectivity=60, goal=["marriage"]),
    "sociable":      dict(mult=1.4, like=1.0, message=2.0, gift=1.0, reply=0.95, delay=(1, 30), selectivity=35, goal=["friendship", "dating"]),
    "timide":        dict(mult=0.7, like=0.5, message=0.4, gift=0.3, reply=0.55, delay=(60, 1440), selectivity=50, goal=["serious", "friendship"]),
    "selectif":      dict(mult=0.9, like=0.3, message=0.8, gift=0.6, reply=0.60, delay=(20, 600), selectivity=72, goal=["serious", "marriage"]),
    "tres_actif":    dict(mult=3.0, like=2.5, message=2.5, gift=2.0, reply=0.97, delay=(1, 15), selectivity=30, goal=["dating", "serious"]),
    "occasionnel":   dict(mult=0.4, like=0.6, message=0.5, gift=0.3, reply=0.50, delay=(120, 2880), selectivity=50, goal=["dating", "friendship"]),
    "peu_actif":     dict(mult=0.15, like=0.3, message=0.3, gift=0.1, reply=0.30, delay=(480, 4320), selectivity=55, goal=["friendship", "dating"]),
    "problematique": dict(mult=1.2, like=2.5, message=1.5, gift=0.1, reply=0.5, delay=(1, 60), selectivity=10, goal=["dating"]),
}
# comportements problématiques SIMULÉS (fictifs, limités au laboratoire, entre comptes synthétiques)
PROBLEM_BEHAVIOURS = ["spam", "scam_text", "mass_like", "rude", "report_abuse"]

# Taux quotidiens cibles (cahier des charges §7), réglables dans la configuration de campagne.
DAILY_TARGETS = dict(active=350, visit=5000, like=1200, match=150, message=4000, gift=200, wa=80, recharge=50, withdraw=20, report=15)
# Courbe d'activité par heure locale (moyenne = 1)
_CURVE = [0.05] * 6 + [0.4, 0.4, 0.9, 0.9, 0.9, 0.9, 1.1, 1.1, 1.1, 0.9, 0.9, 0.9, 1.6, 1.6, 1.6, 1.6, 1.6, 0.6]
CURVE = [c * 24 / sum(_CURVE) for c in _CURVE]

FIRST = {
    "m": {"fr": ["Jean", "Serge", "Patrick", "Arnaud", "Brice", "Cédric", "Hervé", "Ibrahim", "Moussa", "Ousmane", "Yannick", "Landry", "Eric", "Fabrice", "Didier", "Mamadou", "Kevin", "Aristide"],
          "en": ["Kwame", "Chidi", "Emeka", "Tunde", "Kofi", "Jamal", "Marcus", "Darius", "Andre", "Tyrone", "Jabari", "Collins", "Brian", "Daniel", "Samuel", "Joshua", "Isaac", "Trevor"],
          "pt": ["Thiago", "Carlos", "Mateus", "Rafael", "Lucas", "Bruno", "Gabriel", "Diego", "Felipe", "Anderson"],
          "es": ["Andrés", "Santiago", "Julián", "Wilmer", "Jhon", "Luis", "Camilo", "Yeison", "Éder", "Víctor"]},
    "f": {"fr": ["Aïcha", "Nadège", "Sandrine", "Fatou", "Mariam", "Chantal", "Christelle", "Estelle", "Grâce", "Inès", "Laure", "Odile", "Rose", "Sylvie", "Awa", "Mireille", "Prisca", "Aminata"],
          "en": ["Amara", "Zainab", "Adaeze", "Ngozi", "Abena", "Imani", "Jasmine", "Keisha", "Tanisha", "Naomi", "Esther", "Grace", "Linet", "Wanjiru", "Thandi", "Nia", "Sade", "Folake"],
          "pt": ["Camila", "Beatriz", "Juliana", "Aline", "Larissa", "Tainá", "Luana", "Débora", "Jéssica", "Vanessa"],
          "es": ["Yurleidy", "Daniela", "Valentina", "Mariana", "Luz", "Paola", "Yaneth", "Karen", "Sofía", "Liliana"]},
}
JOBS = {
    "fr": ["Infirmier(ère)", "Ingénieur(e)", "Comptable", "Enseignant(e)", "Entrepreneur(e)", "Développeur(se)", "Commercial(e)", "Chauffeur", "Styliste", "Médecin", "Juriste", "Étudiant(e)"],
    "en": ["Nurse", "Software engineer", "Accountant", "Teacher", "Entrepreneur", "Marketing manager", "Sales rep", "Logistics officer", "Fashion designer", "Doctor", "Paralegal", "Graduate student"],
    "pt": ["Enfermeira", "Engenheiro", "Contador", "Professor", "Empreendedor", "Designer", "Vendedor", "Advogada", "Estudante", "Fisioterapeuta"],
    "es": ["Enfermera", "Ingeniero", "Contador", "Profesor", "Emprendedor", "Diseñadora", "Vendedor", "Abogada", "Estudiante", "Fisioterapeuta"],
}
BIO = {
    "fr": ["Profil fictif de laboratoire. J'aime {i1} et {i2}. Je cherche une relation sincère.", "Compte de test : passionné(e) de {i1}, curieux(se) de {i2}. Ici pour des rencontres respectueuses.",
           "Simulation : {i1}, {i2} et bonne humeur. Ouvert(e) à la discussion."],
    "en": ["Lab test profile. Into {i1} and {i2}. Looking for something genuine.", "Synthetic account: love {i1}, curious about {i2}. Here for respectful connections.",
           "Simulation: {i1}, {i2} and good vibes. Open to chat."],
    "pt": ["Perfil fictício de laboratório. Gosto de {i1} e {i2}. Procuro algo sincero.", "Conta de teste: apaixonado(a) por {i1}, curioso(a) sobre {i2}."],
    "es": ["Perfil ficticio de laboratorio. Me gusta {i1} y {i2}. Busco algo sincero.", "Cuenta de prueba: apasionado(a) por {i1}, curioso(a) por {i2}."],
    "sw": ["Wasifu wa majaribio. Napenda {i1} na {i2}. Natafuta uhusiano wa kweli."],
}
INTEREST_KEYS = ["voyages", "musique", "cuisine", "football", "danse", "cinema", "lecture", "business", "fitness", "mode", "spiritualite", "nature", "jeux-video", "photographie", "art", "famille", "technologie", "automobile", "restaurants", "culture"]
INTEREST_LABEL = {"fr": {"voyages": "les voyages", "musique": "la musique", "cuisine": "la cuisine", "football": "le foot", "danse": "la danse", "cinema": "le cinéma", "lecture": "la lecture", "business": "le business", "fitness": "le sport", "mode": "la mode", "spiritualite": "la spiritualité", "nature": "la nature", "jeux-video": "les jeux vidéo", "photographie": "la photo", "art": "l'art", "famille": "la famille", "technologie": "la tech", "automobile": "l'auto", "restaurants": "les restos", "culture": "la culture"}}
LANG_SPOKEN = {"fr": "Français", "en": "Anglais", "pt": "Portugais", "es": "Espagnol", "sw": "Swahili"}
