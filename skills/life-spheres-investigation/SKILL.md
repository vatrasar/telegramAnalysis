---
name: life-spheres-investigation
description: >-
  Investigates 6 core life spheres via two-tier delegation, checklist.py management,
  and direct modular chapter section synthesis.
---

# Life Spheres Investigation, Database Checklist & Behavioral Probing Skill

[INVARIANTS: rules 01+02 apply in full — N-5..N+5 audit, attribution/rebuttal/actuation gates, DB-first IPC, handshake <=5 lines/<=150 tokens, no_data legitimacy, pruning, by-catch, cached-anchors, fact-reuse]

---

## 1. Overview, Delegation & Direct Section Synthesis

- [DELEGATION: 2-tier for 6 life spheres (A–F, 50 criteria): `sphere-supervisor` (Step B.3 coordinator: verify Watchdog Gate -> `checklist.py --init` -> spawn 6 parallel `life-sphere-investigator` with `Model: "inherit"` -> route cross-sphere serendipity -> monitor via `python3 project/scripts/checklist.py -C <chat_id> --status` -> enforce gate) -> `life-sphere-investigator` (EXACTLY 1 worker/sphere, 0 sub-workers !FORBID spawning shard subagents)]
- [SCOPE: `--shard-sphere <letter>` + `--facts-for-sphere` + `--inspected-threads` = complete evidentiary scope !FORBID redundant `--semantic` or `-s` searches]
- [SNIPPET-PROTOCOL: REQUIRE inspect assigned `--shard-sphere <letter>` threads in batches <=15 via `scaledown/extract` + SQLite-anchored snippets !FORBID blind `-t <tid>` full dumps]:
  ```bash
  python3 project/scripts/query_chat.py -C <chat_id> -ts <tid_1> <tid_2> ... --sphere <A-F>
  ```
- [ESCALATION: `-t <tid> --force` ONLY per `rules/01` `[CACHED-ANCHORS]` when snippet/cache does not cover the sphere's topic (`coverage: partial` or distinct domain/antecedents unevaluable from `-ts`)]
- [DIRECT-SYNTHESIS: after sphere audit -> resolve SQLite items (`python3 project/scripts/checklist.py -C <chat_id> --update <item_id> --set-status completed --notes "..."`; `--batch-update` for `no_data`) -> immediately write `reports/<chat_id>_sections/03_<sphere_letter>_<sphere_name>.md`]
- [HANDSHAKE: !FORBID chapter drafts/quotes/essays in supervisor message; REQUIRE exact <=5 lines, <=150 tokens template]:
  ```text
  SPHERE AUDIT COMPLETE: Sphere <Letter> (<Name>).
  SQLITE CHECKLIST: <N>/<Total> criteria resolved via checklist.py.
  SECTION WRITTEN: reports/<chat_id>_sections/03_<letter>_<name>.md (<size> KB).
  SERENDIPITY NOTED: <cross-sphere observations noted in DB or 'None'>.
  ```

---

## 2. When to Use

Activate for: Step B.3 audit of 6 Core Life Spheres; scoped `--semantic` / `-s` / `-st` probing on `chat.db`; investigating socio-political beliefs, financial psychology/saving, unfulfilled ambitions, domestic order; managing `checklist.py`; fact-checking lifestyle claims.

---

## 3. The 6 Core Life Spheres (Forensic Probing Criteria & Item Inventory)

Use these detailed criteria and standardized `item_id`s when auditing the archive across foundational domains:

### A. Social Matrix & Friendship Dynamics
- `soc_authentic_vs_superficial` — **Authentic Friends vs. Superficial Contacts:** Does the subject possess a genuine inner circle of close, trusted confidants, or are social contacts primarily superficial acquaintances, coworkers, or online gaming contacts?
- `soc_cadence_frequency` — **Social Cadence & Meeting Frequency:** How often do they actually meet friends offline in real life? Are offline hangouts routine, sporadic, or actively avoided in favor of digital-only exchanges?
- `soc_shared_activities` — **Shared Social Activities:** How do they spend shared time? (House gatherings, dining/pubs, shared gaming, sports, artistic/intellectual discussions, or mutual venting).
- `soc_altruism_helping` — **Altruism & Helping Others (Prosocial Stance):** Do they genuinely enjoy helping others, offering spontaneous assistance, time, advice, or practical aid? Is their helpfulness selfless and empathic, or transactional (expecting payback), driven by a savior/caretaker complex, or avoided altogether?
- `soc_paradigm_boundaries` — **Friendship Paradigm & Boundaries:** Do they view friends as authentic confidants, an admiring audience, or utilitarian assets? Do they maintain an exclusive inner circle while keeping others at arm's length?
- `soc_loyalty_doorslamming` — **Loyalty vs. Door-Slamming:** Do they repair relational fractures, or do they permanently sever ties (*door-slam*) upon the first perceived disloyalty or slight?
- `soc_envy_compersion_confidentiality` — **Envy vs. Compersion & Confidentiality:** How do they react to peers' achievements? Genuine pride vs. passive-aggressive minimization, envy, or anxious comparison. Do they guard secrets faithfully or instrumentalize gossip?
- `soc_personal_creed_and_boundaries` — **Personal Creed & Interpersonal Boundaries:** Non-negotiable personal life rules and boundaries: stances on lending money to friends, radical honesty vs. diplomatic tact, loyalty expectations, punctuality, and personal ethics in social interactions.

---

### B. Professional Sphere, Work Ethic, Ambitions & Financial Psychology
- `prof_work_ethic` — **Work Ethic & Diligence (Hard Worker vs. Slacker):** Are they a conscientious grinder/workaholic ("pracuś"), driven by perfectionism and duty, or do they slack off ("obijanie się"), procrastinate, coast, or do the bare minimum?
- `prof_ambitions_declared` — **Aspirations & Ambitions: Declared Ambitions:** What scale of ambition do they articulate (career pivots, startups, creative works, degrees, relocations)?
- `prof_ambitions_followthrough` — **Aspirations & Ambitions: Follow-Through vs. Phantom Declarations:** Over the longitudinal timeline, do they systematically execute declared plans, hit milestones, and follow through, OR do ambitious declarations evaporate into empty words, perpetual postponement, and wishful thinking?
- `prof_ambitions_unfulfilled` — **Aspirations & Ambitions: Specific Unfulfilled Ambitions & Abandoned Goals (The Catalogue of Unrealized Dreams):**
  - Explicitly identify, itemize, and name the **concrete unfulfilled ambitions, abandoned ventures, uncompleted qualifications/degrees, dropped projects, or deferred life paths** revealed across the archive (e.g. *"wanted to launch a startup but never did"*, *"planned to study abroad"*, *"abandoned writing a book/creative work"*, *"dreamed of switching to medicine/IT but stayed in a safe job"*).
  - For each identified unfulfilled ambition, investigate:
    1. What was the exact envisioned ambition and when was it declared?
    2. At what stage did execution stall or derail?
    3. What was the true blocker (e.g. perfectionist paralysis, fear of public failure, lack of financial runway, loss of novelty, partner/parental discouragement)?
    4. Does it linger as an open psychic wound, a chronic source of melancholy/regret ("what could have been"), or was it maturely mourned and replaced?
- `prof_coping_failure` — **Aspirations & Ambitions: Coping with Failure & Rationalization:** How do they handle stalled projects or unrealized dreams? Mature self-reflection and realistic recalibration vs. externalized blame (blaming systems, bosses, bad timing) and rationalization.
- `prof_team_vs_lone_wolf` — **Team Player vs. Lone Wolf:** Are they cooperative and supportive in group endeavors, or individualistic, territorial, or resistant to shared ownership and teamwork?
- `prof_authority_relations` — **Authority Relations & Hierarchy Stance:** Respect for meritocratic leadership vs. knee-jerk defiance, submissiveness, cynical contempt for hierarchy, or impostor syndrome.
- `prof_money_attitude` — **Financial Psychology: Attitude Toward Money & Financial Sovereignty:** Is money viewed as existential safety, scorecard of self-worth, an instrument of autonomy, or an object of chronic anxiety? Stance on long-term financial sovereignty, private capital accumulation, and building an independent financial fortress vs. relying on state welfare or external support.
- `prof_frugality_vs_lavishness` — **Financial Psychology: Frugality vs. Lavishness / Extravagance (Oszczędność vs. Rozrzutność):** Calculated, restrictive saver vs. impulsive, lavish spender. Do they indulge in higher-end lifestyle spending or show extreme frugality, guilt, or anxiety when spending money?
- `prof_premium_vs_budget` — **Financial Psychology: Appetite for Premium vs. Budget Goods:** Preference for expensive, flagship consumer electronics and branded items (e.g. desire for flagship smartphones, premium gadgets, designer goods) vs. deliberate satisfaction with economical, functional, cheaper alternatives.
- `prof_budgeting_dynamics` — **Financial Psychology: Everyday Budgeting, Debt & Capital Strategy:** How do they handle everyday budgeting, luxury purchases, debts, loans, investments, inflation hedges, private retirement accumulation, and financial obligations toward others?

---

### C. Worldview, Politics & Technology Stance
- `world_political_orientation` — **Socio-Political Beliefs: Doctrinal & Partisan Orientation:** Explicit political stance (conservative, liberal, libertarian, left-wing, centrist, or apolitical/disillusioned), stance on governance, civic duties, and societal order.
- `world_political_figures` — **Socio-Political Beliefs: Sympathies Toward Political Figures & Movements:** Stance toward specific political leaders, candidates, or political movements discussed in the archive (admiration, revulsion, or reflective neutrality).
- `world_civic_motivations` — **Socio-Political Beliefs: Civic & Electoral Motivations:** What drives their voting decisions or civic behavior? (Programmatic ideology vs. affective/emotional impulses, e.g. voting out of sympathy or pity vs. civic duty vs. cynical disengagement).
- `world_nations_nationalities` — **Socio-Political Beliefs: Stance Toward Nations & Nationalities:** Attitudes toward specific countries, foreign cultures, and nationalities (curiosity, warmth, cosmopolitanism vs. prejudice, skepticism, or ethnocentric distance).
- `world_discrimination_racism` — **Socio-Political Beliefs: Ethical Stance on Discrimination & Racism:** Evaluation of prejudice, discrimination, xenophobia, or racism (does the subject express or tolerate ethnic stereotyping, or actively uphold egalitarianism, fairness, and cultural tolerance?).
- `world_geopolitical_alignments` — **Socio-Political Beliefs: Geopolitical & Cultural Alignments:** Positioning regarding international conflicts, cultural sovereignty, and religious/ethnic solidarity.
- `world_political_tolerance` — **Socio-Political Beliefs: Boundary Maintenance in Political Debates:** Tolerance when interlocutors express opposing political or ideological views (collaborative pluralism vs. rigid boundary setting, e.g. demanding mutual respect and non-imposition vs. relational rupture).
- `world_tech_ai_posture` — **Attitude Toward AI & Modern Technology: AI & Tech Posture:** Are they enthusiastic early adopters, pragmatic utilitarians, philosophical skeptics, or indifferent/uninterested in modern tech trends?
- `world_tech_reaction_innovations` — **Attitude Toward AI & Modern Technology: Reaction to Introduced Tools & Innovations:** When an interlocutor recommends or introduces a new digital tool, software, or technology, does the subject show curiosity and try it, or do they simply show a lack of interest, shrug it off, or prefer familiar routines? (Avoid forcing far-fetched psychological diagnoses when a reaction simply reflects standard disinterest).
- `world_tech_practical_usage` — **Attitude Toward AI & Modern Technology: Practical Digital Tool Usage:** How do they actually utilize digital infrastructure? (Advanced workflows and intellectual exploration vs. purely basic communication, administrative utilities, and low-friction mobile games).
- `world_cognitive_debate_style` — **Cognitive Style in Debate:** Do they lean on empirical evidence and formal logic, or emotional appeal and moral superiority? Do they respect ideological opponents or dehumanize them?
- `world_socio_economic_and_civic_order` — **Socio-Economic Philosophy, Taxation & Pension Systems:** Comprehensive institutional and economic philosophy:
  1. **Taxation & Fiscal Burden:** Stance on taxes (high vs. low, flat vs. progressive tax rates, fiscal compliance vs. tax avoidance, viewing taxes as civic contribution vs. state extortion/theft).
  2. **Pension Systems & Retirement Security:** State/ZUS pensions vs. private capital accumulation, civic/universal basic pensions vs. private investments/real estate, retirement age, reliance on the state in old age vs. building personal financial independence.
  3. **Role of the State & Economic Order:** Free market capitalism vs. social safety net / welfare state ("socjal"), state paternalism and interventionism vs. individual deregulation, private property vs. wealth redistribution.
  4. **Institutional Trust:** Cynicism vs. respect toward public administration, legal systems, and civic obligations.

---

### D. Family Roots, Parental Imprints & Domestic Environment
- `fam_parental_imprints` — **Parental Imprints:** Mother and father archetypes; presence of conditional love, harsh discipline, emotional neglect, or overprotection.
- `fam_sibling_parentification` — **Sibling Dynamics & Parentification:** Were they forced to take on adult caretaker roles prematurely? Sibling relationships and burdens.
- `fam_generational_traps` — **Generational Traps:** Did they witness an entrapped or unhappy parental marriage? How does this dictate their fear of commitment?
- `fam_domestic_order_chaos` — **Approach to Domestic Order: Orderliness vs. Chaos:** Meticulous cleanliness and structured minimalism vs. high clutter tolerance, disorganization, or chronic mess.
- `fam_domestic_mirror` — **Approach to Domestic Order: Domestic Environment as Psychological Mirror:** How does their living space reflect their internal state? (E.g. compulsive cleaning as a stress-relief mechanism vs. neglecting environment during depressive/overwhelmed episodes).

---

### E. Romantic Attachment & Relational Patterns
- `rom_relational_history` — **Relational History & Archetypes:** Tracing romantic partners, breakups, betrayals, and formative lessons across the timeline.
- `rom_intimacy_ceilings` — **Intimacy Ceilings & Push-Pull Dynamics:** At what point does closeness trigger defensive anxiety or deactivating maneuvers?
- `rom_conflict_resolution` — **Conflict Resolution in Romance:** Reconnection and repair attempts vs. emotional stonewalling, scorekeeping, or dramatic exits.
- `rom_dating_and_gender_norms` — **Dating Etiquette & Gender Norms:** Declared beliefs and behavioral norms in romantic dating: stances on who pays on dates (splitting bills vs. chivalry), gender role expectations, dating etiquette, initiation, and relationship power dynamics.

---

### F. Leisure, Sports, Travel, Vacations & Relationship with Animals
- `leis_free_time_hobbies` — **Free Time & Hobbies (Restoration Modes):** How do they actively choose to spend discretionary time? Passive consumption (scrolling, streaming) vs. active passions (gaming, reading, creative arts, physical sports, technical tinkering, solo contemplation).
- `leis_sports_exercise_habits` — **Sports & Physical Activity: Exercise Habits & Preferences:** Do they practice sports or physical training (gym, running, swimming, cycling, team sports, martial arts, fitness classes)? Do they follow/watch sports as a spectator?
- `leis_sports_function_culture` — **Sports & Physical Activity: Function of Physical Culture:** Is exercise a discipline, a stress-relief mechanism, an aesthetic body-image drive, or do they express active aversion/apathy toward physical exertion (sedentary lifestyle)?
- `leis_vacation_style_structure` — **Vacation & Holiday Style: Style & Structure:** How do they spend vacations and time off? Rigidly planned itineraries vs. spontaneous drifting; resort comfort vs. adventurous exploration; traveling solo vs. with partners/friends.
- `leis_vacation_decompression` — **Vacation & Holiday Style: Psychological Decompression:** Can they genuinely unplug from work and duties, or do they carry anxiety and hyper-vigilance into their time off?
- `leis_travel_drivers` — **Travel: Motivations & Drivers:** Driven by cultural curiosity, escape from routine, wanderlust, romantic getaways, or staying grounded as a committed homebody.
- `leis_travel_pattern` — **Travel: Pattern:** Domestic getaways vs. international travel, high-frequency nomadism vs. rare, carefully curated journeys.
- `leis_animals_pet_ownership` — **Relationship with Animals: Pet Ownership & Affection:** Do they have pets (dogs, cats, etc.), desire pets, or avoid them?
- `leis_animals_empathy_bond` — **Relationship with Animals: Emotional Bond & Empathy:** How do they interact with and talk about animals? Animal empathy serves as a potent window into their instinctual warmth, capacity for unconditional care, or sensory/cleanliness boundaries.
- `leis_lifestyle_quirks_and_tastes` — **Lifestyle Quirks, Culinary Tastes & Pet Peeves:** Distinct consumer preferences, culinary and dietary tastes (e.g. favorite foods, everyday dishes, comfort foods vs. fine dining, specific cuisines), clothing and comfort standards (e.g. aversion to formal wear/jeans vs. loungewear), daily rituals, and prominent pet peeves (minor irritations that trigger disproportional annoyance).

---

## 4. The Database Checklist Manager (`checklist.py`)

[STATUSES: REQUIRE all 50 items transition `pending` -> `completed` | `no_data` | `not_applicable`]
- `pending`: initial / unexamined.
- `completed`: audited + evidence with `[#ID | YYYY-MM-DD]` in `--notes` (from `covered_spheres`, pre-extracted facts, or `-ts`/dialogue audit).
- `no_data`: audited across assigned sphere threads/scoped probes, unmentioned; REQUIRE brief audit rationale in `--notes` (empty `--notes` blocked by gate; documented rationale exits 0).
- `not_applicable`: outside scope.

```bash
# Init:
python3 project/scripts/checklist.py --init -C <chat_id>

# Status:
python3 project/scripts/checklist.py --status -C <chat_id>
python3 project/scripts/query_chat.py --checklist -C <chat_id>

# List:
python3 project/scripts/checklist.py --list -C <chat_id> --filter-status pending
python3 project/scripts/checklist.py --list -C <chat_id> --sphere B --detailed

# Mark COMPLETED:
python3 project/scripts/checklist.py -C <chat_id> --update prof_frugality_vs_lavishness \
  --set-status completed \
  --notes "Documented extreme frugality, buying used tech on OLX, guilt after dining out [#1234 | 2021-03-04]"

# Mark NO_DATA:
python3 project/scripts/checklist.py -C <chat_id> --update leis_sports_exercise_habits \
  --set-status no_data \
  --notes "Audited assigned sphere threads and scoped probes; athletic training not discussed in chat archive."

# Batch NO_DATA:
python3 project/scripts/checklist.py -C <chat_id> --batch-update item1 item2 \
  --set-status no_data --notes "Audited sphere threads; topics unmentioned in chat archive."

# Gate check (Exit 0 = Pass, Exit 1 = Blocked; rejects empty completed notes or unverified no_data):
python3 project/scripts/checklist.py --check -C <chat_id>

# Safety waiver (ad-hoc Q&A / partial tasks):
python3 project/scripts/checklist.py -C <chat_id> --waive --reason "Ad-hoc Q&A task"
python3 project/scripts/query_chat.py -C <chat_id> --waive-checklist --reason "Ad-hoc Q&A task"

# Re-enable:
python3 project/scripts/checklist.py -C <chat_id> --enable
```

---

## 5. Query Toolchain Recipes (`query_chat.py`)

Target DB: `chat.db` (workspace root).

### 5.1 Scoped Semantic Vector Search (`--semantic --sphere <Letter>`) — Targeted Gap-Filling
[SCOPING: Step B.3 `--semantic` REQUIRE `--sphere <Letter>` or `-ts <tids>` !FORBID unconstrained global archive search]

```bash
# Sphere C:
python3 project/scripts/query_chat.py -C <chat_id> --sphere C \
  --semantic "political opinions, voting, attitude towards government policies, taxes, civic duty"

# Sphere B:
python3 project/scripts/query_chat.py -C <chat_id> --sphere B \
  --semantic "saving money, frugal habits, buying second-hand, bargains, guilt when spending, avoiding debt"

# Sphere E:
python3 project/scripts/query_chat.py -C <chat_id> --sphere E \
  --semantic "fear of commitment, deflecting intimacy with humor, emotional avoidance, reluctance to plan future"

# Batch multi-concept (Sphere B):
python3 project/scripts/query_chat.py -C <chat_id> --sphere B \
  --semantic "unfulfilled ambitions, abandoned dreams, deferred projects, regret" \
  --semantic "work ethic, diligence, working overtime vs slacking and procrastination"
```

### 5.2 Lexical Keyword Search (`-s` / `-st`) — Concrete Entities
[LEXICAL: REQUIRE `--sphere <Letter>` or `-ts <tids>` for proper nouns, names, concrete items]

```bash
python3 project/scripts/query_chat.py -C <chat_id> --sphere B -s "OLX OR Allegro OR iPhone"
python3 project/scripts/query_chat.py -C <chat_id> --sphere B -s "studia OR uczelnia" -S "<SenderName>"
python3 project/scripts/query_chat.py -C <chat_id> --sphere F -st "kot OR pies OR schronisko"
```

### 5.3 Context Verification ($N-5 \dots N+5$)
[CONTEXT: rule 01 applies]

```bash
python3 project/scripts/query_chat.py -C <chat_id> -c <message_id>
python3 project/scripts/query_chat.py -C <chat_id> -t <thread_id>
python3 project/scripts/query_chat.py -C <chat_id> -f <message_id> -w 5
```

---

## 6. Probing Workflow & Step-by-Step Procedure

0. **Pre-Extracted Evidence & Inspected Threads:**
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --facts-for-sphere <sphere_letter>
   python3 project/scripts/query_chat.py -C <chat_id> --inspected-threads --sphere <sphere_letter>
   ```
   Integrate verified quotes/facts into `checklist.py`; skip raw re-reads if sufficient. If `coverage: partial` or the sphere's topic is NOT covered by cached facts, use `-ts` first, escalating to `-t <tid> --force` only per `rules/01` `[CACHED-ANCHORS]`.
1. **Init Checklist:** `python3 project/scripts/checklist.py --init -C <chat_id>`.
2. **Audit Pre-Mapped Sphere Threads:** `query_chat.py -C <chat_id> --shard-sphere <letter>` -> inspect in batches <=15 via `query_chat.py -C <chat_id> -ts <tid_1> <tid_2> ... --sphere <letter>`.
3. **Scoped Gap-Filling (only if sphere volume requires narrowing):** `--sphere <letter> --semantic "<criteria description>"` or `--sphere <letter> -s "<proper noun>"` `!FORBID global cross-sphere hunting`.
4. **Context Audit ($N-5 \dots N+5$):** `-c <id>`, `-f <id> -w 5`, or `-ts <thread_id>`; apply rule 01 3-point audit.
5. **Update SQLite:** evidence -> `completed` + `[#ID | YYYY-MM-DD]` in `--notes`; unmentioned -> `no_data` + examined sphere threads in `--notes` (`--batch-update` for multiple).
6. **Direct Chapter Section Synthesis:** immediately write `reports/<chat_id>_sections/03_<sphere_letter>_<sphere_name>.md` with `[#ID | YYYY-MM-DD]` quotes, diagnostic analysis, behavioral patterns, and unfulfilled ambitions.
7. **Gate Check:** `python3 project/scripts/checklist.py --check -C <chat_id>` -> REQUIRE exit 0 before Step B.5.

---

## 7. Verification Checklist

- [ ] `checklist.py --init` run & System-1 triaged threads + pre-extracted facts consulted for sphere?
- [ ] Targeted scoped semantic/lexical queries run for remaining evidentiary gaps?
- [ ] All `completed` items have anchored `[#ID | YYYY-MM-DD]` evidence in `--notes`; all `no_data` items have audit notes?
- [ ] `python3 project/scripts/checklist.py --check -C <chat_id>` exits 0?
- [ ] Rule 01 epistemic checks satisfied (N-5..N+5 audit, speaker disambiguation, `[#ID | YYYY-MM-DD]` grounding, `no_data` spheres omitted without placeholders)?
