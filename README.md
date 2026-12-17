# Multi-Agent Telegram Chat Analysis System

If you paste 50,000+ chat messages into an AI with a single prompt like *"Analyze this person's personality,"* it quickly falls apart. The model gets overwhelmed by volume, forgets what happened in the middle, confuses who said what, latches onto a few dramatic texts, and fills in the gaps by guessing.

Instead of one giant prompt, this project works like a **structured investigative research studio**—combining a smart conversation database, a meaning-based vector search map, strict epistemic rules, on-demand playbooks, fast decision models, and a coordinated team of specialist AI agents and automated fact-checkers.

---

## Key Capabilities & Operational Modes

The repository is cleanly split into two dedicated Git branches to prevent context bloat and cross-contamination between use cases:

* **`analiza-osobowosci` (Forensic Personality Profiling):** A 7-stage deterministic pipeline that produces a multi-chapter psychological dossier (timeline, cast of characters, 7 core life spheres + dynamic custom chapters, attachment style & Big Five OCEAN, defense mechanisms, and a practical communication playbook)—with every claim anchored to verbatim quotes and dates. Also supports **cross-chat synthesis**, extracting evidence across multiple separate chats with the same person and merging them into one unified profile.
* **`wyszukiwanie-informacji` (Information Retrieval & Chat Q&A):** A streamlined mode for fast fact-finding, timeline verification, and semantic search across massive chat logs, stripped of psychological profiling overhead.

---

## 1. Why It’s Not Just "One Prompt"

A multi-year chat history isn't like a short essay; it’s thousands of scattered texts, inside jokes, sudden arguments, and quiet periods. Asking one AI to read all of it at once is like handing someone a 2,000-page unindexed diary and asking for a forensic psychological report in five minutes.

To get results that are deep, accurate, and grounded in reality, the system breaks the work into **deterministic, checkpointed stages** (`Stages 0–6`). Each stage prepares clean, verified material for the next—and if a run is interrupted, SQLite checkpoints let it resume right where it left off.

---

## 2. Organizing the Chaos (Smart Database & Conversation Threads)

Before any AI begins analyzing behavior, a custom structuring engine turns the raw Telegram export into an organized, searchable SQLite + full-text (`FTS5`) database:

* **Grouping scattered texts into real conversations:** People don't text in neat paragraphs—they send rapid bursts of messages, reply to something from three hours earlier, or jump between topics. The system automatically stitches replies and message bursts into coherent **conversation threads**.
* **Tracking silence and timing:** It measures *who* initiates conversations, how long silences last (such as gaps over 24 hours), and who typically breaks the silence after a quiet spell or an argument.

---

## 3. Vectors — "A GPS Map of Meaning"

Once messages are organized into threads, the system builds **vectors** (embeddings) for them.

Think of vectors as **coordinates on a giant "map of meaning"**:
* Standard search (`Ctrl+F`) only matches *exact words*. Searching for `"burnout"` completely misses a message saying *"I feel completely drained and can't even look at my laptop anymore."*
* **Vectors** translate the *meaning and emotional tone* of each conversation into coordinates on a multi-dimensional map. Conversations with similar themes, feelings, or dynamics sit close together—even when they use completely different words.

When investigating a theme like *"fear of abandonment," "setting boundaries,"* or *"career stress,"* vectors let the system pull up the most relevant conversations by **meaning**, not just keywords. It is also **language-agnostic**, working across languages without relying on English-only heuristics.

---

## 4. Rules vs. Skills — "The Constitution vs. On-Demand Playbooks"

A common failure mode in complex AI systems is instruction overload: give an AI a 50-page manual all at once and it ignores half of it. This system solves that by separating instructions into **Rules** and **Skills**:

### Rules (The Always-On Constitution)
Permanent "house rules" that every AI in the system must obey at all times:
* **No guessing or inventing facts:** Every behavioral claim must be backed by an exact quote and date from the chat.
* **Never mix up people:** Always verify who actually said what and who is being talked about.
* **No generic pop-psychology:** Never slap vague, horoscope-like labels onto someone; describe concrete patterns backed by evidence.

### Skills (On-Demand Playbooks)
**Skills** are modular, step-by-step manuals that an AI loads *only when working on that specific task*—and puts away when finished:
* **Person-verification playbook** for mapping out everyone mentioned in the chat.
* **Life-spheres investigation playbook** for systematically checking relationships, work, family, health, values, and stress.
* **Thread delta audit playbook** for catching unusual or leftover conversations that don't fit standard categories.
* **Forensic frameworks & dossier assembly playbooks** for careful interpretation and structured report writing.

Because each agent only holds the playbook it needs right now, it stays focused and reliable.

---

## 5. Multi-Tier AI Brains — Fast Decisions vs. Deep Reasoning

Inspired by Daniel Kahneman's *Thinking, Fast and Slow*, the system never wastes expensive reasoning models on bulk sorting. Instead, it routes each task to the right tier of AI:

* **System 1 (Fast Decision Models):** Ultra-fast, non-generative classifiers that don't write essays at all—they make quick yes/no, category, or scoring judgments (like a triage nurse or mail sorter). System 1 scans thousands of threads to tag life spheres, flag relational conflicts, filter out noise (e.g., celebrities or movie characters), route facts to the right chapters, and run automated fact-checks on drafted claims.
* **Lightweight Normalization & Retry Models (System 3 & 4):** Fast, low-cost models that standardize nicknames/aliases and run targeted second-pass checks on gray-zone extractions before escalating anything to a heavier model.
* **Compact Summarizers (1M-Context SLMs):** Condense long, multi-day conversation chains into tight, accurate briefs so deeper models never drown in raw text.
* **System 2 (Deep Reasoning Agents):** Slower, thoughtful models. Because System 1 and vectors have already filtered the noise and organized the evidence, System 2 can spend 100% of its attention on **nuance, behavioral patterns, contradictions, and synthesis**.

---

## 6. Specialist Team, Person Watchdog & Self-Healing Quality Gates

Instead of one overworked AI doing everything from start to finish, work is divided across a pipeline of **specialized AI subagents**, guarded by **Hard-Stop Quality Gates**:

1. **Chronological Person Watchdog & Reconcilers:**
   Before profiling begins, a streaming watchdog scans the chat chronologically to map every person mentioned, resolve nicknames and aliases, and isolate genuinely ambiguous references. Two different people who share a first name are never merged into one.
2. **Parallel Life-Sphere Investigators:**
   First, an extraction wave processes relevant threads once and saves atomic, quote-anchored facts to the database. Then, parallel synthesizers analyze each life sphere (social circle, work & finances, worldview, family, romance, leisure, health & stress) directly from verified evidence.
3. **The Safety Net (Leftover & Unusual Threads):**
   A dedicated audit checks conversations that didn't fit standard categories, ensuring unexpected themes aren't missed—and can even promote them into custom chapters in the final report.
4. **Chapter Writers, Epistemic Auditors & Hard-Stop Gates:**
   Separate writers draft each chapter strictly from the verified evidence database—never from fuzzy memory. Automated **epistemic and editorial auditors** check every drafted claim against real quotes in the database and trigger a targeted rewrite if anything is unsupported. **Hard-Stop Gates** block the pipeline from advancing if any required check was skipped.

---

## 7. Architecture & Engineering Highlights

Rather than a single monolithic script or a fragile prompt wrapper, the system is built as a **modular, stateless agent package** cleanly separated from user data, local databases, and API keys:

* **Modular Python Engine:** **160+ focused Python modules** organized into clean architectural layers—thread disentanglement, vector indexing, System-1 decision clients, SQLite/FTS5 data access, epistemic verification, and report assembly.
* **Deterministic Orchestration:** **1 master pipeline workflow** with SQLite sub-stage checkpoints, parallel subagent dispatch, and automatic recovery.
* **Lean, Purpose-Built AI Instructions:** **4 permanent rule files**, **5 on-demand skill playbooks**, and **17 specialized AI agent personas**—engineered to keep context windows sharp.
* **Automated Verification:** Backed by **50 automated test suites** covering core logic, schema invariants, pipeline integration, and synthetic trap benchmarks.

---

## Repository Layout

```text
├── agents/      # Specialized AI subagent personas (Watchdog, Investigators, Drafters, Auditors)
├── rules/       # Always-on epistemic invariants and pipeline guardrails
├── skills/      # Modular, on-demand task playbooks
├── scripts/     # Modular Python CLI tools, DB/vector engines, and System-1 clients
└── workflows/   # Deterministic multi-stage pipeline orchestrator (analiza-osobowosci branch)
```

---

## The Bottom Line

Instead of asking one AI prompt to skim a massive chat log and improvise an impression, this system works like a disciplined research studio: it turns raw texts into a **meaning-searchable map**, uses **fast System 1 filters** to clear away noise, enforces **strict evidence rules** with **modular skill playbooks**, and coordinates a **team of specialist AI researchers, writers, and automated fact-checkers** to build a profile grounded in what was actually said.
