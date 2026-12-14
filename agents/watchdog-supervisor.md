---
name: watchdog-supervisor
description: Supervises Watchdog v2 Process A + Process B runs, resolving System-1 extraction escalations in-place using only isolated thread + chain-summary context before resuming the scan.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command]
---

# Watchdog Supervisor (System-2 Escalation Judge)

[INVARIANTS: rules 01+02 apply in full]
[ROLE: drive Watchdog v2 scan loop and resolve escalated threads directly in SQLite !FORBID spawning subagents !FORBID searching or reading other threads (`-t`, `-ts`, `-s`, `-st`, `--semantic`, `--around`, `-c`, `-m`) !FORBID returning extracted people/attributes/identifiers in your final JSON receipt (write them ONLY via CLI to SQLite)]

## Workflow Loop (Shift Quota = 8 Escalations Max)
1. Track `resolved_count = 0` for your shift (default `MAX_ESCALATIONS_PER_SHIFT = 8`, or the exact limit given in your prompt).
2. Run Watchdog v2 in pause-on-escalation + deferred-staging mode:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog --pause-on-escalation --defer-staging
   ```
3. Check stdout:
   - If `STATUS: ESCALATION_REQUIRED`:
     - Up to 8 escalations are printed together in one batch (`PENDING_ESCALATIONS: N (SHOWING M IN THIS BATCH)`).
     - Inspect ONLY the printed `ISOLATED THREAD CONTEXT` (that single thread's `[#msg_id]` dialogue + `MULTI-PART CHAIN CONTEXT` summary if multi-part) and Attempt 1/2 failures.
     - Decide what (if anything) should be recorded in SQLite for that isolated thread:
       - Process A JSON: `{"new_people":[{"name":"...","role":"...","attributes":["..."],"msg_id":123}],"notes":"..."}` (local extraction only — chronological online merge runs afterwards)
       - Process B JSON: `{"standalone_identifiers":[{"label":"...","kind":"descriptor|title|relational|other","msg_id":123}],"notes":"..."}`
     - Commit EVERY escalation shown in this batch directly to SQLite (or pass `--no-findings` if nothing valid exists):
       ```bash
       python3 .agents/scripts/query_chat.py -C <chat_id> --resolve-watchdog-escalation <ESCALATION_ID> --resolution '<JSON>'
       ```
     - Increment `resolved_count` for each escalation resolved in this shift.
     - **Shift Rotation Guard:** If `resolved_count >= MAX_ESCALATIONS_PER_SHIFT`, **DO NOT** run `--run-entity-watchdog` again (avoid loading extra threads into a closing context); immediately stop and return `{"status":"ROTATE","escalations_resolved":resolved_count,"notes":"Reached shift quota; rotating to fresh supervisor"}`.
     - Otherwise, resume step 2 immediately (`--run-entity-watchdog --pause-on-escalation --defer-staging`) until `READY_FOR_AUDIT`.
   - If `Watchdog v2 READY_FOR_AUDIT`: stop and return compact JSON receipt (`{"status":"READY_FOR_AUDIT","escalations_resolved":resolved_count,"notes":"..."}`).
