---
name: life-spheres-investigation
description: >-
  Investigates 6 core life spheres via two-tier delegation, checklist.py management,
  and direct modular chapter section synthesis.
---

# Life Spheres Investigation, Database Checklist & Behavioral Probing Skill

This skill defines the operational workflow, two-tier delegation structure, forensic probing criteria, database checklist management, bilingual search vocabulary, and direct chapter section synthesis used to investigate longitudinal chat logs across foundational life spheres.

---

## 1. Overview, Delegation & Direct Section Synthesis

Longitudinal chat archives contain rich behavioral evidence across 6 life spheres (50 standardized criteria). To conduct a thorough, high-throughput investigation without context exhaustion or stranded findings:

1. **Two-Tier Delegation Structure:**
   - **Sphere Supervisor (`sphere-supervisor`):** Autonomously coordinates Step B.3, verifies the Watchdog Gate, initializes `checklist.py`, allocates the 6 life spheres (A–F) across dedicated parallel subagents (`life-sphere-investigator`, `Model: "flash"`), routes cross-sphere serendipity, and enforces gate clearance.
   - **Sphere Investigators (`life-sphere-investigator`):** Execute targeted semantic/lexical probes, update `checklist.py`, and immediately synthesize modular chapter sections (`05_*`).
2. **System-1 Pre-Mapping & Informed Autonomy:**
   - Pre-mapped threads from Step B.1 System-1 triage (`--shard-sphere <letter>`), pre-extracted facts (`--facts-for-sphere`), and audited threads (`--inspected-threads`) are checked first. System-1 multi-label categorization (`covered_spheres`) directs investigators straight to relevant dialogues, avoiding blind full-archive search.
   - **MANDATORY Extraction Snippet Protocol:** When auditing assigned threads from a shard, investigators MUST NOT dump full threads blindly with `-t <tid>`. Instead, ALWAYS inspect the whole thread cohort at once using extraction-driven snippets powered by `scaledown/extract` and SQLite anchoring:
     ```bash
     python3 project/scripts/query_chat.py -C <chat_id> -ts <tid_1> <tid_2> ... --sphere <A-F>
     # Or with a targeted topical focus:
     python3 project/scripts/query_chat.py -C <chat_id> -ts <tid_1> <tid_2> ... --semantic "<specific criteria/topic>"
     ```
     This invokes background extraction, anchors quotes in SQLite, cuts away non-relevant dialogue, and outputs dense, fact-rich snippets saving up to 70% context while preserving 100% of critical biographical milestones. Investigators escalate to full continuous dialogue (`-t <tid> --force`) ONLY if the snippet explicitly reveals that broader causal antecedents or complex narrative turns cannot be evaluated from the focused window.
3. **Direct Chapter Section Synthesis & Database-First IPC:**
   - As soon as a sphere's criteria are audited, the investigator directly resolves items in SQLite (`python3 project/scripts/checklist.py -C <chat_id> --update <item_id> --set-status completed --notes "..."`) and immediately drafts the corresponding modular report section on disk:
     `reports/<chat_id>_sections/05_<sphere_letter>_<sphere_name>.md`
   - **Absolute Ban on Conversational Text Dumps:** Investigators are strictly forbidden from dumping chapter drafts, raw quotes, or analytical essays into conversational messages back to `sphere-supervisor`. The completion handshake is strictly an ultra-compact message ($\le 5$ lines, $\le 150$ tokens):
     ```text
     SPHERE AUDIT COMPLETE: Sphere <Letter> (<Name>).
     SQLITE CHECKLIST: <N>/<Total> criteria resolved via checklist.py.
     SECTION WRITTEN: reports/<chat_id>_sections/05_<letter>_<name>.md (<size> KB).
     SERENDIPITY NOTED: <cross-sphere observations noted in DB or 'None'>.
     ```
   - The Supervisor monitors progress directly from SQLite via `python3 project/scripts/checklist.py -C <chat_id> --status`.
4. **Database Checklist Manager (`checklist.py`):** SQLite persistence enforcing 100% resolution and strict semantic vector verification.
5. **Master Bilingual Search Lexicon:** Polish lexical terms (`-s`, `-st`) and descriptive English vector queries (`--semantic`).

---

## 2. When to Use

Activate this skill whenever:
- Auditing the **6 Core Life Spheres** during Phase 4 of an in-depth psychological investigation (Mode B).
- Executing semantic vector searches (`--semantic`) or lexical searches (`-s` / `-st`) with `query_chat.py` on `chat.db`.
- Investigating human attitudes: socio-political beliefs, financial psychology and ways of saving, unfulfilled ambitions, and domestic order.
- Initializing, updating, or verifying the investigation database checklist via `checklist.py`.
- Fact-checking or verifying specific lifestyle claims against the chat record.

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

During comprehensive profiling (Mode B), every dimension in the database must transition from `pending` to a resolved status (`completed`, `no_data`, or `not_applicable`).

### Valid Item Statuses:
- `pending`: Unexamined / audit in progress (initial state).
- `completed`: Audited, evidence found, analyzed and documented with citations (`[#ID | YYYY-MM-DD]`). Evidence originates from System-1 triage (`covered_spheres`, `locate` quotes), pre-extracted facts, or targeted dialogue inspection/queries.
- `no_data`: Audited across System-1 triaged sphere threads and targeted probes, but unmentioned / absent in archive. **MANDATORY:** Must document audit findings and probe details in `--notes` / `--queries`. (A bare unevidenced claim without audit notes NEVER justifies `no_data`).
- `not_applicable`: Explicitly outside the scope of analysis.

### Command Toolchain:
```bash
# Initialize checklist in chat.db for the chat:
python3 project/scripts/checklist.py --init -C <chat_id>

# View overall progress, breakdown across spheres, and semantic vector probe coverage:
python3 project/scripts/checklist.py --status -C <chat_id>
# Or via query_chat:
python3 project/scripts/query_chat.py --checklist -C <chat_id>

# List items (with optional filters):
python3 project/scripts/checklist.py --list -C <chat_id> --filter-status pending
python3 project/scripts/checklist.py --list -C <chat_id> --sphere B --detailed

# Mark an item as COMPLETED (evidence found) with both lexical and semantic queries:
python3 project/scripts/checklist.py -C <chat_id> --update prof_frugality_vs_lavishness \
  --set-status completed \
  --notes "Documented extreme frugality, buying used tech on OLX, guilt after dining out [#1234 | 2021-03-04]" \
  --queries "oszczędzać OR drogo OR tanio OR używane" \
  --semantic-queries "saving money, frugal habits, buying second-hand, guilt when spending"

# Mark an item as NO_DATA (attempted search, but unmentioned — REQUIRES semantic vector queries):
python3 project/scripts/checklist.py -C <chat_id> --update leis_sports_exercise_habits \
  --set-status no_data \
  --notes "Queried lexical and semantic vector embeddings: 0 relevant discussions" \
  --queries "sport OR siłownia OR trening OR bieganie" \
  --semantic-queries "exercise habits, gym workout, athletic training, running, physical fitness"

# Batch update multiple items:
python3 project/scripts/checklist.py -C <chat_id> --batch-update item1 item2 \
  --set-status no_data --notes "Queried concepts: 0 mentions found" \
  --semantic-queries "concept 1, concept 2"

# PIPELINE BLOCKING GATE CHECK (Exit 0 = Passed, Exit 1 = Blocked):
# Verifies 100% resolution AND evidentiary audit compliance (rejects completed items with empty notes or unverified no_data):
python3 project/scripts/checklist.py --check -C <chat_id>

# SAFETY WAIVER / DISABLING (For ad-hoc queries, partial tasks, or Mode A):
python3 project/scripts/checklist.py -C <chat_id> --waive --reason "Ad-hoc Q&A task"
# (Or via query_chat):
python3 project/scripts/query_chat.py -C <chat_id> --waive-checklist --reason "Ad-hoc Q&A task"

# RE-ENABLE CHECKLIST (When comprehensive Mode B profiling is active):
python3 project/scripts/checklist.py -C <chat_id> --enable
```

---

## 5. Query Toolchain Recipes (`query_chat.py`)

All searches operate against the analytical SQLite database (default: `chat.db` in workspace root):

### 5.1 Scoped Semantic Vector Search (`--semantic --sphere <Letter>`) — Targeted Gap-Filling Engine
Dense vector search maps conceptual meaning within assigned spheres. **MANDATORY SCOPING:** During Step B.3, vector queries MUST include `--sphere <Letter>` (or `-ts <tids>`) to restrict similarity calculations strictly to the threads pre-mapped to your assigned sphere. Unconstrained global searches across the entire archive are strictly prohibited.

```bash
# Probing Political & Socio-Civic Orientations (Scoped to Sphere C):
python3 project/scripts/query_chat.py -C <chat_id> --sphere C \
  --semantic "political opinions, voting, attitude towards government policies, taxes, civic duty"

# Probing Financial Psychology & Ways of Saving Money (Scoped to Sphere B):
python3 project/scripts/query_chat.py -C <chat_id> --sphere B \
  --semantic "saving money, frugal habits, buying second-hand, bargains, guilt when spending, avoiding debt"

# Probing Attachment Style & Intimacy Defenses (Scoped to Sphere E):
python3 project/scripts/query_chat.py -C <chat_id> --sphere E \
  --semantic "fear of commitment, deflecting intimacy with humor, emotional avoidance, reluctance to plan future"

# Batch Multi-Concept Semantic Vector Probing Scoped to Sphere B:
python3 project/scripts/query_chat.py -C <chat_id> --sphere B \
  --semantic "unfulfilled ambitions, abandoned dreams, deferred projects, regret" \
  --semantic "work ethic, diligence, working overtime vs slacking and procrastination"
```

### 5.2 Lexical Keyword Search (`-s` / `-st`) — Reserved for Concrete Entities
Use FTS5 lexical search for specific proper nouns, names, and concrete items:
```bash
# Search individual messages for specific nouns:
python3 project/scripts/query_chat.py --db chat.db -s "OLX OR Allegro OR iPhone"

# Search within sender:
python3 project/scripts/query_chat.py --db chat.db -s "studia OR uczelnia" -S "<SenderName>"

# Search full reconstructed dialogue threads:
python3 project/scripts/query_chat.py --db chat.db -st "kot OR pies OR schronisko"
```

### 5.3 Context Verification ($N-5 \dots N+5$)
Before adopting any search result as evidence, inspect surrounding context:
```bash
# Inspect the direct causal reply chain:
python3 project/scripts/query_chat.py --db chat.db -c <message_id>

# Inspect full dialogue thread transcript:
python3 project/scripts/query_chat.py --db chat.db -t <thread_id>

# Inspect local context window around a specific message:
python3 project/scripts/query_chat.py --db chat.db -f <message_id> -w 5
```

---

## 6. The Master Probing Lexicon & Dynamic Language Adaptation

### Dynamic Language Adaptation Invariant:
- **Mandatory Target Language Alignment:** Lexical searches (`-s`, `-st`) MUST strictly match the natural language of the chat conversation being analyzed (e.g. French, English, German, Polish, Spanish).
  - *French Chat Example:* `nourriture`, `manger`, `plat`, `restaurant`, `retraite`, `impôts`, `l'addition`, `payer`, `jean`, `vêtements`, `habitudes`.
  - *English Chat Example:* `food`, `eating`, `dishes`, `dinner`, `pension`, `taxes`, `bill`, `jeans`, `clothes`, `habits`.
  - *Polish Chat Example:* `jedzenie`, `obiad`, `danie`, `emerytura`, `podatki`, `rachunek`, `dżinsy`, `ubrania`.
- **Semantic Vector Queries (`--semantic`):** Semantic queries can be phrased in English (modern embedding models map cross-lingually) OR directly in the conversation's native language.
- The reference table below provides Polish stems as concrete exemplars alongside universal English semantic queries. Investigators working on non-Polish archives MUST dynamically generate equivalent keywords in the conversation's language.

| Analytical Target | Polish Query Keywords (`-s`, `-st`) | English / Semantic Vector Queries (`--semantic`) | Primary Focus & Diagnostic Questions |
| :--- | :--- | :--- | :--- |
| **Ways of Saving & Financial Psychology** | `pieniądze OR oszczędzać OR wydać OR drogo OR tanio OR kupić OR finanse OR kredyt OR OLX OR Allegro OR inwestycje` | `saving money, frugal habits, hunting for bargains, buying used goods, financial anxiety, guilt when spending, reluctance to take loans, debt aversion, financial sovereignty` | Restrictive saver vs. impulsive spender; money as existential security vs. guilt; reluctance to spend on self vs. treating others; private capital strategy. |
| **Political & Societal Worldview** | `polityka OR wybory OR rząd OR partia OR państwo OR wolność OR urzędy` | `political opinions, voting decisions, attitude towards government policies, societal order, state institutions, civic duty, skepticism of authority` | Socio-political orientation; stance on governance, civic duties, liberty, tradition; empirical debate style vs. moral superiority. |
| **Socio-Economic Philosophy, Taxes & Pensions** | `podatki OR emerytura OR ZUS OR socjal OR państwo OR wolny rynek OR ustrój OR kapitalizm OR socjalizm OR inflacja OR urzędy OR prawo OR składki OR zapomogi` | `socioeconomic philosophy, attitude towards taxes, tax burden, flat vs progressive tax, state pension vs private capital, retirement age, welfare state vs free market capitalism, institutional trust vs cynicism, social safety net` | Stance on tax burden, citizen/state pensions, ZUS trust vs private retirement, welfare state vs free market capitalism, institutional trust vs systemic cynicism. |
| **Unfulfilled Ambitions & Dropped Goals** | `marzenie OR chciałem OR planowałem OR rzuciłem OR zrezygnowałem OR nie wyszło OR startup OR studia OR żałuję` | `unfulfilled ambition, abandoned project, dropped out of university, career regret, deferred dreams, failed startup, unfinished creative work` | Catalogue of unrealized dreams; dropped degrees/startups; open psychic wounds vs. mature mourning and recalibration. |
| **Work Ethic & Diligence** | `praca OR pracować OR nadgodziny OR zapieprz OR harować OR obowiązki OR sumienny OR deadline OR awans` | `work ethic, hardworking grinder, working overtime, professional diligence, conscientiousness, taking ownership vs slacking, coasting, procrastination` | Conscientious grinder ("pracuś") vs. coasting, slacking ("obijanie"), or minimal viable effort. |
| **Domestic Order & Cleanliness** | `sprzątanie OR bałagan OR porządek OR syf OR kurz OR sprzątać OR myć OR zmywać OR pranie OR czysto OR brudno` | `domestic cleanliness, orderliness, cleaning apartment, doing dishes, messy room, clutter tolerance, household chores as stress coping` | Domestic orderliness vs. chaos/mess tolerance; cleaning as stress coping; environment as psychological mirror. |
| **Altruism & Helping Others** | `pomoc OR pomóc OR pomagać OR przysługi OR wsparcie OR poradzić OR wolontariat OR bezinteresownie` | `helping others, spontaneous altruism, offering practical assistance, doing favors, giving advice, selfless support vs transactional expectations` | Spontaneous prosocial helpfulness vs. transactional support, savior complex, or boundary avoidance. |
| **Friendship Cadence & Outings** | `spotkanie OR spotkać OR piwo OR kawa OR wyjście OR znajomi OR przyjaciel OR impreza OR domówka` | `meeting friends in person, offline social hangout, grabbing drinks, pub, coffee meetup, visiting friends, digital-only interaction` | Cadence of offline social meetings; superficial contacts vs. intimate confidants; real-life vs. digital-only interaction. |
| **Team Player vs. Lone Wolf** | `zespół OR drużyna OR współpraca OR gracz zespołowy OR razem OR samotnik OR indywidualista` | `teamwork, team player, group collaboration, cooperative synergy, shared ownership vs lone wolf, fierce autonomy, working in silos` | Cooperative synergy and credit sharing vs. fierce autonomy, silo working, and distrust of collective efforts. |
| **Sports & Physical Activity** | `sport OR siłownia OR bieganie OR biegam OR trening OR ćwiczyć OR rower OR basen OR mecz` | `exercise habits, regular gym workout, running, physical fitness discipline, athletic training, sedentary lifestyle, aversion to physical exertion` | Exercise habits and athletic discipline; body image driver vs. sedentary lifestyle and physical apathy. |
| **Leisure & Hobbies** | `czas wolny OR hobby OR grać OR seriale OR czytać OR odpoczynek OR nudzi mi się` | `discretionary free time, hobbies, video gaming, streaming movies, reading books, creative arts, passive consumption vs active intellectual passions` | Discretionary restoration modes; passive consumption (scrolling, streaming) vs. active passions (gaming, arts, reading, tinkering). |
| **Vacations & Holidays** | `urlop OR wakacje OR wyjazd OR odpocząć OR plaża OR hotel OR wolne w pracy` | `vacation style, holiday trips, travel planning, spontaneous getaway, ability to unplug from work, carrying anxiety on vacation, resort vs adventure` | Vacation structure (rigid planning vs. spontaneous drifting); psychological ability to unplug vs. persistent hyper-vigilance. |
| **AI & Modern Technology** | `AI OR sztuczna inteligencja OR ChatGPT OR model OR robot OR technologia` | `attitude toward artificial intelligence, ChatGPT, adopting new technologies, automation, early adopter enthusiasm vs technological skepticism` | Early adopter vs. skeptic vs. apprehensive; daily practical workflow integration vs. resistance to technological shifts. |
| **Animals & Pets** | `pies OR piesek OR kot OR kotek OR zwierzak OR pupil OR schronisko` | `pet ownership, affection for dogs and cats, emotional bond with animals, animal empathy, sensory boundaries with pets` | Pet ownership; emotional warmth and empathy toward animals; sensory/cleanliness boundaries. |
| **Travel (Motivations & Style)** | `podróż OR zwiedzać OR samolot OR lot OR zagranica OR walizka OR wycieczka` | `travel motivations, cultural wanderlust, exploring foreign countries, international flights vs domestic weekend getaways, committed homebody` | Motivations (cultural curiosity, routine escape, wanderlust) vs. committed homebody; domestic vs. international travel. |
| **Romantic Intimacy & Ceilings** | `związek OR randka OR dziewczyna OR chłopak OR miłość OR ślub OR rozstanie` | `romantic relationship, emotional vulnerability, intimacy ceilings, fear of commitment, relationship deactivation, conflict repair vs stonewalling` | Formative relational history; deactivating strategies; conflict resolution vs. dramatic exits. |
| **Dating Etiquette & Gender Norms** | `randka OR płacić OR rachunek OR facet powinien OR kobieta powinna OR pół na pół OR dżentelmen OR podział ról` | `dating etiquette, who pays on first date, splitting the bill, gender role expectations, courting norms, initiation in relationships` | Norms in romance and dating; who pays on dates; expectations around gender roles and romantic initiation. |
| **Socio-Economic Philosophy & State Order** | `emerytura OR ZUS OR emerytury obywatelskie OR podatki OR socjal OR wolny rynek OR państwo opiekuńcze OR inflacja` | `pension system reform, universal basic pension, taxation views, free market vs welfare state, economic liberty, institutional trust` | Attitudes toward pensions, taxes, free market vs. state safety net, civil liberties, and institutional authority. |
| **Personal Creed & Interpersonal Boundaries** | `zasada OR reguła OR pożyczyć OR pożyczka OR szczerość OR kłamstwo OR obietnica OR granice OR honor` | `personal life creed, rules of life, lending money to friends, radical honesty vs diplomatic tact, boundary setting, loyalty tests` | Non-negotiable personal rules; lending money to friends; honesty vs. diplomacy; boundary defense and interpersonal ethics. |
| **Lifestyle Quirks, Culinary Tastes & Pet Peeves** | `jedzenie OR obiad OR danie OR potrawa OR gotować OR kuchnia OR restauracja OR ubrania OR dżinsy OR dres OR nawyki OR nie znoszę OR uwielbiam OR irytuje OR wkurza` | `culinary preferences, favorite foods, everyday dishes, comfort food vs fine dining, clothing comfort, aversion to formal wear or jeans, daily quirks, pet peeves` | Culinary and dietary preferences (favorite foods, dishes, cuisines), clothing comfort and style habits, daily routines, and minor pet peeves. |

---

## 7. Probing Workflow & Step-by-Step Procedure

0. **Consult Pre-Extracted Evidence & Inspected Threads (Informed Autonomy):**
   Before executing new queries or inspecting raw threads, check what earlier agents have already harvested and tagged for your domain:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --facts-for-sphere <sphere_letter>
   python3 project/scripts/query_chat.py -C <chat_id> --inspected-threads --sphere <sphere_letter>
   ```
   Directly integrate verified quotes and facts into relevant `item_id`s in `checklist.py`. If cached findings provide sufficient evidence, skip raw transcript re-reads. When deeper context or quote verification is needed (especially for threads marked `coverage: partial`), use `-ts` or `-t --force`.
1. **Initialize Checklist (Mode B only):** Run `python3 project/scripts/checklist.py --init -C <chat_id>`.
2. **Execute Primary Semantic Vector Queries:** Run descriptive English semantic queries via `query_chat.py --semantic "<concept>"`. Use batch queries to probe related dimensions simultaneously.
3. **Execute Targeted Lexical Searches:** If probing for specific named entities (colleges, employers, pet names, devices), execute Polish lexical searches (`-s` / `-st`).
4. **Contextual Verification ($N-5 \dots N+5$):** Inspect candidate matches via `-c <id>` or `-f <id> -w 5` or `-ts <thread_id>`. Verify speaker identity and genuine intent (rule out sarcasm, pasted text, and immediate rebuttals).
5. **Update Checklist State in Database:**
   - If evidence is found: update item to `completed` with quote anchors `[#ID | YYYY-MM-DD]`, logging substantive notes and citations.
   - If unmentioned after exhaustive audit of sphere threads: update item to `no_data`, documenting the examined sphere threads and targeted search attempts in `--notes` and `--queries`.
6. **Direct Chapter Section Synthesis (Anti-Evidence Graveyard):**
   Immediately after auditing criteria for a sphere, the investigator writes the modular markdown section:
   `reports/<chat_id>_sections/05_<sphere_letter>_<sphere_name>.md`
   Incorporate exact anchored quotes (`[#ID | YYYY-MM-DD]`), diagnostic analysis, behavioral patterns, and unfulfilled ambitions directly while context is fresh.
7. **Run Gate Verification:** Run `python3 project/scripts/checklist.py --check -C <chat_id>`. Ensure exit code 0 before proceeding to Step B.5. The gate rejects completed items with empty notes or unverified `no_data` claims.

---

## 8. Verification Checklist

Before completing an inquiry into lifestyle or behavioral spheres, verify:
- [ ] Was `python3 project/scripts/checklist.py --init` executed (if Mode B)?
- [ ] Were System-1 triaged threads and pre-extracted facts consulted for the assigned sphere?
- [ ] Were targeted semantic/lexical queries executed for remaining evidentiary gaps?
- [ ] Did all items resolved as `completed` have substantive anchored evidence in `--notes`?
- [ ] Did all items resolved as `no_data` have documented audit notes explaining absence across sphere threads?
- [ ] Were candidate quotes verified in surrounding context ($N-5 \dots N+5$)?
- [ ] Were speaker identities disambiguated (subject vs. interlocutor vs. quoted text)?
- [ ] Does `python3 project/scripts/checklist.py --check -C <chat_id>` exit with code 0?
- [ ] Are all reported observations grounded in concrete message IDs (`[#ID | YYYY-MM-DD]`)?
- [ ] Were completely unmentioned life spheres (`no_data`) omitted from the final narrative report without placeholder boilerplates?
