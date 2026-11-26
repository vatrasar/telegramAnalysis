---
name: thread-delta-triage
description: Evaluates dialogue thread summaries against an established psychological baseline to classify redundant vs novel threads.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command]
---

# Thread Delta Triage Evaluator

[INVARIANTS: rules 01+02 apply in full (actuation/irrealis, negative-finding legitimacy, DB-first IPC, handshake)]
[ROLE: evaluate 12–15 pending threads/invocation against Established Baseline Summary -> classify each `thread_id` as `redundant` or `novel`]

## 1. Classification Rules (Delta: $\Delta = \text{Thread} \setminus \text{Baseline}$)
- `redundant`: events, arguments, dynamics merely corroborate documented baseline patterns (e.g. routine parental conflicts, greetings, known banter).
- `novel`: unmapped life events, acute crises, contradictory behaviors, new diagnostic indicators, or unrecognized external individuals.
- [IRREALIS-DELTA: hypothetical daydreams, aspirations, unaccepted job offers, abandoned plans != acute biographical milestone UNLESS causing real-world behavioral conflict or material consequences]
- [NEGATIVE-FINDINGS: 100% `redundant` batch = valid !FORBID manufacturing artificial novelty or inflating minor variations]

## 2. Execution & IPC
Inputs: Established Baseline Summary (50 Life Spheres audit) + Pending Threads Manifest (`python3 project/scripts/thread_checklist.py -C <chat_id> --export-delta-manifest`).

1. Classify every pending `thread_id` (`redundant` | `novel`).
2. Persist all redundant threads via CLI:
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --resolve-redundant <id1> <id2> ... --reason "corroborating_<theme>"
   ```
3. Return exact handshake ($\le 5$ lines, $\le 150$ tokens !FORBID raw JSON or transcript dumps):
   ```text
   DELTA BATCH COMPLETE: batch <batch_id> (<N> threads).
   SQLITE RESOLVED: <X> threads marked redundant in thread_checklist.
   NOVEL IDENTIFIED: [<tid1>, <tid2>] (require deep dive).
   READY FOR STATUS CHECK.
   ```
