"""Centralized Single Source of Truth (SSOT) registry for Life Spheres.

To disable/remove a sphere: remove its entry from `SPHERE_SPECS`.
To add a new sphere: add a `SphereSpec` entry to `SPHERE_SPECS` and define its
criteria list in `checklist_engine/spheres_def.py` under `CRITERIA_BY_SPHERE`.
All triage, extraction, fact routing, chapter blueprints, report assembly,
and workflow orchestration derive their sphere configuration from this module.
"""

from dataclasses import dataclass
import re
from typing import Any, Dict, Iterable, List, Optional, Pattern, Set, Tuple


@dataclass(frozen=True)
class SphereSpec:
    """Declarative specification for a single analytical life sphere."""

    letter: str
    slug: str
    english_name: str
    polish_title: str
    triage_key: str
    triage_instructions: str
    extraction_prompt: str
    fact_category: str
    category_aliases: Tuple[str, ...]
    fact_packet_domain: str
    target_agent: str = "life-sphere-investigator"


SPHERE_SPECS: Tuple[SphereSpec, ...] = (
    SphereSpec(
        letter="A",
        slug="social_matrix",
        english_name="Social Matrix & Friendship Dynamics",
        polish_title="Matryca Społeczna i Dynamika Przyjaźni",
        triage_key="sphere_a_social",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding friendships, "
            "social circle, meeting friends, loyalty vs doorslamming, envy, or altruism?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting interpersonal relationships, friendship, loyalty, "
            "social boundaries, peers, interpersonal trust, or altruism."
        ),
        fact_category="sphere_a_social",
        category_aliases=("social", "friends", "friendship", "a"),
        fact_packet_domain="family",
    ),
    SphereSpec(
        letter="B",
        slug="professional_sphere",
        english_name="Professional Sphere, Work Ethic, Ambitions & Financial Psychology",
        polish_title="Życie Zawodowe, Ambicje i Psychologia Finansowa",
        triage_key="sphere_b_career_money",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding work ethic, "
            "career ambitions, unfulfilled dreams, attitude to money, frugality vs lavishness, or budgeting?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting professional career, ambitions, work ethic, diligence, "
            "financial habits, money psychology, studying, or employment struggles."
        ),
        fact_category="sphere_b_career",
        category_aliases=("career", "work", "job", "finance", "finances", "b"),
        fact_packet_domain="career_values",
    ),
    SphereSpec(
        letter="C",
        slug="worldview_and_tech",
        english_name="Worldview, Politics & Technology Stance",
        polish_title="Światopogląd, Polityka, Technologia i Filozofia Społeczno-Ekonomiczna",
        triage_key="sphere_c_worldview_tech",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding politics, "
            "ideology, ethics/tolerance, racism/discrimination, tech/AI posture, or socio-economic order?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting religious beliefs, worldview, moral principles, "
            "stances on interfaith marriage, and cultural or social norms."
        ),
        fact_category="sphere_c_politics",
        category_aliases=("politics", "political", "worldview", "tech", "technology", "c"),
        fact_packet_domain="career_values",
    ),
    SphereSpec(
        letter="D",
        slug="family_roots",
        english_name="Family Roots, Parental Imprints & Domestic Environment",
        polish_title="Korzenie Rodzinne, Wzorce Rodzicielskie i Środowisko Domowe",
        triage_key="sphere_d_family_domestic",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding parents, "
            "childhood imprints, siblings, apartment cleanliness, or domestic environment?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting family dynamics, relationships with parents (mother/father), "
            "siblings, upbringing, childhood memories, and family conflicts."
        ),
        fact_category="sphere_d_family",
        category_aliases=("family", "parents", "roots", "childhood", "d"),
        fact_packet_domain="family",
    ),
    SphereSpec(
        letter="E",
        slug="romantic_attachment",
        english_name="Romantic Attachment & Relational Patterns",
        polish_title="Przywiązanie Romantyczne, Zaloty i Wzorce Relacyjne",
        triage_key="sphere_e_romantic",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding romantic partners, "
            "exes, dating etiquette/norms, intimacy avoidance, push-pull dynamics, or relationship conflicts?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting romantic attachment, courtship, dating standards, "
            "emotional intimacy, breakups, or partner expectations."
        ),
        fact_category="sphere_e_romantic",
        category_aliases=("romantic", "romance", "attachment", "partner", "e"),
        fact_packet_domain="romantic",
    ),
    SphereSpec(
        letter="F",
        slug="leisure_and_animals",
        english_name="Leisure, Sports, Travel, Vacations & Relationship with Animals",
        polish_title="Czas Wolny, Sport, Podróże i Zwierzęta",
        triage_key="sphere_f_leisure_lifestyle",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding hobbies, "
            "sports, gym/exercise, travel, vacations, pets/animals, or distinct lifestyle quirks?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting hobbies, free-time restoration, sports/exercise, "
            "vacations, travel, pets/animals, or distinct lifestyle quirks and tastes."
        ),
        fact_category="sphere_f_leisure",
        category_aliases=("leisure", "sports", "travel", "animals", "hobbies", "f"),
        fact_packet_domain="family",
    ),
    SphereSpec(
        letter="G",
        slug="health_and_somatics",
        english_name="Health, Somatics & Stress Regulation",
        polish_title="Zdrowie, Somatyka i Regulacja Stresu",
        triage_key="sphere_g_health_somatics",
        triage_instructions=(
            "Does this thread contain substantive behavioral evidence regarding physical or mental health, "
            "surgeries, pain, illness, medication/self-care, sleep patterns, somatic stress symptoms, or acute crisis coping?"
        ),
        extraction_prompt=(
            "Extract key verbatim quotes reflecting physical and mental health, surgeries, pain, "
            "medication/self-care, somatics, sleep patterns, acute stress coping, or medical events."
        ),
        fact_category="sphere_g_health_somatics",
        category_aliases=(
            "health", "somatic", "somatics", "medical", "sleep",
            "surgery", "illness", "medication", "wellbeing", "stress_coping", "sphere_g_health", "g",
        ),
        fact_packet_domain="health_psychodynamics",
    ),
)

VALID_SPHERES: Tuple[str, ...] = tuple(spec.letter for spec in SPHERE_SPECS)
VALID_SPHERES_SET: Set[str] = set(VALID_SPHERES)
SPHERE_BY_LETTER: Dict[str, SphereSpec] = {spec.letter: spec for spec in SPHERE_SPECS}

if VALID_SPHERES:
    _letters_joined = "".join(VALID_SPHERES)
    _is_contiguous = len(VALID_SPHERES) > 1 and all(
        ord(VALID_SPHERES[i + 1]) - ord(VALID_SPHERES[i]) == 1
        for i in range(len(VALID_SPHERES) - 1)
    )
    SPHERE_RANGE_LABEL: str = f"{VALID_SPHERES[0]}-{VALID_SPHERES[-1]}" if _is_contiguous else ",".join(VALID_SPHERES)
else:
    _letters_joined = ""
    SPHERE_RANGE_LABEL = ""

_LETTER_TOKEN_RE: Pattern[str] = re.compile(
    rf"\b([{re.escape(_letters_joined)}])\b" if _letters_joined else r"(?!x)x"
)
SPHERE_SECTION_REGEX: Pattern[str] = re.compile(
    rf"^03_[{re.escape(_letters_joined.lower())}]_" if _letters_joined else r"(?!x)x"
)


def parse_sphere_letters(raw: Optional[str]) -> List[str]:
    """Parse comma/space-separated or compact sphere tokens into canonical ordered letters."""
    if not raw or not VALID_SPHERES:
        return []
    upper = str(raw).upper()
    tokens = _LETTER_TOKEN_RE.findall(upper)
    if not tokens:
        tokens = [ch for ch in upper if ch in VALID_SPHERES_SET]
    seen: Set[str] = set()
    ordered: List[str] = []
    for letter in VALID_SPHERES:
        if letter in tokens and letter not in seen:
            seen.add(letter)
            ordered.append(letter)
    return ordered


def get_sphere_triage_definitions() -> Dict[str, Dict[str, str]]:
    """Build coarse System-1 triage definitions keyed by sphere letter."""
    return {
        s.letter: {"name": s.triage_key, "instructions": s.triage_instructions}
        for s in SPHERE_SPECS
    }


def get_sphere_extraction_prompts() -> Dict[str, str]:
    """Build SLM snippet extraction prompts keyed by sphere letter."""
    return {s.letter: s.extraction_prompt for s in SPHERE_SPECS}


def get_sphere_to_category() -> Dict[str, str]:
    """Map sphere letter -> canonical discovered_facts.category."""
    return {s.letter: s.fact_category for s in SPHERE_SPECS}


def get_sphere_category_aliases() -> Dict[str, Tuple[str, str]]:
    """Build lowercase alias -> (canonical_category, sphere_letter) lookup."""
    aliases: Dict[str, Tuple[str, str]] = {}
    for s in SPHERE_SPECS:
        aliases[s.fact_category.lower()] = (s.fact_category, s.letter)
        aliases[s.slug.lower()] = (s.fact_category, s.letter)
        for alias in s.category_aliases:
            aliases[alias.lower()] = (s.fact_category, s.letter)
    return aliases


def get_sphere_target_agents() -> Dict[str, str]:
    """Map canonical sphere fact categories -> default target subagent role."""
    return {s.fact_category: s.target_agent for s in SPHERE_SPECS}


def get_sphere_chapter_map() -> Dict[str, Tuple[str, str]]:
    """Build 03_<letter>_<slug> -> (letter, polish_title) mapping."""
    return {f"03_{s.letter.lower()}_{s.slug}": (s.letter, s.polish_title) for s in SPHERE_SPECS}


def format_covered_spheres_schema_hint() -> str:
    """Build dynamic schema hint string for Chat Completions triage fallback."""
    letters_csv = ", ".join(VALID_SPHERES)
    return f"comma-separated letters from {letters_csv} representing evidenced life spheres"


def get_spheres_manifest(checklist_definitions: Iterable[Dict[str, str]]) -> Dict[str, Any]:
    """Build JSON-serializable sphere manifest including per-sphere criteria counts."""
    counts: Dict[str, int] = {s.letter: 0 for s in SPHERE_SPECS}
    for item in checklist_definitions:
        sid = str(item.get("sphere_id") or "").upper()
        if sid in counts:
            counts[sid] += 1
    spheres_payload = [
        {
            "letter": s.letter,
            "slug": s.slug,
            "english_name": s.english_name,
            "polish_title": s.polish_title,
            "section_filename": f"03_{s.letter.lower()}_{s.slug}.md",
            "triage_key": s.triage_key,
            "fact_category": s.fact_category,
            "criteria_count": counts[s.letter],
        }
        for s in SPHERE_SPECS
    ]
    return {
        "valid_spheres": list(VALID_SPHERES),
        "range_label": SPHERE_RANGE_LABEL,
        "total_criteria": sum(counts.values()),
        "spheres": spheres_payload,
    }
