"""Canonical chapter subsection blueprints and life-sphere chapter mappings."""

from typing import Dict, List, Tuple

# Canonical subsection blueprints: (slug, title, default_spheres, keywords)
CHAPTER_BLUEPRINTS: Dict[str, List[Tuple[str, str, List[str], List[str]]]] = {
    "01_dossier": [
        ("01_header_and_executive_summary", "Header, Case File & Executive Summary", ["A", "B", "C", "D", "E", "F"],
         ["identity", "personality", "defense", "conflict", "attachment", "worldview", "core", "coping", "pattern", "relational", "religion", "faith", "self", "dyad"]),
        ("02_chronological_life_timeline", "Chronological Life Timeline & Formative Crucibles", ["B", "D", "E", "F"],
         ["timeline", "childhood", "born", "grew up", "school", "university", "college", "graduat", "career", "job", "work", "surgery", "ill", "sick", "deaf", "year", "201", "202", "age", "moved", "past", "ex", "marriage", "divorce", "family"]),
    ],
    "04_attachment_ocean": [
        ("01_attachment_style", "Attachment Style Diagnosis (Primary & Secondary)", ["D", "E"],
         ["attachment", "anxious", "avoidant", "abandon", "trust", "intimacy", "silence", "protest", "deactivat", "mother", "father", "parent", "partner", "ex", "romantic", "marriage", "dyad", "reassur", "fear"]),
        ("02_ocean_neuroticism_agreeableness", "Big Five: Neuroticism & Agreeableness", ["A", "D", "E", "F"],
         ["anxiety", "worry", "stress", "neuroti", "mood", "sleep", "hypersomnia", "guilt", "conflict", "agreeable", "empathy", "boundary", "apolog", "sensitiv", "cry", "sad", "panic", "cancer", "health", "somatic", "overthink"]),
        ("03_ocean_openness_conscientiousness_extraversion", "Big Five: Openness, Conscientiousness & Extraversion", ["A", "B", "C", "F"],
         ["openness", "curios", "tech", "religion", "islam", "worldview", "polit", "travel", "conscient", "work", "study", "plan", "goal", "discipline", "routine", "finance", "extraver", "introver", "social", "friend", "awkward", "weird", "alone", "hobby"]),
        ("04_triangulation_and_archetypes", "Triangulation & Core Relational Archetypes", ["A", "D", "E"],
         ["triangul", "archetype", "compar", "third party", "rival", "jealous", "mentor", "savior", "caregiver", "control", "dynamic", "suitor", "peer", "interlocutor"]),
    ],
    "05_tactical_playbook": [
        ("01_emotional_triggers_and_warnings", "Emotional Triggers ('Red Buttons') & Early Warnings", ["A", "D", "E", "F"],
         ["trigger", "red button", "anger", "upset", "hurt", "warning", "withdraw", "silent", "stress", "fear", "jealous", "critic", "overwhelm", "pressure", "worry"]),
        ("02_acute_deescalation_protocols", "Acute Conflict De-escalation & Cooldown Protocols", ["D", "E"],
         ["de-escalat", "calm", "reassur", "cooldown", "conflict", "fight", "argument", "repair", "apolog", "space", "patience", "soothe", "dyad", "gap"]),
        ("03_dos_and_donts_case_studies", "Categorical Do's & Don'ts (Chat Case Studies)", ["A", "B", "C", "E"],
         ["react", "response", "humor", "joke", "validat", "praise", "avoid", "mistake", "miscommunicat", "advice", "religion", "respect", "positive", "support"]),
        ("04_constructive_boundary_enforcement", "Constructive Boundary Enforcement", ["A", "B", "D", "E"],
         ["boundary", "limit", "decline", "refuse", "pressure", "guilt", "expectation", "autonomy", "space", "assert", "demand", "burden", "reluctan"]),
    ],
    "06_reliability_and_defenses": [
        ("01_statement_reliability_index", "Statement Reliability Index", ["B", "C", "E"],
         ["promise", "plan", "declar", "contradict", "wishful", "dream", "future", "follow-through", "consisten", "reliable", "truth", "claim", "goal", "ambition"]),
        ("02_cognitive_blind_spots", "Cognitive Blind Spots", ["A", "B", "C", "D", "E"],
         ["blind spot", "rationaliz", "denial", "minimiz", "unaware", "self-decept", "contradict", "bias", "paradox", "cognitive", "rehearsal", "distortion"]),
        ("03_unspoken_core_need", "Unspoken Core Need Behind Defenses", ["D", "E", "F"],
         ["need", "longing", "validat", "safety", "love", "belong", "approval", "fear", "lonely", "abandon", "worth", "insecure", "burden", "care"]),
        ("04_defusing_distortions_and_defenses", "Defusing Cognitive Distortions & Defenses", ["A", "D", "E"],
         ["defense", "deflect", "humor", "joke", "intellectualiz", "avoid", "project", "guilt", "manipulat", "test", "passive", "withdraw", "cope", "positive"]),
    ],
}

# Life sphere chapter keys -> (sphere_letter, canonical_title) for Atena synthesis mode
SPHERE_CHAPTER_MAP: Dict[str, Tuple[str, str]] = {
    "03_a_social_matrix": ("A", "Social Matrix & Friendship Dynamics"),
    "03_b_professional_sphere": ("B", "Professional Sphere, Ambitions & Financial Psychology"),
    "03_c_worldview_and_tech": ("C", "Worldview, Politics, Technology & Socio-Economic Philosophy"),
    "03_d_family_roots": ("D", "Family Roots, Parental Imprints & Domestic Environment"),
    "03_e_romantic_attachment": ("E", "Romantic Attachment, Courtship & Relational Patterns"),
    "03_f_leisure_and_animals": ("F", "Health, Somatics, Traumatic Stress, Leisure & Animals"),
}
