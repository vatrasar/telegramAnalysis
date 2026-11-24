"""Multi-label life sphere, section, and subsection questions and answer parsing for System-1 triage."""

import json
from typing import Dict, Any, List, Set

from checklist_engine.spheres_def import CHECKLIST_DEFINITIONS

# Coarse sphere-level questions (A-F) preserved alongside granular subsection questions
SPHERE_DEFINITIONS: Dict[str, Dict[str, str]] = {
    "A": {
        "name": "sphere_a_social",
        "instructions": (
            "Does this thread contain substantive behavioral evidence regarding friendships, "
            "social circle, meeting friends, loyalty vs doorslamming, envy, or altruism?"
        )
    },
    "B": {
        "name": "sphere_b_career_money",
        "instructions": (
            "Does this thread contain substantive behavioral evidence regarding work ethic, "
            "career ambitions, unfulfilled dreams, attitude to money, frugality vs lavishness, or budgeting?"
        )
    },
    "C": {
        "name": "sphere_c_worldview_tech",
        "instructions": (
            "Does this thread contain substantive behavioral evidence regarding politics, "
            "ideology, ethics/tolerance, racism/discrimination, tech/AI posture, or socio-economic order?"
        )
    },
    "D": {
        "name": "sphere_d_family_domestic",
        "instructions": (
            "Does this thread contain substantive behavioral evidence regarding parents, "
            "childhood imprints, siblings, apartment cleanliness, or domestic environment?"
        )
    },
    "E": {
        "name": "sphere_e_romantic",
        "instructions": (
            "Does this thread contain substantive behavioral evidence regarding romantic partners, "
            "exes, dating etiquette/norms, intimacy avoidance, push-pull dynamics, or relationship conflicts?"
        )
    },
    "F": {
        "name": "sphere_f_leisure_lifestyle",
        "instructions": (
            "Does this thread contain substantive behavioral evidence regarding hobbies, "
            "sports, gym/exercise, travel, vacations, pets/animals, or distinct lifestyle quirks?"
        )
    }
}

SUBSECTION_QUESTION_PREFIX = "sub_"


def build_sphere_questions() -> Dict[str, Any]:
    """Generate discrete binary noul questions covering all 6 spheres, 26 sections, and 50 subsections."""
    questions: Dict[str, Any] = {}
    for _, meta in SPHERE_DEFINITIONS.items():
        questions[meta["name"]] = {
            "type": "noul",
            "instructions": meta["instructions"]
        }
    for item in CHECKLIST_DEFINITIONS:
        q_key = f"{SUBSECTION_QUESTION_PREFIX}{item['item_id']}"
        questions[q_key] = {
            "type": "noul",
            "instructions": (
                f"Does this thread contain substantive behavioral evidence regarding "
                f"[{item['category']} — {item['sub_item']}]: {item['description']}"
            )
        }
    return questions


def parse_sphere_answers(answers: Dict[str, Any], threshold: float = 0.60) -> Dict[str, Any]:
    """Parse Decisions API answers into spheres (A-F), sections (category), and subsections (item_id)."""
    sphere_max_scores: Dict[str, float] = {}
    subsection_scores: Dict[str, float] = {}
    covered_spheres: Set[str] = set()
    covered_sections: List[str] = []
    seen_sections: Set[str] = set()
    covered_subsections: List[str] = []

    # 1. Parse coarse sphere-level questions (A-F)
    for letter, meta in SPHERE_DEFINITIONS.items():
        ans = answers.get(meta["name"], {})
        val = round(float(ans.get("noul", ans.get("probability", 0.0))), 3)
        sphere_max_scores[letter] = val
        if val >= threshold:
            covered_spheres.add(letter)

    # 2. Parse granular subsection-level questions (50 subsections -> 26 sections -> 6 spheres)
    for item in CHECKLIST_DEFINITIONS:
        item_id = item["item_id"]
        sphere_id = item["sphere_id"]
        section = item["category"]
        q_key = f"{SUBSECTION_QUESTION_PREFIX}{item_id}"

        if q_key not in answers:
            continue

        ans = answers.get(q_key, {})
        val = float(ans.get("noul", ans.get("probability", 0.0)))
        val_rounded = round(val, 3)
        subsection_scores[item_id] = val_rounded

        if val_rounded > sphere_max_scores.get(sphere_id, 0.0):
            sphere_max_scores[sphere_id] = val_rounded

        if val >= threshold:
            covered_spheres.add(sphere_id)
            covered_subsections.append(item_id)
            if section not in seen_sections:
                seen_sections.add(section)
                covered_sections.append(section)

    covered_spheres_str = ",".join(sorted(covered_spheres))
    covered_subsections_str = ",".join(covered_subsections)

    quote_data = answers.get("key_evidence_quote", {})
    evidence_quote = quote_data.get("span") or quote_data.get("text") or quote_data.get("verbatim") or ""
    span_start = quote_data.get("start_char", quote_data.get("start", None))
    span_end = quote_data.get("end_char", quote_data.get("end", None))

    return {
        "covered_spheres": covered_spheres_str,
        "covered_sections": json.dumps(covered_sections, ensure_ascii=False),
        "covered_subsections": covered_subsections_str,
        "sphere_scores": json.dumps(sphere_max_scores),
        "subsection_scores": json.dumps(subsection_scores),
        "evidence_quote": str(evidence_quote).strip() if evidence_quote else "",
        "evidence_span_start": int(span_start) if span_start is not None else None,
        "evidence_span_end": int(span_end) if span_end is not None else None
    }
