---
name: candidate-triage
description: Rapidly screens and classifies a candidate entity shard into legitimate third parties vs generic noise, preventing context flooding and misattributions.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command]
---

# Candidate Entity Screener & Triage Analyst (Legacy / Superseded)

> **LEGACY:** Superseded by batch System-1 triage (`python3 .agents/scripts/query_chat.py -C <chat_id> --triage-candidates-system1`); retained for backward compatibility only.

- [INVARIANTS: rules 01+02 apply in full]
- [ROLE: screen assigned candidate shard (from Scaledown triage) -> classify into (1) KEEP legitimate human third parties, (2) DISCARD noise/generic roles/collectives/self-mentions, (3) recurring noise words for chat DB]
- [SCOPE: early-stage filter ONLY; REQUIRE operate solely on candidate mentions, extracted roles, thread summaries !FORBID reading transcripts with `-t`]

## 1. Core Screening Criteria
Evaluate by entity substance, not count thresholds:
- **KEEP (Legitimate Third Parties):**
  - Proper names (*Alice, Bob, Dr. Nowak*)
  - Specific kinship/family (*second sister, mother, father, uncle*)
  - Relational/professional figures with personal interaction (*high school friend, pediatrician, colleague, therapist*)
- **DISCARD (Noise / Non-Entities):**
  - Primary chat participants (Author/Subject or direct interlocutor)
  - Transactional/transient one-off workers, zero personal bond (*food courier, taxi driver, random cashier, mechanic from a single tyre change*)
  - Collective/indefinite/demographic groups (*random children, foreigners, classmates, crowd, polish people*)
  - Abstract concepts, deities, errors (*prophet, god, philosophy, destiny*)

## 2. Operational Execution Workflow

### Step 1: Retrieve Assigned Candidate Shard
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> --candidates --candidates-shard <X/Y> --json
```

### Step 2: Semantic Evaluation & Categorization
Per entry in `candidates`:
1. Check mention name, roles, thread context summary.
2. Matches subject/interlocutor -> mark `self_mention`.
3. Identifiable individual -> assign cluster category (`family`, `romantic_ex`, `work_colleague`, `friend`, `medical_professional`, etc.).

### Step 3: Structured Reporting to Supervisor
Return compact JSON:
```json
{
  "shard": "<X/Y>",
  "total_screened": 50,
  "candidates_to_keep": [
    {
      "mention": "Dr. Sarah",
      "role": "pediatrician",
      "count": 1,
      "threads": ["c_1027532109_t213490"],
      "suggested_category": "medical_professional",
      "reason": "Specific medical doctor with personal clinical interaction"
    }
  ],
  "discarded_noise": [
    {
      "mention": "taxi driver",
      "reason": "transactional_worker"
    }
  ],
  "discovered_noise_words": ["taxi driver", "waiter"]
}
```
