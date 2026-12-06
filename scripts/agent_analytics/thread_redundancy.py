"""Thread re-read and cross-agent redundancy analyzer with multi-tier inspection depth classification."""

import re
from typing import Dict, Any, List, Set

# Regex matching thread-reading flags and their argument tail up to shell/quote boundaries
THREAD_ARG_REGEX = re.compile(
    r'(?:^|\s)(-ts|--thread-snippets|-t|--thread|--watchdog-check|--skip-thread|--inspect-thread|--mark-inspected)\s+([^\n;|&>"\']+)'
)
_FULL_THREAD_FLAG_RE = re.compile(r'(?:^|\s)(?:-t|--thread)(?:\s|$)')


def _extract_thread_ids(cmd: str) -> List[str]:
    """Extract thread IDs from query_chat thread-reading flags (supporting multi-ID -ts)."""
    matches: List[str] = []
    for flag, tail in THREAD_ARG_REGEX.findall(cmd):
        tokens = tail.split()
        if flag in ("-ts", "--thread-snippets", "-t", "--thread"):
            for tok in tokens:
                if tok.startswith("-"):
                    break
                for tid in tok.split(","):
                    tid = tid.strip()
                    if tid and not tid.startswith("-") and len(tid) >= 3:
                        matches.append(tid)
        elif tokens:
            for tid in tokens[0].split(","):
                tid = tid.strip()
                if tid and not tid.startswith("-") and len(tid) >= 3:
                    matches.append(tid)
    return matches


def classify_read_type(cmd: str, cache_hit: bool = False) -> str:
    """Classify inspection depth into FULL, CACHE_HIT, PARTIAL, or METADATA."""
    cmd_lower = cmd.lower()

    # Metadata / summary queries (zero or minimal transcript dialogue)
    if any(k in cmd_lower for k in ["--summary-only", "--watchdog-check", "--skip-thread", "--mark-inspected", "--watchdog-status"]):
        return "METADATA"

    # Partial / snippet queries (only focused 5-10 message windows or snippets)
    if any(k in cmd_lower for k in ["--thread-snippets", " -ts ", "--inspect-context", "-w ", "--window "]):
        return "PARTIAL"

    # Full dialogue text dump (-t or --thread), or SQLite cache interception
    if _FULL_THREAD_FLAG_RE.search(cmd):
        return "CACHE_HIT" if cache_hit else "FULL"

    return "PARTIAL"


def extract_all_commands(tree: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Recursively collect all commands executed across coordinator and subagents."""
    commands = []
    conv_id = tree.get("conversation_id", "")
    role = tree.get("role") or tree.get("type_name") or ("Root Agent" if tree.get("depth", 0) == 0 else "Subagent")

    executions = tree.get("command_executions")
    if isinstance(executions, list) and executions:
        for ex in executions:
            cmd = ex.get("command", "")
            if cmd:
                commands.append({
                    "conversation_id": conv_id,
                    "role": role,
                    "depth": tree.get("depth", 0),
                    "command": cmd,
                    "exit_code": ex.get("exit_code"),
                    "cache_hit": bool(ex.get("cache_hit", False)),
                    "status": ex.get("status", ""),
                })
    else:
        for cmd in tree.get("commands", []):
            commands.append({
                "conversation_id": conv_id,
                "role": role,
                "depth": tree.get("depth", 0),
                "command": cmd,
                "exit_code": None,
                "cache_hit": False,
                "status": "",
            })

    for child in tree.get("children", []):
        commands.extend(extract_all_commands(child))

    return commands


def analyze_thread_redundancy(tree: Dict[str, Any]) -> Dict[str, Any]:
    """Analyze thread inspection frequency, categorizing by FULL, CACHE_HIT, PARTIAL, and METADATA tiers."""
    commands = extract_all_commands(tree)

    thread_accesses: Dict[str, List[Dict[str, Any]]] = {}
    agent_thread_map: Dict[str, Set[str]] = {}

    total_full = 0
    total_cache_hits = 0
    total_partial = 0
    total_metadata = 0
    total_failed_reads = 0

    for item in commands:
        cmd = item["command"]
        role = item["role"]
        conv_id = item["conversation_id"]
        exit_code = item.get("exit_code")
        cache_hit = bool(item.get("cache_hit", False))

        matches = _extract_thread_ids(cmd)
        if not matches:
            continue

        if exit_code is not None and exit_code != 0:
            total_failed_reads += len(matches)
            continue

        read_type = classify_read_type(cmd, cache_hit=cache_hit)
        if read_type == "FULL":
            total_full += len(matches)
        elif read_type == "CACHE_HIT":
            total_cache_hits += len(matches)
        elif read_type == "PARTIAL":
            total_partial += len(matches)
        else:
            total_metadata += len(matches)

        for tid in matches:
            if tid not in thread_accesses:
                thread_accesses[tid] = []

            thread_accesses[tid].append({
                "conversation_id": conv_id,
                "role": role,
                "read_type": read_type,
                "command": cmd
            })

            if role not in agent_thread_map:
                agent_thread_map[role] = set()
            agent_thread_map[role].add(tid)

    total_reads = sum(len(acc) for acc in thread_accesses.values())
    unique_threads = len(thread_accesses)
    redundancy_ratio = round(total_reads / max(1, unique_threads), 2)

    single_read_count = 0
    multi_read_count = 0
    cross_agent_count = 0
    intra_agent_count = 0

    thread_details: List[Dict[str, Any]] = []

    for tid, accesses in thread_accesses.items():
        total_acc = len(accesses)
        roles_involved: Dict[str, Dict[str, int]] = {}
        agent_access_counts: Dict[str, int] = {}

        n_full = 0
        n_cache = 0
        n_partial = 0
        n_meta = 0

        for a in accesses:
            r = a["role"]
            rt = a["read_type"]
            cid = a["conversation_id"]
            agent_access_counts[cid] = agent_access_counts.get(cid, 0) + 1

            if r not in roles_involved:
                roles_involved[r] = {"FULL": 0, "CACHE_HIT": 0, "PARTIAL": 0, "METADATA": 0}
            roles_involved[r][rt] = roles_involved[r].get(rt, 0) + 1

            if rt == "FULL":
                n_full += 1
            elif rt == "CACHE_HIT":
                n_cache += 1
            elif rt == "PARTIAL":
                n_partial += 1
            else:
                n_meta += 1

        distinct_roles = len(roles_involved)
        distinct_agents = len(agent_access_counts)

        is_cross_agent = distinct_agents > 1 or distinct_roles > 1
        is_intra_agent = any(cnt > 1 for cnt in agent_access_counts.values())

        if total_acc == 1:
            single_read_count += 1
        else:
            multi_read_count += 1
            if is_cross_agent:
                cross_agent_count += 1
            if is_intra_agent:
                intra_agent_count += 1

        thread_details.append({
            "thread_id": tid,
            "read_count": total_acc,
            "full_reads": n_full,
            "cache_hit_reads": n_cache,
            "partial_reads": n_partial,
            "metadata_reads": n_meta,
            "distinct_agents_count": distinct_agents,
            "distinct_roles_count": distinct_roles,
            "is_cross_agent": is_cross_agent,
            "is_intra_agent": is_intra_agent,
            "roles_breakdown": roles_involved,
            "redundant_reads": max(0, total_acc - 1)
        })

    # Sort descending by full_reads first, then total read_count
    thread_details.sort(key=lambda x: (x["full_reads"], x["read_count"]), reverse=True)
    total_redundant_operations = sum(t["redundant_reads"] for t in thread_details)

    # Cross-subagent overlap analysis
    agent_overlap_pairs = []
    roles = list(agent_thread_map.keys())
    for i in range(len(roles)):
        for j in range(i + 1, len(roles)):
            r1, r2 = roles[i], roles[j]
            intersection = agent_thread_map[r1].intersection(agent_thread_map[r2])
            if intersection:
                agent_overlap_pairs.append({
                    "role_a": r1,
                    "role_b": r2,
                    "shared_threads_count": len(intersection),
                    "shared_threads": sorted(list(intersection))[:5]
                })

    agent_overlap_pairs.sort(key=lambda x: x["shared_threads_count"], reverse=True)

    return {
        "total_thread_read_commands": total_reads,
        "total_full_reads": total_full,
        "total_cache_hits": total_cache_hits,
        "total_partial_reads": total_partial,
        "total_metadata_reads": total_metadata,
        "total_failed_read_commands": total_failed_reads,
        "unique_threads_accessed": unique_threads,
        "redundancy_ratio": redundancy_ratio,
        "single_read_threads": single_read_count,
        "multi_read_threads": multi_read_count,
        "cross_agent_re_read_threads": cross_agent_count,
        "intra_agent_re_read_threads": intra_agent_count,
        "total_redundant_operations": total_redundant_operations,
        "top_re_read_threads": thread_details[:25],
        "agent_overlap_pairs": agent_overlap_pairs[:10]
    }


def render_thread_redundancy_table(metrics: Dict[str, Any]) -> str:
    """Format thread redundancy metrics as an ASCII report table with inspection tiers."""
    failed_reads = metrics.get("total_failed_read_commands", 0)
    lines = [
        "=" * 96,
        "🔄 THREAD RE-READ & REDUNDANCY AUDIT REPORT (WITH INSPECTION TIERS)",
        "=" * 96,
        f"Total Thread Read Commands:   {metrics.get('total_thread_read_commands', 0)}",
        f"  • FULL_READ (Entire text):   {metrics.get('total_full_reads', 0):>4}  (High token impact: 1.5k-10k tokens each)",
        f"  • CACHE_HIT (SQLite cache):  {metrics.get('total_cache_hits', 0):>4}  (Low token impact: pre-verified anchors only)",
        f"  • PARTIAL_READ (Snippets):   {metrics.get('total_partial_reads', 0):>4}  (Low token impact: 200-500 tokens each)",
        f"  • METADATA_READ (Summaries): {metrics.get('total_metadata_reads', 0):>4}  (Near-zero token impact: 50-100 tokens each)",
    ]
    if failed_reads > 0:
        lines.append(
            f"Excluded Failed Commands:     {failed_reads} (exit_code != 0, e.g. CLI usage errors)"
        )
    lines.extend([
        f"Unique Threads Accessed:      {metrics.get('unique_threads_accessed', 0)}",
        f"Global Redundancy Ratio:      {metrics.get('redundancy_ratio', 1.0)}x reads per unique thread",
        f"Redundant Operations:         {metrics.get('total_redundant_operations', 0)} avoidable re-reads",
        f"Threads Read Once (Optimal):  {metrics.get('single_read_threads', 0)}",
        f"Threads Re-Read Multiple:     {metrics.get('multi_read_threads', 0)} (Cross-Agent: {metrics.get('cross_agent_re_read_threads', 0)}, Intra-Agent: {metrics.get('intra_agent_re_read_threads', 0)})",
        "-" * 96,
        "TOP RE-READ THREADS (CLASSIFIED BY INSPECTION DEPTH):",
        f"{'Thread ID':<26} {'Total':<6} {'Full':<5} {'Cache':<6} {'Part':<5} {'Meta':<5} {'Accessing Subagents & Details'}",
        "-" * 96
    ])

    for t in metrics.get("top_re_read_threads", [])[:15]:
        tid_trunc = t["thread_id"][:24]
        agent_strs = []
        for r, counts in t["roles_breakdown"].items():
            short_r = r.split(" - ")[-1][:16]
            details = []
            if counts.get("FULL", 0) > 0:
                details.append(f"{counts['FULL']}F")
            if counts.get("CACHE_HIT", 0) > 0:
                details.append(f"{counts['CACHE_HIT']}C")
            if counts.get("PARTIAL", 0) > 0:
                details.append(f"{counts['PARTIAL']}P")
            if counts.get("METADATA", 0) > 0:
                details.append(f"{counts['METADATA']}M")
            agent_strs.append(f"{short_r} ({'+'.join(details)})")

        agents_display = ", ".join(agent_strs)
        lines.append(
            f"{tid_trunc:<26} {t['read_count']:<6} {t['full_reads']:<5} {t.get('cache_hit_reads', 0):<6} {t['partial_reads']:<5} {t['metadata_reads']:<5} {agents_display[:38]}"
        )

    overlaps = metrics.get("agent_overlap_pairs", [])
    if overlaps:
        lines.append("-" * 96)
        lines.append("CROSS-SUBAGENT THREAD CONTENTION / OVERLAP:")
        lines.append(f"{'Subagent A':<30} {'Subagent B':<30} {'Shared Threads'}")
        lines.append("-" * 96)
        for pair in overlaps[:6]:
            r_a = pair["role_a"].split(" - ")[-1][:28]
            r_b = pair["role_b"].split(" - ")[-1][:28]
            lines.append(f"{r_a:<30} {r_b:<30} {pair['shared_threads_count']:>5} threads")

    lines.append("=" * 96)
    return "\n".join(lines)
