"""Life Spheres checklist definitions and semantic requirements.

Each sphere's `sphere_name` and activation status are driven by `common.spheres.SPHERE_SPECS`.
To add a new sphere: add its `SphereSpec` in `common/spheres.py` and its criteria list
under `CRITERIA_BY_SPHERE` below. To remove/disable a sphere: remove it from `SPHERE_SPECS`.
"""

from typing import Dict, List, Set, Tuple

from common.spheres import SPHERE_SPECS

VALID_STATUSES = {"pending", "completed", "no_data", "not_applicable"}
RESOLVED_STATUSES = {"completed", "no_data", "not_applicable"}

# Tuple format: (item_id, category, sub_item, description, is_mandatory_semantic)
CriterionTuple = Tuple[str, str, str, str, bool]

CRITERIA_BY_SPHERE: Dict[str, List[CriterionTuple]] = {
    "A": [
        (
            "soc_authentic_vs_superficial", "Friendship Dynamics",
            "Authentic Friends vs. Superficial Contacts",
            "Does the subject possess a genuine inner circle of close, trusted confidants, or are social contacts primarily superficial acquaintances, coworkers, or online gaming contacts?",
            False,
        ),
        (
            "soc_cadence_frequency", "Social Cadence & Interaction Modes",
            "Social Cadence & Meeting Frequency",
            "How often do they actually meet friends offline in real life? Are offline hangouts routine, sporadic, or actively avoided in favor of digital-only exchanges?",
            False,
        ),
        (
            "soc_shared_activities", "Social Cadence & Interaction Modes",
            "Shared Social Activities",
            "How do they spend shared time? (House gatherings, dining/pubs, shared gaming, sports, artistic/intellectual discussions, or mutual venting).",
            False,
        ),
        (
            "soc_altruism_helping", "Prosocial Stance & Altruism",
            "Altruism & Helping Others (Prosocial Stance)",
            "Do they genuinely enjoy helping others, offering spontaneous assistance, time, advice, or practical aid? Is their helpfulness selfless and empathic, or transactional (expecting payback), driven by a savior/caretaker complex, or avoided altogether?",
            True,
        ),
        (
            "soc_paradigm_boundaries", "Friendship Boundaries & Relational Posture",
            "Friendship Paradigm & Boundaries",
            "Do they view friends as authentic confidants, an admiring audience, or utilitarian assets? Do they maintain an exclusive inner circle while keeping others at arm's length?",
            True,
        ),
        (
            "soc_loyalty_doorslamming", "Relational Ruptures & Repair",
            "Loyalty vs. Door-Slamming",
            "Do they repair relational fractures, or do they permanently sever ties (door-slam) upon the first perceived disloyalty or slight?",
            True,
        ),
        (
            "soc_envy_compersion_confidentiality", "Peer Comparisons & Discretion",
            "Envy vs. Compersion & Confidentiality",
            "How do they react to peers' achievements? Genuine pride vs. passive-aggressive minimization, envy, or anxious comparison. Do they guard secrets faithfully or instrumentalize gossip?",
            True,
        ),
        (
            "soc_personal_creed_and_boundaries", "Personal Life Creed & Boundaries",
            "Personal Creed & Interpersonal Boundaries",
            "Non-negotiable personal life rules and boundaries: stances on lending money to friends, radical honesty vs. diplomatic tact, loyalty expectations, punctuality, and personal ethics in social interactions.",
            True,
        ),
    ],
    "B": [
        (
            "prof_work_ethic", "Work Ethic & Diligence",
            "Work Ethic & Diligence (Hard Worker vs. Slacker)",
            "Are they a conscientious grinder/workaholic ('pracuś'), driven by perfectionism and duty, or do they slack off ('obijanie się'), procrastinate, coast, or do the bare minimum?",
            True,
        ),
        (
            "prof_ambitions_declared", "Aspirations, Ambitions & Plan Execution Track Record",
            "Declared Ambitions",
            "What scale of ambition do they articulate (career pivots, startups, creative works, degrees, relocations)?",
            True,
        ),
        (
            "prof_ambitions_followthrough", "Aspirations, Ambitions & Plan Execution Track Record",
            "Follow-Through vs. Phantom Declarations",
            "Over the longitudinal timeline, do they systematically execute declared plans, hit milestones, and follow through, OR do ambitious declarations evaporate into empty words, perpetual postponement, and wishful thinking?",
            True,
        ),
        (
            "prof_ambitions_unfulfilled", "Aspirations, Ambitions & Plan Execution Track Record",
            "Specific Unfulfilled Ambitions & Abandoned Goals (The Catalogue of Unrealized Dreams)",
            "Explicitly identify, itemize, and name concrete unfulfilled ambitions, abandoned ventures, uncompleted qualifications/degrees, dropped projects, or deferred life paths (exact envisioned ambition, date declared, stall stage, true blocker, psychic wound vs mature mourning).",
            True,
        ),
        (
            "prof_coping_failure", "Aspirations, Ambitions & Plan Execution Track Record",
            "Coping with Failure & Rationalization",
            "How do they handle stalled projects or unrealized dreams? Mature self-reflection and realistic recalibration vs. externalized blame (blaming systems, bosses, bad timing) and rationalization.",
            True,
        ),
        (
            "prof_team_vs_lone_wolf", "Professional Collaboration",
            "Team Player vs. Lone Wolf",
            "Are they cooperative and supportive in group endeavors, or individualistic, territorial, or resistant to shared ownership and teamwork?",
            True,
        ),
        (
            "prof_authority_relations", "Professional Collaboration",
            "Authority Relations & Hierarchy Stance",
            "Respect for meritocratic leadership vs. knee-jerk defiance, submissiveness, cynical contempt for hierarchy, or impostor syndrome.",
            True,
        ),
        (
            "prof_money_attitude", "Financial Psychology & Spending Habits",
            "Attitude Toward Money & Financial Sovereignty",
            "Is money viewed as existential safety, scorecard of self-worth, an instrument of autonomy, or an object of chronic anxiety? Stance on long-term financial sovereignty, private capital accumulation, and self-reliance vs. state welfare.",
            True,
        ),
        (
            "prof_frugality_vs_lavishness", "Financial Psychology & Spending Habits",
            "Frugality vs. Lavishness / Extravagance (Oszczędność vs. Rozrzutność)",
            "Calculated, restrictive saver vs. impulsive, lavish spender. Do they indulge in higher-end lifestyle spending or show extreme frugality, guilt, or anxiety when spending money?",
            True,
        ),
        (
            "prof_premium_vs_budget", "Financial Psychology & Spending Habits",
            "Appetite for Premium vs. Budget Goods",
            "Preference for expensive, flagship consumer electronics and branded items (smartphones, premium gadgets, designer goods) vs. deliberate satisfaction with economical, functional, cheaper alternatives.",
            True,
        ),
        (
            "prof_budgeting_dynamics", "Financial Psychology & Spending Habits",
            "Everyday Budgeting, Debt & Capital Strategy",
            "How do they handle everyday budgeting, luxury purchases, debts, investments, inflation hedges, private retirement accumulation, and financial independence vs. reliance on external aid?",
            True,
        ),
    ],
    "C": [
        (
            "world_political_orientation", "Socio-Political Beliefs & Civic Orientation",
            "Doctrinal & Partisan Orientation",
            "Explicit political stance (conservative, liberal, libertarian, left-wing, centrist, or apolitical/disillusioned), stance on governance, civic duties, and societal order.",
            True,
        ),
        (
            "world_political_figures", "Socio-Political Beliefs & Civic Orientation",
            "Sympathies Toward Political Figures & Movements",
            "Stance toward specific political leaders, candidates, or political movements discussed in the archive (admiration, revulsion, or reflective neutrality).",
            True,
        ),
        (
            "world_civic_motivations", "Socio-Political Beliefs & Civic Orientation",
            "Civic & Electoral Motivations",
            "What drives their voting decisions or civic behavior? (Programmatic ideology vs. affective/emotional impulses, e.g. voting out of sympathy or pity vs. civic duty vs. cynical disengagement).",
            True,
        ),
        (
            "world_nations_nationalities", "Socio-Political Beliefs & Civic Orientation",
            "Stance Toward Nations & Nationalities",
            "Attitudes toward specific countries, foreign cultures, and nationalities (curiosity, warmth, cosmopolitanism vs. prejudice, skepticism, or ethnocentric distance).",
            True,
        ),
        (
            "world_discrimination_racism", "Socio-Political Beliefs & Civic Orientation",
            "Ethical Stance on Discrimination & Racism",
            "Evaluation of prejudice, discrimination, xenophobia, or racism (does the subject express or tolerate ethnic stereotyping, or actively uphold egalitarianism, fairness, and cultural tolerance?).",
            True,
        ),
        (
            "world_geopolitical_alignments", "Socio-Political Beliefs & Civic Orientation",
            "Geopolitical & Cultural Alignments",
            "Positioning regarding international conflicts, cultural sovereignty, and religious/ethnic solidarity.",
            True,
        ),
        (
            "world_political_tolerance", "Socio-Political Beliefs & Civic Orientation",
            "Boundary Maintenance in Political Debates",
            "Tolerance when interlocutors express opposing political or ideological views (collaborative pluralism vs. rigid boundary setting, e.g. demanding mutual respect and non-imposition vs. relational rupture).",
            True,
        ),
        (
            "world_tech_ai_posture", "Attitude Toward AI & Modern Technology",
            "AI & Tech Posture",
            "Are they enthusiastic early adopters, pragmatic utilitarians, philosophical skeptics, or indifferent/uninterested in modern tech trends?",
            True,
        ),
        (
            "world_tech_reaction_innovations", "Attitude Toward AI & Modern Technology",
            "Reaction to Introduced Tools & Innovations",
            "When an interlocutor recommends or introduces a new digital tool, software, or technology, does the subject show curiosity and try it, or do they simply show a lack of interest, shrug it off, or prefer familiar routines?",
            True,
        ),
        (
            "world_tech_practical_usage", "Attitude Toward AI & Modern Technology",
            "Practical Digital Tool Usage",
            "How do they actually utilize digital infrastructure? (Advanced workflows and intellectual exploration vs. purely basic communication, administrative utilities, and low-friction mobile games).",
            True,
        ),
        (
            "world_cognitive_debate_style", "Cognitive Style & Epistemology",
            "Cognitive Style in Debate",
            "Do they lean on empirical evidence and formal logic, or emotional appeal and moral superiority? Do they respect ideological opponents or dehumanize them?",
            True,
        ),
        (
            "world_socio_economic_and_civic_order", "Socio-Economic & Institutional Order",
            "Socio-Economic Philosophy, Taxation & Pension Systems",
            "Comprehensive socio-economic philosophy and stance on state institutions: (1) Taxation & fiscal burden (attitudes toward high vs. low taxes, flat vs. progressive taxation, tax avoidance vs. civic duty, taxes as theft vs. necessary contribution); (2) Pension systems & retirement security (civic/universal pensions vs. private capital accumulation vs. state ZUS systems, retirement age, reliance on state vs. self-reliance); (3) Economic order & state role (free market capitalism vs. social safety net/welfare state 'socjal', state paternalism, wealth redistribution vs. individual meritocracy); (4) Institutional trust (cynicism vs. respect toward public administration, legal systems, and civic obligations).",
            True,
        ),
    ],
    "D": [
        (
            "fam_parental_imprints", "Family Roots & Parental Imprints",
            "Parental Imprints",
            "Mother and father archetypes; presence of conditional love, harsh discipline, emotional neglect, or overprotection.",
            True,
        ),
        (
            "fam_sibling_parentification", "Family Roots & Parental Imprints",
            "Sibling Dynamics & Parentification",
            "Were they forced to take on adult caretaker roles prematurely? Sibling relationships and burdens.",
            True,
        ),
        (
            "fam_generational_traps", "Family Roots & Parental Imprints",
            "Generational Traps",
            "Did they witness an entrapped or unhappy parental marriage? How does this dictate their fear of commitment?",
            True,
        ),
        (
            "fam_domestic_order_chaos", "Approach to Domestic Order & Living Space",
            "Orderliness vs. Chaos",
            "Meticulous cleanliness and structured minimalism vs. high clutter tolerance, disorganization, or chronic mess.",
            False,
        ),
        (
            "fam_domestic_mirror", "Approach to Domestic Order & Living Space",
            "Domestic Environment as Psychological Mirror",
            "How does their living space reflect their internal state? (E.g. compulsive cleaning as a stress-relief mechanism vs. neglecting environment during depressive/overwhelmed episodes).",
            True,
        ),
    ],
    "E": [
        (
            "rom_relational_history", "Romantic History & Archetypes",
            "Relational History & Archetypes",
            "Tracing romantic partners, breakups, betrayals, and formative lessons across the timeline.",
            True,
        ),
        (
            "rom_intimacy_ceilings", "Intimacy Dynamics",
            "Intimacy Ceilings & Push-Pull Dynamics",
            "At what point does closeness trigger defensive anxiety or deactivating maneuvers?",
            True,
        ),
        (
            "rom_conflict_resolution", "Intimacy Dynamics",
            "Conflict Resolution in Romance",
            "Reconnection and repair attempts vs. emotional stonewalling, scorekeeping, or dramatic exits.",
            True,
        ),
        (
            "rom_dating_and_gender_norms", "Dating Etiquette & Gender Dynamics",
            "Dating Etiquette & Gender Norms",
            "Declared beliefs and behavioral norms in romantic dating: stances on who pays on dates (splitting bills vs. chivalry), gender role expectations, dating etiquette, initiation, and relationship power dynamics.",
            True,
        ),
    ],
    "F": [
        (
            "leis_free_time_hobbies", "Free Time & Hobbies",
            "Free Time & Hobbies (Restoration Modes)",
            "How do they actively choose to spend discretionary time? Passive consumption (scrolling, streaming) vs. active passions (gaming, reading, creative arts, physical sports, technical tinkering, solo contemplation).",
            False,
        ),
        (
            "leis_sports_exercise_habits", "Sports & Physical Activity",
            "Exercise Habits & Preferences",
            "Do they practice sports or physical training (gym, running, swimming, cycling, team sports, martial arts, fitness classes)? Do they follow/watch sports as a spectator?",
            False,
        ),
        (
            "leis_sports_function_culture", "Sports & Physical Activity",
            "Function of Physical Culture",
            "Is exercise a discipline, a stress-relief mechanism, an aesthetic body-image drive, or do they express active aversion/apathy toward physical exertion (sedentary lifestyle)?",
            False,
        ),
        (
            "leis_vacation_style_structure", "Vacation & Holiday Style",
            "Style & Structure",
            "How do they spend vacations and time off? Rigidly planned itineraries vs. spontaneous drifting; resort comfort vs. adventurous exploration; traveling solo vs. with partners/friends.",
            False,
        ),
        (
            "leis_vacation_decompression", "Vacation & Holiday Style",
            "Psychological Decompression",
            "Can they genuinely unplug from work and duties, or do they carry anxiety and hyper-vigilance into their time off?",
            False,
        ),
        (
            "leis_travel_drivers", "Travel Motivations & Modus Operandi",
            "Travel Drivers & Motivations",
            "Driven by cultural curiosity, escape from routine, wanderlust, romantic getaways, or staying grounded as a committed homebody.",
            False,
        ),
        (
            "leis_travel_pattern", "Travel Motivations & Modus Operandi",
            "Travel Pattern",
            "Domestic getaways vs. international travel, high-frequency nomadism vs. rare, carefully curated journeys.",
            False,
        ),
        (
            "leis_animals_pet_ownership", "Relationship with Animals & Pets",
            "Pet Ownership & Affection",
            "Do they have pets (dogs, cats, etc.), desire pets, or avoid them?",
            False,
        ),
        (
            "leis_animals_empathy_bond", "Relationship with Animals & Pets",
            "Emotional Bond & Empathy",
            "How do they interact with and talk about animals? Animal empathy serves as a potent window into their instinctual warmth, capacity for unconditional care, or sensory/cleanliness boundaries.",
            False,
        ),
        (
            "leis_lifestyle_quirks_and_tastes", "Lifestyle Quirks, Tastes & Daily Idiosyncrasies",
            "Lifestyle Quirks, Consumption Habits & Pet Peeves",
            "Distinct consumer preferences, culinary and dietary tastes (e.g. favorite foods, everyday dishes, specific cuisines, dietary habits), clothing and comfort standards (e.g. aversion to formal wear/jeans vs. loungewear), daily rituals, and prominent pet peeves (minor irritations that trigger disproportional annoyance).",
            True,
        ),
    ],
    "G": [
        (
            "health_physical_conditions", "Physical Health & Medical History",
            "Physical Conditions, Surgeries & Pain",
            "Explicitly disclosed physical illnesses, surgeries, hospitalizations, chronic pain, injuries, or medical episodes.",
            False,
        ),
        (
            "health_medical_autonomy", "Physical Health & Medical History",
            "Medical Help-Seeking, Self-Reliance & Adherence",
            "How do they manage treatment, medication, and medical advice? Prompt doctor visits and adherence vs. delaying care, minimizing symptoms, self-medicating, or dismissing external advice.",
            True,
        ),
        (
            "health_somatics_sleep", "Somatics, Sleep & Energy Regulation",
            "Sleep Patterns, Fatigue & Somatic Signals",
            "Disclosed sleep hygiene, insomnia/hypersomnia, circadian shifts, physical exhaustion, tension, appetite changes, or bodily stress symptoms.",
            False,
        ),
        (
            "health_stress_trauma_coping", "Stress Regulation & Traumatic Coping",
            "Acute Stress, Breakdowns & Recovery Coping",
            "How do they react to severe medical, emotional, or life crises? Stoic endurance, humor/deflection, hyper-control, acute panic/crying, or withdrawal.",
            True,
        ),
        (
            "health_mental_wellbeing", "Mental Health & Clinical Disclosures",
            "Explicit Mental Health & Therapy Disclosures",
            "Strictly first-person disclosed psychiatric/psychological diagnoses, therapy, burnout, panic episodes, or prescribed treatments (never inferred without direct disclosure).",
            True,
        ),
        (
            "health_substances_and_habits", "Health Habits & Substances",
            "Substances, Stimulants & Self-Care Boundaries",
            "Attitudes toward painkillers, caffeine, nicotine, alcohol, or other substances, and everyday physical self-neglect vs. protective self-care.",
            False,
        ),
    ],
}


def _build_definitions() -> Tuple[List[Dict[str, str]], Set[str]]:
    """Compile checklist definitions and mandatory semantic items for active spheres."""
    definitions: List[Dict[str, str]] = []
    semantic_items: Set[str] = set()
    for spec in SPHERE_SPECS:
        items = CRITERIA_BY_SPHERE.get(spec.letter)
        if not items:
            raise ValueError(
                f"Active sphere '{spec.letter}' in common.spheres.SPHERE_SPECS has no criteria in CRITERIA_BY_SPHERE."
            )
        for item_id, category, sub_item, description, is_semantic in items:
            definitions.append({
                "item_id": item_id,
                "sphere_id": spec.letter,
                "sphere_name": spec.english_name,
                "category": category,
                "sub_item": sub_item,
                "description": description,
            })
            if is_semantic:
                semantic_items.add(item_id)
    return definitions, semantic_items


CHECKLIST_DEFINITIONS, MANDATORY_SEMANTIC_ITEMS = _build_definitions()
