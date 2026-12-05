"""Canonical chapter subsection blueprints and life-sphere chapter mappings."""

from typing import Dict, List, Tuple

# Canonical subsection blueprints: (slug, title, default_spheres, keywords)
CHAPTER_BLUEPRINTS: Dict[str, List[Tuple[str, str, List[str], List[str]]]] = {
    "01_dossier": [
        ("01_header_and_executive_summary", "Karta Profilu i Synteza Wykonawcza", ["A", "B", "C", "D", "E", "F"],
         ["identity", "personality", "defense", "conflict", "attachment", "worldview", "core", "coping", "pattern", "relational", "religion", "faith", "self", "dyad"]),
    ],
    "02_a_timeline": [
        ("01_chronological_life_timeline", "Chronologiczna Oś Czasu i Wydarzenia Przełomowe", ["B", "D", "E", "F"],
         ["timeline", "childhood", "born", "grew up", "school", "university", "college", "graduat", "career", "job", "work", "surgery", "ill", "sick", "deaf", "year", "201", "202", "age", "moved", "past", "ex", "marriage", "divorce", "family"]),
    ],
    "04_attachment_ocean": [
        ("01_attachment_style", "Styl Przywiązania (Pierwotny i Wtórny)", ["D", "E"],
         ["attachment", "anxious", "avoidant", "abandon", "trust", "intimacy", "silence", "protest", "deactivat", "mother", "father", "parent", "partner", "ex", "romantic", "marriage", "dyad", "reassur", "fear"]),
        ("02_ocean_openness", "Wielka Piątka (OCEAN): Otwartość na doświadczenia (O)", ["C", "F"],
         ["openness", "curios", "tech", "religion", "islam", "worldview", "polit", "travel", "intellect", "literat", "art", "philosoph", "idea", "creativ"]),
        ("03_ocean_conscientiousness", "Wielka Piątka (OCEAN): Sumienność (C)", ["B", "F"],
         ["conscient", "work", "study", "plan", "goal", "discipline", "routine", "finance", "deadline", "perfection", "organiz", "duty", "add", "adhd"]),
        ("04_ocean_extraversion", "Wielka Piątka (OCEAN): Ekstrawersja (E)", ["A", "E"],
         ["extraver", "introver", "social", "friend", "awkward", "weird", "alone", "energy", "party", "crowd", "small talk", "solitud", "call", "meet"]),
        ("05_ocean_agreeableness", "Wielka Piątka (OCEAN): Ugodowość (A)", ["A", "D", "E"],
         ["agreeable", "empathy", "boundary", "apolog", "conflict", "trust", "altruis", "blunt", "honest", "stubborn", "kind", "forgiv", "door-slam"]),
        ("06_ocean_neuroticism", "Wielka Piątka (OCEAN): Neurotyczność (N)", ["D", "E", "F"],
         ["anxiety", "worry", "stress", "neuroti", "mood", "sleep", "hypersomnia", "guilt", "sensitiv", "cry", "sad", "panic", "health", "somatic", "overthink", "phobia"]),
        ("07_triangulation_and_archetypes", "Triangulacja danych i Archetypy Relacyjne", ["A", "D", "E"],
         ["triangul", "archetype", "compar", "third party", "rival", "jealous", "mentor", "savior", "caregiver", "control", "dynamic", "suitor", "peer", "interlocutor"]),
    ],
    "05_reliability_and_defenses": [
        ("01_statement_reliability_index", "Indeks Wiarygodności Deklaracji", ["B", "C", "E"],
         ["promise", "plan", "declar", "contradict", "wishful", "dream", "future", "follow-through", "consisten", "reliable", "truth", "claim", "goal", "ambition"]),
        ("02_cognitive_blind_spots", "Ślepe Plamki Poznawcze", ["A", "B", "C", "D", "E"],
         ["blind spot", "rationaliz", "denial", "minimiz", "unaware", "self-decept", "contradict", "bias", "paradox", "cognitive", "rehearsal", "distortion"]),
        ("03_unspoken_core_need", "Niewypowiedziana Potrzeba Podstawowa", ["D", "E", "F"],
         ["need", "longing", "validat", "safety", "love", "belong", "approval", "fear", "lonely", "abandon", "worth", "insecure", "burden", "care"]),
        ("04_defusing_distortions_and_defenses", "Mechanizmy Obronne i Neutralizacja Zniekształceń", ["A", "D", "E"],
         ["defense", "deflect", "humor", "joke", "intellectualiz", "avoid", "project", "guilt", "manipulat", "test", "passive", "withdraw", "cope", "positive"]),
    ],
    "06_tactical_playbook": [
        ("01_emotional_triggers_and_warnings", "Wyzwalacze Emocjonalne i Wczesne Sygnały Ostrzegawcze", ["A", "D", "E", "F"],
         ["trigger", "red button", "anger", "upset", "hurt", "warning", "withdraw", "silent", "stress", "fear", "jealous", "critic", "overwhelm", "pressure", "worry"]),
        ("02_acute_deescalation_protocols", "Procedura Deeskalacji w Fazie Ostrej", ["D", "E"],
         ["de-escalat", "calm", "reassur", "cooldown", "conflict", "fight", "argument", "repair", "apolog", "space", "patience", "soothe", "dyad", "gap"]),
        ("03_dos_and_donts_case_studies", "Kategoryczne Do's & Don'ts", ["A", "B", "C", "E"],
         ["react", "response", "humor", "joke", "validat", "praise", "avoid", "mistake", "miscommunicat", "advice", "religion", "respect", "positive", "support"]),
        ("04_constructive_boundary_enforcement", "Konstruktywne Stawianie Granic", ["A", "B", "D", "E"],
         ["boundary", "limit", "decline", "refuse", "pressure", "guilt", "expectation", "autonomy", "space", "assert", "demand", "burden", "reluctan"]),
    ],
}

# Life sphere chapter keys -> (sphere_letter, canonical_title) for Atena synthesis mode
SPHERE_CHAPTER_MAP: Dict[str, Tuple[str, str]] = {
    "03_a_social_matrix": ("A", "Matryca Społeczna i Dynamika Przyjaźni"),
    "03_b_professional_sphere": ("B", "Życie Zawodowe, Ambicje i Psychologia Finansowa"),
    "03_c_worldview_and_tech": ("C", "Światopogląd, Polityka, Technologia i Filozofia Społeczno-Ekonomiczna"),
    "03_d_family_roots": ("D", "Korzenie Rodzinne, Wzorce Rodzicielskie i Środowisko Domowe"),
    "03_e_romantic_attachment": ("E", "Przywiązanie Romantyczne, Zaloty i Wzorce Relacyjne"),
    "03_f_leisure_and_animals": ("F", "Zdrowie, Somatyka, Stres Traumatyczny, Czas Wolny i Zwierzęta"),
}
