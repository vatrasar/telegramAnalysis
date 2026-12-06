"""System-1 Multi-Label Fact Router & Multi-Value Sphere/Target-Agent Helpers.

Automatically assigns each persisted fact to ALL applicable life spheres (A-G)
and ALL applicable downstream targets (life-sphere-<letter> + chapter-drafter-*)
using a single OpenRouter Decisions API call (12 binary `noul` questions).
"""

import re
import sys
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from common.config import get_api_key, load_config
from common.spheres import SPHERE_BY_LETTER, SPHERE_SPECS, VALID_SPHERES_SET

FACT_SPHERE_THRESHOLD = 0.55
FACT_TARGET_THRESHOLD = 0.55

CHAPTER_TARGET_SPECS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "target_dossier",
        "chapter-drafter-dossier",
        "01_dossier",
        "Does this fact establish core biographical identity, occupation, demographics, or a central psychological thesis for the executive dossier?",
    ),
    (
        "target_timeline",
        "chapter-drafter-timeline",
        "02_a_timeline",
        "Does this fact document a dated life milestone, turning point, crisis, surgery, move, or chronological biographical event?",
    ),
    (
        "target_attachment_ocean",
        "chapter-drafter-attachment",
        "04_attachment_ocean",
        "Does this fact provide behavioral evidence of attachment style (secure/anxious/avoidant), Big Five (OCEAN) personality traits, or relational patterns?",
    ),
    (
        "target_defenses",
        "chapter-drafter-defenses",
        "05_reliability_and_defenses",
        "Does this fact reveal psychological defense mechanisms (humor, intellectualization, deflection), cognitive blind spots, or a gap between declarations and behavior?",
    ),
    (
        "target_playbook",
        "chapter-drafter-playbook",
        "06_tactical_playbook",
        "Does this fact reveal emotional triggers, red buttons, de-escalation patterns, communication do's and don'ts, or boundary enforcement?",
    ),
)

CHAPTER_KEY_TO_TARGET_AGENT: Dict[str, str] = {
    chapter_key: agent_id for _, agent_id, chapter_key, _ in CHAPTER_TARGET_SPECS
}


def parse_sphere_tags(raw: Optional[str]) -> List[str]:
    """Parse single or comma/space-separated sphere letters into sorted unique valid letters."""
    if not raw:
        return []
    tokens = re.split(r"[\s,|]+", str(raw).strip().upper())
    found = {tok for tok in tokens if tok in VALID_SPHERES_SET}
    return sorted(found)


def format_sphere_tags(letters: Iterable[str]) -> Optional[str]:
    """Format sphere letters as canonical sorted CSV (e.g. 'B,G') or None if empty."""
    cleaned = sorted({str(x).strip().upper() for x in letters if str(x).strip().upper() in VALID_SPHERES_SET})
    return ",".join(cleaned) if cleaned else None


def merge_sphere_tags(*raw_values: Optional[str]) -> Optional[str]:
    """Union multiple single/CSV sphere strings into one canonical sorted CSV."""
    merged: List[str] = []
    for val in raw_values:
        merged.extend(parse_sphere_tags(val))
    return format_sphere_tags(merged)


def sphere_matches(raw_sphere_id: Optional[str], wanted_letter: str) -> bool:
    """Return True if wanted_letter is present in single or CSV raw_sphere_id."""
    wanted = (wanted_letter or "").strip().upper()
    if not wanted:
        return False
    return wanted in parse_sphere_tags(raw_sphere_id)


def sql_sphere_match_clause(col_expr: str) -> str:
    """SQLite predicate matching a single sphere letter inside single or CSV sphere_id."""
    return f"(',' || replace(upper(coalesce({col_expr}, '')), ' ', '') || ',') LIKE ?"


def sql_sphere_match_param(letter: str) -> str:
    """SQLite LIKE parameter paired with sql_sphere_match_clause."""
    return f"%,{(letter or '').strip().upper()},%"


def parse_target_agents(raw: Optional[str]) -> List[str]:
    """Parse single or comma-separated target_agent strings into sorted unique lowercase IDs."""
    if not raw:
        return []
    tokens = re.split(r"[\s,|]+", str(raw).strip().lower())
    return sorted({tok for tok in tokens if tok})


def format_target_agents(agents: Iterable[str]) -> str:
    """Format target agent IDs as canonical sorted CSV."""
    cleaned = sorted({str(a).strip().lower() for a in agents if str(a).strip()})
    return ",".join(cleaned)


def merge_target_agents(*raw_values: Optional[str]) -> str:
    """Union multiple single/CSV target_agent strings into one canonical sorted CSV."""
    merged: List[str] = []
    for val in raw_values:
        merged.extend(parse_target_agents(val))
    return format_target_agents(merged)


def sql_target_agent_match_clause(col_expr: str) -> str:
    """SQLite predicate matching a target_agent ID inside single or CSV target_agent."""
    return f"(',' || replace(lower(coalesce({col_expr}, '')), ' ', '') || ',') LIKE ?"


def sql_target_agent_match_param(agent: str) -> str:
    """SQLite LIKE parameter paired with sql_target_agent_match_clause."""
    return f"%,{(agent or '').strip().lower()},%"


def build_fact_routing_questions() -> Dict[str, Any]:
    """Programmatically build binary `noul` questions for all spheres and chapter targets."""
    questions: Dict[str, Any] = {}
    for spec in SPHERE_SPECS:
        questions[f"sphere_{spec.letter.lower()}"] = {
            "type": "noul",
            "instructions": (
                f"Does this fact provide substantive evidence relevant to Life Sphere {spec.letter} "
                f"({spec.english_name})? {spec.triage_instructions}"
            ),
        }
    for q_key, _, _, instr in CHAPTER_TARGET_SPECS:
        questions[q_key] = {"type": "noul", "instructions": instr}
    return questions


def route_fact_with_system1(
    fact_summary: str,
    quotes: Optional[List[Dict[str, Any]]] = None,
    category: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    decider_fn: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Classify a fact into all applicable spheres (A-G) and target agents via System-1."""
    config = load_config()
    resolved_model = (model or config.get("triage_model") or "").strip()
    if decider_fn is None and not resolved_model:
        raise ValueError("Missing triage_model in config/embeddings_config.json")

    resolved_key = api_key or get_api_key() or config.get("api_key")
    if decider_fn is None and (not resolved_key or "YOUR_OPENROUTER_API_KEY" in str(resolved_key)):
        print("[FALLBACK] Missing OpenRouter API key; skipping System-1 multi-label fact routing.", file=sys.stderr)
        return {"routed": False, "fallback_notice": "missing_api_key"}

    state_lines = [
        "DISCOVERED PSYCHOLOGICAL FACT:",
        f"- Summary: {fact_summary.strip()}",
    ]
    if category:
        state_lines.append(f"- Category hint: {category}")
    if quotes:
        state_lines.append("- Evidence Quotes:")
        for q in quotes[:3]:
            q_text = str(q.get("verbatim_quote") or q.get("quote") or "").strip()
            q_id = q.get("msg_id") or q.get("anchor_msg_id") or ""
            if q_text:
                state_lines.append(f"  * [#{q_id}] {q_text[:180]}")

    state_str = "\n".join(state_lines)
    questions = build_fact_routing_questions()

    if decider_fn is not None:
        answers = decider_fn(state_str, questions)
    else:
        from .fact_corroboration_decider import _call_decisions_api
        answers = _call_decisions_api(state_str, questions, resolved_key, resolved_model)

    scores: Dict[str, float] = {}
    matched_spheres: List[str] = []
    best_sphere: Optional[str] = None
    best_sphere_score = -1.0

    for spec in SPHERE_SPECS:
        q_key = f"sphere_{spec.letter.lower()}"
        ans = answers.get(q_key, {})
        val = round(float(ans.get("noul", ans.get("probability", 0.0))), 3)
        scores[q_key] = val
        if val >= FACT_SPHERE_THRESHOLD:
            matched_spheres.append(spec.letter)
        if val > best_sphere_score:
            best_sphere_score = val
            best_sphere = spec.letter

    matched_chapters: List[str] = []
    best_chapter_key: Optional[str] = None
    best_chapter_score = -1.0

    for q_key, agent_id, chapter_key, _ in CHAPTER_TARGET_SPECS:
        ans = answers.get(q_key, {})
        val = round(float(ans.get("noul", ans.get("probability", 0.0))), 3)
        scores[q_key] = val
        if val >= FACT_TARGET_THRESHOLD:
            matched_chapters.append(agent_id)
        if val > best_chapter_score:
            best_chapter_score = val
            best_chapter_key = chapter_key

    sphere_targets = [f"life-sphere-{s.lower()}" for s in matched_spheres]
    all_targets = parse_target_agents(",".join(sphere_targets + matched_chapters))
    sphere_id = format_sphere_tags(matched_spheres)
    target_agent = format_target_agents(all_targets)

    if matched_spheres and best_sphere in SPHERE_BY_LETTER:
        primary_category = SPHERE_BY_LETTER[best_sphere].fact_category
    elif best_chapter_key == "02_a_timeline":
        primary_category = "biography_timeline"
    elif best_chapter_key == "04_attachment_ocean":
        primary_category = "personality_ocean"
    elif best_chapter_key == "05_reliability_and_defenses":
        primary_category = "psychodynamics"
    elif best_chapter_key == "06_tactical_playbook":
        primary_category = "operational_playbook"
    else:
        primary_category = "general_finding"

    return {
        "routed": True,
        "spheres": matched_spheres,
        "sphere_id": sphere_id,
        "target_agents": all_targets,
        "target_agent": target_agent,
        "primary_category": primary_category,
        "scores": scores,
    }
