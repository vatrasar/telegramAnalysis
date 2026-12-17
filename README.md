<div align="center">

# 🧠 Multi-Agent Telegram Chat Analysis System

**Forensic-grade psychological profiling & semantic search across 50,000+ chat messages.**  
*Built like an investigative research studio—combining vector meaning-maps, fast decision models, and automated fact-checking.*

![Python](https://img.shields.io/badge/Python-Modular_Engine-3776AB?style=for-the-badge&logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-FTS5_%2B_Vectors-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Architecture](https://img.shields.io/badge/Architecture-Multi--Agent_Pipeline-6E40C9?style=for-the-badge)
![Testing](https://img.shields.io/badge/Test_Suites-50_Automated-2EA44F?style=for-the-badge)
![Language](https://img.shields.io/badge/Design-Language--Agnostic-F59E0B?style=for-the-badge)

[Why Not One Prompt?](#-why-it-works) • [Architecture](#-end-to-end-architecture) • [Multi-Tier AI](#-multi-tier-ai-brains) • [Operational Modes](#-two-specialized-modes) • [Engineering Highlights](#-engineering--scale)

</div>

---

## 💡 Why It Works

If you paste **50,000+ chat messages** into an AI with a single prompt like *"Analyze this person's personality,"* it falls apart. The model gets overwhelmed, forgets the middle, confuses who said what, latches onto dramatic outliers, and fills in the gaps by guessing.

> [!IMPORTANT]
> **Core Principle:** Instead of one overworked prompt skimming a 2,000-page unindexed diary, this system runs a **deterministic, checkpointed pipeline** (`Stages 0–6`) where every stage prepares clean, quote-verified evidence for the next—and can resume right where it left off via SQLite checkpoints.

---

## 🗺️ End-to-End Architecture

```mermaid
flowchart LR
    A["Raw Chat Export"] --> B["Thread Engine & SQLite/FTS5"]
    B --> C["Vector Meaning-Map"]
    C --> D["Chronological Person Watchdog"]
    D --> E["System-1 Triage & Noise Filter"]
    E --> F["Parallel Specialist Investigators"]
    F --> G["Epistemic Audit & Hard-Stop Gates"]
    G --> H["Verified Psychological Dossier"]
```

### 🔍 Pipeline Overview (`analiza-osobowosci`)

[![Forensic Personality Analysis Pipeline — Overview](assets/pipeline_overview.svg)](assets/pipeline_overview.svg)

### 🕵️ Deep-Dive: Watchdog v2 & Entity Canonicalization (Stage 2)

One of the hardest problems in multi-year chat analysis is **never confusing people**—keeping nicknames, aliases, and different people who share a first name cleanly separated before any profiling begins.

[![Stage 2 Deep-Dive: Watchdog v2 & Entity Canonicalization](assets/watchdog_v2.svg)](assets/watchdog_v2.svg)

---

## 🔀 Two Specialized Modes

The repository is split into two dedicated Git branches to prevent context bloat and cross-contamination between distinct use cases:

| Branch | Purpose | What It Delivers |
| :--- | :--- | :--- |
| **`analiza-osobowosci`** | **Deep Forensic Profiling** | 7-stage pipeline producing a multi-chapter dossier (timeline, cast, 7 life spheres + custom chapters, attachment & Big Five OCEAN, defenses, communication playbook) + **cross-chat synthesis** across multiple chats with the same person. |
| **`wyszukiwanie-informacji`** | **Information Retrieval & Q&A** | Fast fact-finding, timeline verification, and semantic search across massive chat logs—completely stripped of psychological profiling overhead. |

---

## 🧩 How the Pieces Fit Together

### 1. Organizing the Chaos — Smart Database & Conversation Threads
Before any AI analyzes behavior, a custom engine turns raw exports into a structured **SQLite + full-text (`FTS5`)** database:
* **Stitches real conversations:** People text in rapid bursts and reply to messages from hours earlier. The engine groups replies and message bursts into coherent **conversation threads**.
* **Tracks silence & initiative:** Measures *who* initiates conversations, silences longer than 24 hours, and who typically breaks the silence after a quiet spell or argument.

### 2. Vectors — "A GPS Map of Meaning"
Standard search (`Ctrl+F`) only matches exact words. Searching for `"burnout"` misses *"I feel completely drained and can't even look at my laptop anymore."*
* **Semantic coordinates:** The system converts conversations into **vectors (embeddings)**—coordinates on a multi-dimensional map of meaning and emotional tone.
* **Concept-level recall:** Themes like *"fear of abandonment"* or *"setting boundaries"* surface relevant conversations by **meaning**, across languages, even when completely different words are used.

### 3. Rules vs. Skills — "The Constitution vs. On-Demand Playbooks"
Giving an AI a 50-page manual all at once causes it to ignore half of it. This system splits instructions into two layers:

| Layer | Role | Examples |
| :--- | :--- | :--- |
| **📜 Rules**<br>*(Always-On Constitution)* | Permanent invariants every agent must obey at all times. | No guessing without exact quotes & dates • Never mix up people • No vague pop-psychology labels |
| **📘 Skills**<br>*(On-Demand Playbooks)* | Modular step-by-step manuals loaded *only* when needed for a specific phase. | Person verification • 7 Life-Spheres audit • Leftover thread safety net • Report assembly |

---

## 🧠 Multi-Tier AI Brains

Inspired by Daniel Kahneman's *Thinking, Fast and Slow*, the system never wastes expensive reasoning models on bulk sorting. Every task is routed to the right tier of AI:

| AI Tier | Role in the Studio | What It Does |
| :--- | :--- | :--- |
| **⚡ System 1**<br>*(Fast Decision Models)* | Triage Nurse & Fact-Checker | Non-generative classifiers making instant yes/no, category, and scoring calls—tagging life spheres, flagging conflicts, filtering noise (celebrities/fictional names), and verifying drafted claims. |
| **🔧 System 3 & 4**<br>*(Normalization & Retry)* | Copy-Editor & Second Pair of Eyes | Ultra-fast models that standardize nicknames/aliases and catch missed details on gray-zone extractions before escalating to heavy models. |
| **🗜️ Compact Summarizers**<br>*(1M-Context SLMs)* | Archivist | Condenses multi-day conversation chains into tight, accurate briefs so deep models never drown in raw text. |
| **🔬 System 2**<br>*(Deep Reasoning Agents)* | Forensic Psychologist & Writer | Spends 100% of its attention on nuance, contradictions, behavioral patterns, and structured synthesis. |

---

## 🛡️ Specialist Team, Watchdog & Self-Healing Gates

Instead of one overworked AI doing everything, specialized subagents collaborate behind **Hard-Stop Quality Gates**:

1. **Chronological Person Watchdog:** Scans the chat in time order to map everyone mentioned, resolve nicknames/aliases, and isolate ambiguous references—ensuring two people sharing a first name are never merged.
2. **Parallel Life-Sphere Investigators:** Extracts atomic, quote-anchored facts once per thread, then synthesizes 7 life spheres (social circle, work & finances, worldview, family, romance, leisure, health & stress) directly from verified evidence.
3. **The Safety Net (Leftover Threads):** Audits conversations that didn't fit standard categories so unexpected themes aren't lost—and can promote them into custom report chapters.
4. **Automated Epistemic Auditors:** Chapter writers draft strictly from the evidence database. Automated auditors verify every claim against real quotes and trigger a targeted rewrite if anything is unsupported.

---

## 📊 Engineering & Scale

Built as a **modular, stateless agent package** cleanly separated from user data, local databases, and API keys:

| Dimension | Architecture Highlight |
| :--- | :--- |
| **Modular Python Engine** | **160+ focused Python modules** organized into clean layers (thread engine, vector map, System-1 clients, SQLite/FTS5 access, epistemic verifier, report assembler) |
| **Deterministic Orchestration** | **1 master pipeline workflow** with SQLite sub-stage checkpoints, parallel subagent dispatch, and automatic recovery |
| **Lean AI Instructions** | **4 permanent rule files**, **5 on-demand skill playbooks**, and **17 specialized AI agent personas** |
| **Automated Quality Assurance** | **50 automated test suites** covering core logic, schema invariants, pipeline integration, and synthetic trap benchmarks |

<details>
<summary><b>📁 Repository Layout (Click to expand)</b></summary>

```text
├── agents/      # 17 specialized AI subagent personas (Watchdog, Investigators, Drafters, Auditors)
├── rules/       # 4 always-on epistemic invariants and pipeline guardrails
├── skills/      # 5 modular, on-demand task playbooks
├── scripts/     # 160+ modular Python CLI tools, DB/vector engines, and System-1 clients
└── workflows/   # Deterministic multi-stage pipeline orchestrator (analiza-osobowosci branch)
```

</details>

---

<div align="center">

**The Bottom Line:** Raw chat chaos → Meaning-searchable map → Fast System-1 triage → Specialist research & automated fact-checking → **Evidence-grounded insights.**

</div>
