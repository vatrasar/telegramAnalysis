"""Centralized Single Source of Truth (SSOT) registry for Analytical Chapters & System-1 Targets.

To add a new analytical chapter or fact-consuming chapter target:
add a `ChapterSpec` entry to `CHAPTER_SPECS`. Every required field (including
`routing_instructions` for System-1 `fact_router_decider.py`) has no default,
so omitting System-1 routing raises `TypeError` immediately.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from common.spheres import VALID_SPHERES

SubsectionSpec = Tuple[str, str, Tuple[str, ...], Tuple[str, ...]]


@dataclass(frozen=True)
class ChapterSpec:
    """Declarative specification for a single analytical chapter and its System-1 routing."""

    chapter_key: str
    filename: str
    target_agent: str
    routing_question_key: str
    routing_instructions: str
    primary_category: str
    polish_heading: Optional[str]
    subsections: Tuple[SubsectionSpec, ...]


NON_ROUTED_CHAPTER_HEADINGS: Dict[str, str] = {
    "07_matrix": "## 7. Zbiorcza Macierz Podsumowująca",
    "08_portrait_prompt": "## Dodatek: Portret Symboliczny (Prompt Obrazu)",
}


CHAPTER_SPECS: Tuple[ChapterSpec, ...] = (
    ChapterSpec(
        chapter_key="01_dossier",
        filename="01_dossier.md",
        target_agent="chapter-drafter-dossier",
        routing_question_key="target_dossier",
        routing_instructions=(
            "Does this fact establish core biographical identity, occupation, demographics, "
            "or a central psychological thesis for the executive dossier?"
        ),
        primary_category="general_finding",
        polish_heading="## 1. Karta Profilu i Synteza Wykonawcza",
        subsections=(
            (
                "01_header_and_executive_summary",
                "Karta Profilu i Synteza Wykonawcza",
                tuple(VALID_SPHERES),
                (
                    "identity", "personality", "defense", "conflict", "attachment",
                    "worldview", "core", "coping", "pattern", "relational",
                    "religion", "faith", "self", "dyad",
                ),
            ),
        ),
    ),
    ChapterSpec(
        chapter_key="02_a_timeline",
        filename="02_a_timeline.md",
        target_agent="chapter-drafter-timeline",
        routing_question_key="target_timeline",
        routing_instructions=(
            "Does this fact document a dated life milestone, turning point, crisis, surgery, "
            "move, or chronological biographical event?"
        ),
        primary_category="biography_timeline",
        polish_heading=None,
        subsections=(
            (
                "01_chronological_life_timeline",
                "Chronologiczna Oś Czasu i Wydarzenia Przełomowe",
                ("B", "D", "E", "G"),
                (
                    "timeline", "childhood", "born", "grew up", "school", "university",
                    "college", "graduat", "career", "job", "work", "surgery", "ill",
                    "sick", "deaf", "year", "201", "202", "age", "moved", "past",
                    "ex", "marriage", "divorce", "family",
                ),
            ),
        ),
    ),
    ChapterSpec(
        chapter_key="04_attachment_ocean",
        filename="04_attachment_ocean.md",
        target_agent="chapter-drafter-attachment",
        routing_question_key="target_attachment_ocean",
        routing_instructions=(
            "Does this fact provide behavioral evidence of attachment style (secure/anxious/avoidant), "
            "Big Five (OCEAN) personality traits, or relational patterns?"
        ),
        primary_category="personality_ocean",
        polish_heading="## 4. Profil Psychologiczny: Styl Przywiązania i Wielka Piątka (OCEAN)",
        subsections=(
            (
                "01_attachment_style",
                "Styl Przywiązania (Pierwotny i Wtórny)",
                ("D", "E"),
                (
                    "attachment", "anxious", "avoidant", "abandon", "trust", "intimacy",
                    "silence", "protest", "deactivat", "mother", "father", "parent",
                    "partner", "ex", "romantic", "marriage", "dyad", "reassur", "fear",
                ),
            ),
            (
                "02_ocean_openness",
                "Wielka Piątka (OCEAN): Otwartość na doświadczenia (O)",
                ("C", "F"),
                (
                    "openness", "curios", "tech", "religion", "islam", "worldview",
                    "polit", "travel", "intellect", "literat", "art", "philosoph",
                    "idea", "creativ",
                ),
            ),
            (
                "03_ocean_conscientiousness",
                "Wielka Piątka (OCEAN): Sumienność (C)",
                ("B", "F"),
                (
                    "conscient", "work", "study", "plan", "goal", "discipline", "routine",
                    "finance", "deadline", "perfection", "organiz", "duty", "add", "adhd",
                ),
            ),
            (
                "04_ocean_extraversion",
                "Wielka Piątka (OCEAN): Ekstrawersja (E)",
                ("A", "E"),
                (
                    "extraver", "introver", "social", "friend", "awkward", "weird", "alone",
                    "energy", "party", "crowd", "small talk", "solitud", "call", "meet",
                ),
            ),
            (
                "05_ocean_agreeableness",
                "Wielka Piątka (OCEAN): Ugodowość (A)",
                ("A", "D", "E"),
                (
                    "agreeable", "empathy", "boundary", "apolog", "conflict", "trust",
                    "altruis", "blunt", "honest", "stubborn", "kind", "forgiv", "door-slam",
                ),
            ),
            (
                "06_ocean_neuroticism",
                "Wielka Piątka (OCEAN): Neurotyczność (N)",
                ("D", "E", "G"),
                (
                    "anxiety", "worry", "stress", "neuroti", "mood", "sleep", "hypersomnia",
                    "guilt", "sensitiv", "cry", "sad", "panic", "health", "somatic",
                    "overthink", "phobia",
                ),
            ),
            (
                "07_triangulation_and_archetypes",
                "Triangulacja danych i Archetypy Relacyjne",
                ("A", "D", "E"),
                (
                    "triangul", "archetype", "compar", "third party", "rival", "jealous",
                    "mentor", "savior", "caregiver", "control", "dynamic", "suitor",
                    "peer", "interlocutor",
                ),
            ),
        ),
    ),
    ChapterSpec(
        chapter_key="05_reliability_and_defenses",
        filename="05_reliability_and_defenses.md",
        target_agent="chapter-drafter-defenses",
        routing_question_key="target_defenses",
        routing_instructions=(
            "Does this fact reveal psychological defense mechanisms (humor, intellectualization, "
            "deflection), cognitive blind spots, or a gap between declarations and behavior?"
        ),
        primary_category="psychodynamics",
        polish_heading="## 5. Mechanizmy Obronne, Ślepe Plamki i Wiarygodność Deklaracji",
        subsections=(
            (
                "01_statement_reliability_index",
                "Indeks Wiarygodności Deklaracji",
                ("B", "C", "E"),
                (
                    "promise", "plan", "declar", "contradict", "wishful", "dream",
                    "future", "follow-through", "consisten", "reliable", "truth",
                    "claim", "goal", "ambition",
                ),
            ),
            (
                "02_cognitive_blind_spots",
                "Ślepe Plamki Poznawcze",
                ("A", "B", "C", "D", "E"),
                (
                    "blind spot", "rationaliz", "denial", "minimiz", "unaware",
                    "self-decept", "contradict", "bias", "paradox", "cognitive",
                    "rehearsal", "distortion",
                ),
            ),
            (
                "03_unspoken_core_need",
                "Niewypowiedziana Potrzeba Podstawowa",
                ("D", "E", "G"),
                (
                    "need", "longing", "validat", "safety", "love", "belong",
                    "approval", "fear", "lonely", "abandon", "worth", "insecure",
                    "burden", "care",
                ),
            ),
            (
                "04_defusing_distortions_and_defenses",
                "Mechanizmy Obronne i Neutralizacja Zniekształceń",
                ("A", "D", "E"),
                (
                    "defense", "deflect", "humor", "joke", "intellectualiz", "avoid",
                    "project", "guilt", "manipulat", "test", "passive", "withdraw",
                    "cope", "positive",
                ),
            ),
        ),
    ),
    ChapterSpec(
        chapter_key="06_tactical_playbook",
        filename="06_tactical_playbook.md",
        target_agent="chapter-drafter-playbook",
        routing_question_key="target_playbook",
        routing_instructions=(
            "Does this fact reveal emotional triggers, red buttons, de-escalation patterns, "
            "communication do's and don'ts, or boundary enforcement?"
        ),
        primary_category="operational_playbook",
        polish_heading="## 6. Praktyczny Playbook Komunikacyjny",
        subsections=(
            (
                "01_emotional_triggers_and_warnings",
                "Wyzwalacze Emocjonalne i Wczesne Sygnały Ostrzegawcze",
                ("A", "D", "E", "G"),
                (
                    "trigger", "red button", "anger", "upset", "hurt", "warning",
                    "withdraw", "silent", "stress", "fear", "jealous", "critic",
                    "overwhelm", "pressure", "worry",
                ),
            ),
            (
                "02_acute_deescalation_protocols",
                "Procedura Deeskalacji w Fazie Ostrej",
                ("D", "E"),
                (
                    "de-escalat", "calm", "reassur", "cooldown", "conflict", "fight",
                    "argument", "repair", "apolog", "space", "patience", "soothe",
                    "dyad", "gap",
                ),
            ),
            (
                "03_dos_and_donts_case_studies",
                "Kategoryczne Do's & Don'ts",
                ("A", "B", "C", "E"),
                (
                    "react", "response", "humor", "joke", "validat", "praise", "avoid",
                    "mistake", "miscommunicat", "advice", "religion", "respect",
                    "positive", "support",
                ),
            ),
            (
                "04_constructive_boundary_enforcement",
                "Konstruktywne Stawianie Granic",
                ("A", "B", "D", "E"),
                (
                    "boundary", "limit", "decline", "refuse", "pressure", "guilt",
                    "expectation", "autonomy", "space", "assert", "demand", "burden",
                    "reluctan",
                ),
            ),
        ),
    ),
)

CHAPTER_BY_KEY: Dict[str, ChapterSpec] = {spec.chapter_key: spec for spec in CHAPTER_SPECS}
CHAPTER_KEY_TO_TARGET_AGENT: Dict[str, str] = {spec.chapter_key: spec.target_agent for spec in CHAPTER_SPECS}


def get_chapter_blueprints() -> Dict[str, List[Tuple[str, str, List[str], List[str]]]]:
    """Derive CHAPTER_BLUEPRINTS dict in legacy list format from CHAPTER_SPECS."""
    return {
        spec.chapter_key: [
            (slug, title, list(spheres), list(keywords))
            for slug, title, spheres, keywords in spec.subsections
        ]
        for spec in CHAPTER_SPECS
    }


def get_canonical_h2_headings() -> Dict[str, str]:
    """Derive _CANONICAL_H2 mapping for assemble_report.py from CHAPTER_SPECS."""
    headings: Dict[str, str] = {
        spec.chapter_key: spec.polish_heading
        for spec in CHAPTER_SPECS
        if spec.polish_heading
    }
    headings.update(NON_ROUTED_CHAPTER_HEADINGS)
    return headings
