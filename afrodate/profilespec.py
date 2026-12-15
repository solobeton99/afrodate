"""Catalogue « Compléter mon profil » (8 catégories). Données pures, sans import.
Chaque libellé est (français, anglais) ; l'anglais alimente la traduction EN, les autres langues retombent sur le français."""

EN = {}


def T(fr, en):
    EN[fr] = en
    return fr


def O(*pairs):
    return [(k, T(fr, en)) for k, fr, en in pairs]


YN = O(("yes", "Oui", "Yes"), ("no", "Non", "No"))
YNM = O(("yes", "Oui", "Yes"), ("no", "Non", "No"), ("maybe", "Éventuellement", "Maybe"))
YNMK = O(("yes", "Oui", "Yes"), ("no", "Non", "No"), ("maybe", "Peut-être", "Maybe"))
YNP = O(("yes", "Oui", "Yes"), ("no", "Non", "No"), ("any", "Sans préférence", "No preference"))
FREQ3 = O(("never", "Jamais", "Never"), ("sometimes", "Occasionnellement", "Occasionally"), ("regular", "Régulièrement", "Regularly"))
MARITAL_OPTS = O(("single", "Célibataire", "Single"), ("married", "Marié(e)", "Married"), ("divorced", "Divorcé(e)", "Divorced"),
                 ("separated", "Séparé(e)", "Separated"), ("widowed", "Veuf(ve)", "Widowed"), ("other", "Autre", "Other"))

INTERESTS = [("voyages", "✈️", T("Voyages", "Travel")), ("musique", "🎵", T("Musique", "Music")), ("cuisine", "🍳", T("Cuisine", "Cooking")),
             ("football", "⚽", T("Football", "Football")), ("danse", "💃", T("Danse", "Dance")), ("cinema", "🎬", T("Cinéma", "Cinema")),
             ("lecture", "📚", T("Lecture", "Reading")), ("business", "💼", T("Business", "Business")), ("fitness", "🏋️", T("Fitness", "Fitness")),
             ("mode", "👗", T("Mode", "Fashion")), ("spiritualite", "🕊️", T("Spiritualité", "Spirituality")), ("nature", "🌿", T("Nature", "Nature")),
             ("jeux-video", "🎮", T("Jeux vidéo", "Video games")), ("photographie", "📷", T("Photographie", "Photography")), ("art", "🎨", T("Art", "Art")),
             ("famille", "👨‍👩‍👧", T("Famille", "Family")), ("technologie", "💻", T("Technologie", "Technology")), ("automobile", "🚗", T("Automobile", "Cars")),
             ("restaurants", "🍽️", T("Restaurants", "Restaurants")), ("culture", "🌍", T("Culture", "Culture"))]

QUALITIES = O(("fidelity", "Fidélité", "Loyalty"), ("humor", "Humour", "Humour"), ("honesty", "Honnêteté", "Honesty"), ("ambition", "Ambition", "Ambition"),
              ("tenderness", "Tendresse", "Tenderness"), ("respect", "Respect", "Respect"), ("kindness", "Gentillesse", "Kindness"),
              ("stability", "Stabilité", "Stability"), ("generosity", "Générosité", "Generosity"), ("faith", "Foi", "Faith"))

LANGS = ["Français", "Anglais", "Portugais", "Espagnol", "Arabe", "Swahili", "Lingala", "Wolof", "Bambara", "Yoruba", "Igbo", "Hausa", "Zoulou", "Pidgin", "Ewondo", "Douala", "Bassa"]

# kind : num | text | area | select | pills | multi | chips | agerange | countries | langs
# store : "col:<colonne>" (colonne users) ou "x:<clé>" (JSON users.extra) ; opt=True → exclu du calcul de progression (facultatif)
SECTIONS = [
    dict(key="about", icon="👤", title=T("À propos de moi", "About me"), sub=T("Votre profil en quelques infos.", "Your profile in a few details."), fields=[
        dict(name="height", label=T("Taille (en cm)", "Height (cm)"), kind="num", store="col:height", min=120, max=230),
        dict(name="body", label=T("Silhouette", "Body type"), kind="select", store="x:body", opts=O(("slim", "Mince", "Slim"), ("average", "Moyenne", "Average"), ("athletic", "Sportive", "Athletic"), ("curvy", "Ronde", "Curvy"), ("other", "Autre", "Other"))),
        dict(name="profession", label=T("Profession", "Occupation"), kind="text", store="col:profession", max=80),
        dict(name="education", label=T("Niveau d'études", "Education"), kind="select", store="col:education", opts=O(("secondary", "Secondaire", "Secondary"), ("bachelor", "Universitaire", "University"), ("master", "Supérieur", "Higher"), ("doctorate", "Doctorat", "Doctorate"), ("vocational", "Formation professionnelle", "Vocational"), ("other", "Autre", "Other"))),
        dict(name="employment", label=T("Situation professionnelle", "Work situation"), kind="select", store="x:employment", opts=O(("employee", "Salarié(e)", "Employee"), ("entrepreneur", "Entrepreneur", "Entrepreneur"), ("student", "Étudiant(e)", "Student"), ("retired", "Retraité(e)", "Retired"), ("other", "Autre", "Other"))),
        dict(name="languages", label=T("Langues parlées", "Languages spoken"), kind="langs", store="col:languages"),
        dict(name="origins", label=T("Origines culturelles", "Cultural background"), kind="community", store="col:community", opt=True),
        dict(name="nationality", label=T("Nationalité", "Nationality"), kind="text", store="x:nationality", opt=True, max=60)]),
    dict(key="intentions", icon="💞", title=T("Mes intentions amoureuses", "My relationship goals"), sub=T("Qu'attendez-vous d'AfroDate ? Plusieurs réponses possibles.", "What do you expect from AfroDate? Several answers allowed."), fields=[
        dict(name="relation_types", label=T("Quel type de relation recherchez-vous ?", "What kind of relationship are you looking for?"), kind="chips-text", store="x:relation_types", opts=O(
            ("serious", "Une relation sérieuse", "A serious relationship"), ("marriage", "Le mariage", "Marriage"), ("longterm", "Une relation à long terme", "A long-term relationship"),
            ("casual", "Une relation sans engagement", "A casual relationship"), ("friendship", "Une amitié", "Friendship"), ("meet", "Faire de nouvelles connaissances", "Meet new people"),
            ("distance", "Une relation à distance", "A long-distance relationship"), ("destiny", "Je laisse le destin décider", "I let fate decide")))]),
    dict(key="family", icon="🏡", title=T("Ma situation familiale", "My family situation"), sub=T("Les infos de l'inscription sont déjà préremplies.", "Details from sign-up are already filled in."), fields=[
        dict(name="marital", label=T("Situation matrimoniale", "Marital status"), kind="select", store="col:marital", opts=MARITAL_OPTS),
        dict(name="has_kids", label=T("Avez-vous des enfants ?", "Do you have children?"), kind="pills", store="x:has_kids", opts=YN),
        dict(name="want_kids", label=T("Souhaitez-vous avoir des enfants ?", "Do you want children?"), kind="pills", store="x:want_kids", opts=YNMK),
        dict(name="accept_kids", label=T("Accepteriez-vous un partenaire ayant des enfants ?", "Would you accept a partner with children?"), kind="pills", store="x:accept_kids", opts=YNP),
        dict(name="ready_marry", label=T("Seriez-vous prêt(e) à vous marier ?", "Would you be ready to marry?"), kind="pills", store="x:ready_marry", opts=YNM)]),
    dict(key="lifestyle", icon="🌿", title=T("Mon style de vie", "My lifestyle"), sub=T("Pour mieux vous faire rencontrer des personnes compatibles.", "To help you meet compatible people."), fields=[
        dict(name="smoke", label=T("Fumez-vous ?", "Do you smoke?"), kind="pills", store="x:smoke", opts=FREQ3),
        dict(name="alcohol", label=T("Consommez-vous de l'alcool ?", "Do you drink alcohol?"), kind="pills", store="x:alcohol", opts=FREQ3),
        dict(name="sport", label=T("Pratiquez-vous du sport ?", "Do you play sports?"), kind="pills", store="x:sport", opts=O(("often", "Souvent", "Often"), ("sometimes", "Parfois", "Sometimes"), ("never", "Jamais", "Never"))),
        dict(name="personality", label=T("Votre personnalité", "Your personality"), kind="pills", store="x:personality", opts=O(("calm", "Calme", "Calm"), ("sociable", "Sociable", "Sociable"), ("romantic", "Romantique", "Romantic"), ("reserved", "Réservé(e)", "Reserved"), ("adventurous", "Aventurier(ère)", "Adventurous"))),
        dict(name="religion", label=T("Votre religion", "Your religion"), kind="text", store="col:religion", opt=True, max=40),
        dict(name="religion_importance", label=T("Importance de la religion", "Importance of religion"), kind="pills", store="x:religion_importance", opts=O(("very", "Très importante", "Very important"), ("little", "Peu importante", "Of little importance"), ("none", "Sans importance", "Not important"))),
        dict(name="outing", label=T("Préférez-vous sortir ou rester à la maison ?", "Do you prefer going out or staying home?"), kind="pills", store="x:outing", opts=O(("out", "Sortir", "Going out"), ("home", "Rester à la maison", "Staying home"), ("both", "Les deux", "Both")))]),
    dict(key="interests", icon="🎨", title=T("Mes centres d'intérêt", "My interests"), sub=T("Touchez pour sélectionner vos passions (plusieurs choix).", "Tap to select your passions (several choices)."), fields=[
        dict(name="interests", label=T("Vos passions", "Your passions"), kind="chips", store="col:interests", min_pick=3)]),
    dict(key="partner", icon="🎯", title=T("Mon partenaire idéal", "My ideal partner"), sub=T("Ces réponses améliorent le moteur de compatibilité.", "These answers improve the matching engine."), fields=[
        dict(name="age", label=T("Tranche d'âge recherchée", "Age range you are looking for"), kind="agerange", store="col:pref_age_min"),
        dict(name="pref_countries", label=T("Pays recherché(s)", "Preferred countries"), kind="countries", store="x:pref_countries"),
        dict(name="pref_distance", label=T("Distance", "Distance"), kind="pills", store="x:pref_distance", opts=O(("city", "Ma ville", "My city"), ("country", "Mon pays", "My country"), ("world", "Monde entier", "Worldwide"))),
        dict(name="pref_marital", label=T("Situation matrimoniale souhaitée", "Preferred marital status"), kind="multi", store="x:pref_marital", opts=MARITAL_OPTS),
        dict(name="pref_religion", label=T("Religion souhaitée", "Preferred religion"), kind="text", store="x:pref_religion", opt=True, max=40),
        dict(name="pref_langs", label=T("Langues souhaitées", "Preferred languages"), kind="langs", store="x:pref_langs"),
        dict(name="pref_ldr", label=T("Relation à distance", "Long-distance relationship"), kind="pills", store="x:pref_ldr", opts=YNM),
        dict(name="relocate", label=T("Prêt(e) à déménager par amour ?", "Ready to relocate for love?"), kind="pills", store="x:relocate", opts=YNM),
        dict(name="intercultural", label=T("Accepteriez-vous une relation interculturelle ?", "Would you accept an intercultural relationship?"), kind="pills", store="x:intercultural", opts=YNM),
        dict(name="qualities", label=T("Qualités recherchées", "Qualities you look for"), kind="chips-text", store="x:qualities", opts=QUALITIES, min_pick=2)]),
    dict(key="presentation", icon="✍️", title=T("Ma présentation", "My introduction"), sub=T("Donnez de la personnalité à votre profil.", "Give your profile some personality."), min_filled=3, fields=[
        dict(name="bio", label=T("Décrivez-vous en quelques mots", "Describe yourself in a few words"), kind="area", store="col:bio", ph=T("Je suis une personne joyeuse, ambitieuse…", "I am a cheerful, ambitious person…"), max=600),
        dict(name="love_is", label=T("Pour moi, l'amour c'est…", "To me, love is…"), kind="area", store="x:love_is", ph=T("La confiance, le respect et la complicité…", "Trust, respect and complicity…"), max=300),
        dict(name="ideal_partner_text", label=T("Mon partenaire idéal serait…", "My ideal partner would be…"), kind="area", store="x:ideal_partner_text", ph=T("Une personne sincère avec qui construire…", "A sincere person to build something with…"), max=300),
        dict(name="ideal_date", label=T("Mon rendez-vous idéal serait…", "My ideal date would be…"), kind="area", store="x:ideal_date", ph=T("Un dîner romantique, une promenade…", "A romantic dinner, a walk…"), max=300),
        dict(name="know_about", label=T("Une chose que vous devez savoir sur moi…", "One thing you should know about me…"), kind="area", store="x:know_about", ph=T("J'adore découvrir de nouvelles cultures…", "I love discovering new cultures…"), max=300)]),
    dict(key="media", icon="📸", title=T("Mes photos et médias", "My photos and media"), sub=T("Photos, présentation vocale ou vidéo, vérifications.", "Photos, voice or video introduction, verification."), fields=[]),
]

REWARDS = [(25, 10), (50, 20), (75, 30), (100, 40)]
