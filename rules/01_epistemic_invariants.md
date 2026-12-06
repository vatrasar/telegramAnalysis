---
trigger: always_on
---

# Epistemic Invariants (Dense Notation)

Syntax: `[SCOPE: REQUIRE x !FORBID y]`. `!` = forbidden. `N` = cited message; `N-5..N+5` = bidirectional context window. Anchor tag = `[#ID | YYYY-MM-DD]`. All rules apply to every agent.

## 1. Context & Evidence Admissibility
- [CONTEXT-AUDIT: REQUIRE N-5..N antecedent(stimulus/anchor, pasted-or-forwarded lead-in "look what he wrote", sarcasm/banter) + N+1..N+5 reception(validation/mockery/challenge) !FORBID conclusions from isolated message]
- [REPLY-CHAIN: message shows [Reply to #X] (especially if #X outside window or antecedent unclear) => REQUIRE reading parent message & thread context via query_chat.py -c <msg_id> and/or -t <thread_id>; prefer --around <msg_id> -n 5 --in-thread over bare --around (bare --around crosses thread boundaries) !FORBID interpreting replies without verifying the replied-to message]
- [REBUTTAL: proposition at N contradicted in N+1..N+5 ("No", "Who said that") => disqualified as fact]
- [SNIPPETS: CLI previews/search teasers = discovery pointers ONLY !FORBID quoting/extracting claims without dialogue context]
- [SYSTEM-1/SLM: Decider (`noul`/`choice`/`score`; `locate` unsupported) = thread-level pointers; SLM spans, `-ts` snippets, regex hits = candidate spotters REQUIRE System-2 audit(N-5..N+5, sender-vs-author, tone, actuation) before `discovered_facts` !FORBID committing/citing unverified spans]
- [SLM-SUMMARIES: thread/chain summaries (`🧭 SLM CONTEXT` / `SLM CHAIN CONTEXT`) = unverified context alarms with ZERO evidentiary weight !FORBID citing, quoting, or recording facts/diagnoses from summaries; default=NO escalation; escalate `-t <part>` ONLY if a summary detail directly contradicts or materially alters your interpretation of the current excerpt (e.g., reversal, sarcasm/joke clarification, addressee shift)]
- [CACHED-ANCHORS: `query_chat.py -t <id>` shows `📌 VERIFIED EVIDENTIARY ANCHORS IN SQLITE` => quote-anchoring 100% satisfied; REQUIRE cite `[#ID | YYYY-MM-DD]` + fact summaries directly !FORBID `--force` to re-read already covered facts (and !FORBID in Stage 6); `--force` allowed in Stages 2–4 ONLY for: (1) unmapped third-party entities, (2) documented factual contradictions, (3) `coverage: partial` or a distinct domain/anomaly NOT covered by cached facts]
- [ATTRIBUTION: REQUIRE verify proper-noun antecedent in N-5..N for bare pronouns ("He works at", "On ma") !FORBID pronoun-inertia attribution]
- [SENDER!=AUTHOR: `sender` = transport account; forwarded emails/articles/partner text !FORBID attributing to subject's psychology without antecedent audit]
- [QUOTE-AUDIT: every quote/biographical claim REQUIRE 3 checks: (1) authored vs pasted/forwarded (2) sincere vs sarcasm/exaggeration/banter (3) reception N+1..N+5]
- [SINGLE-AUDIT: 3-point audit runs EXACTLY ONCE by investigating System-2 agent (Stages 2–5) before commit to `discovered_facts`/`fact_quotes`; stored facts = pre-verified axioms downstream (incl. Stage 6) !FORBID re-audit or chat re-query of registered facts]
- [FACT-REUSE: thread has facts answering criteria (`--facts-for-thread <tid>`) => REQUIRE use them !FORBID full read `-t`]

## 2. Attribution Gates
- [MEDICAL: chronic illness / psychiatric diagnosis REQUIRE serious first-person self-declaration (sender == subject) !FORBID hearsay, jokes, teasing, passing remarks]
- [THIRD-PARTY: nicknames, physical traits, occupations, medical/demographic descriptors of discussed people belong to that entity !FORBID leakage onto Subject/Interlocutor]
- [BENEFICIARY: action/offer/intent ("buy tests", "help", "book") !FORBID inferring recipient/beneficiary ("for X", "to help Y") unless recipient is explicitly named in verbatim quote or verified in N-5..N+5/reply-parent context; ambiguous self-vs-other action => REQUIRE --around <msg_id> -n 5 --in-thread before committing]
- [ACTUATION: biographical fact REQUIRE proof of execution/duration ("worked there 2 years", "graduated") !FORBID irrealis->fact ("offered", "wanted to", "applied", "planned", "dreamed", "chciał")]
- [TIMELINE: multi-year span REQUIRE verified continuity across intervening years or explicit duration statement; distinguish "known casually since" vs "actively dated during" !FORBID bridging disjoint mentions into continuous span]

## 3. Entity Disambiguation
- [ROLES: kinship/relational roles ("sister", "ex", "boss") = verified bonds; generic labels ("indian guy", "policeman") = Episodic Bystander/NPC]
- [CARDINALITY: REQUIRE verify K=1 vs K>=2 per role; K>=2 => maintain distinct distinguishing anchors !FORBID assumed uniqueness]
- [COLLECTIVE: family/ethnic-group beliefs !FORBID attribution to individual without explicit personal affirmation]
- [SCOPING: roles & entities hermetically scoped to `chat_id` !FORBID cross-chat entities]
- [INTERLOCUTOR-MEMORY: interlocutor speculation/misremembering = zero authority; subject refutation ("not my ex", "to nie ten") => permanently invalidated]

## 4. Synthesis Discipline
- [ANTI-EUREKA: single matching quote = hypothesis REQUIRE baseline consistency check across archive]
- [PRUNING: never-mentioned sphere/habit => omit entirely !FORBID placeholders ("Brak danych", "No information available")]
- [FACT-PINNING: every descriptor/milestone/occupation in profiles & character tables REQUIRE anchor `[#ID | YYYY-MM-DD]`]

## 5. Pipeline Gates
- [WATCHDOG: interpreting dynamics/motives in threads mentioning third parties REQUIRE all references audited via Entity Watchdog (`--check-watchdog-gate` exit 0); `checklist.py` / `thread_checklist.py` init programmatically blocked until 100% resolution]
- [DELTA-TRIAGE: closing/marking pending threads redundant REQUIRE System-1 `thread_checklist.py -C <chat_id> --auto-triage-delta` under `thread-supervisor`; negative findings (all threads corroborate baseline, zero deep dives) = fully legitimate]
- [FRAUD = any of: (1) resolve threads redundant manually without `--auto-triage-delta` (2) self-invented saturation labels bypassing System-1 triage (3) direct DB tampering (`sqlite3 chat.db "UPDATE thread_audit_checklist..."`)]

## 6. Serendipitous Discovery (Cross-Domain By-Catch)
- [BY-CATCH: high-salience finding outside own domain REQUIRE capture verbatim quote + `[#ID | YYYY-MM-DD]` -> route via `query_chat.py --record-facts-batch` or to coordinator for routing (sphere/entity/chapter) !FORBID discarding out-of-scope evidence]
