#!/usr/bin/env python3
"""Thread Vector Indexer with OpenRouter & Local Embedding Support (Multi-Chat Aware).

Embeds conversation threads and computes cosine similarity for psychological concept retrieval.

Supported modes:
1. OpenRouter / OpenAI API: Uses standard library urllib (zero dependencies needed).
2. Local Sentence-Transformers: Runs on local GPU (RTX 4060) or CPU.
3. Zero-dependency Fallback: SQLite FTS5 BM25 search.
"""

import os
import sys
import argparse

# Ensure project/scripts directory is on sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common.config import load_config  # noqa: F401
from vector_engine import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    is_local_ml_available,
    serialize_vector,
    deserialize_vector,
    dot_product,
    fetch_openrouter_embeddings,
    init_vector_table,
    index_threads,
    index_facts,
    search_semantic_batch,
    search_semantic,
    search_semantic_facts,
)


def main():
    parser = argparse.ArgumentParser(
        description="Embed conversation threads and discovered facts for semantic search (multi-chat aware)."
    )
    parser.add_argument("--db", default="chat.db", help="Path to SQLite database")
    parser.add_argument("--index", action="store_true", help="Run indexing on threads")
    parser.add_argument("--index-facts", action="store_true", help="Run indexing on discovered facts")
    parser.add_argument("--chat", "-C", type=str, help="Filter indexing or search to a specific chat (id or name)")
    parser.add_argument("--force", action="store_true", help="Force re-indexing of already embedded items")
    parser.add_argument(
        "--concurrency", "-c", type=int, help="Number of concurrent API workers for embedding batches (default: 4)"
    )
    parser.add_argument("--search", type=str, help="Semantic search query on threads")
    parser.add_argument("--search-facts", "--semantic-facts", dest="search_facts", type=str, help="Semantic search query on discovered facts")
    parser.add_argument("--subject", type=str, help="Target subject individual being profiled or queried (e.g. 'Ismi' vs 'Szymon')")
    parser.add_argument("--top-k", type=int, default=5, help="Number of results to return")
    parser.add_argument("--model", type=str, help="Override model name")
    args = parser.parse_args()

    try:
        from common.scope import require_single_chat_or_all
        resolved_chat = require_single_chat_or_all(args.db, args.chat, allow_all=True)
    except ValueError as exc:
        print(f"[!] Error: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.index:
        index_threads(
            args.db,
            model_override=args.model,
            chat_filter=resolved_chat,
            force=args.force,
            concurrency_override=args.concurrency
        )
    elif args.index_facts:
        index_facts(
            args.db,
            chat_filter=resolved_chat,
            force=args.force,
            model_override=args.model
        )
    elif args.search_facts:
        f_results = search_semantic_facts(
            args.db,
            args.search_facts,
            top_k=args.top_k,
            chat_filter=resolved_chat,
            subject_filter=args.subject,
        )
        print(f"\n--- Top {len(f_results)} Semantic Matches for Facts: '{args.search_facts}' ---")
        for i, res in enumerate(f_results, 1):
            subj_lbl = f" | Subject: {res.get('subject')}" if res.get('subject') else ""
            print(f"\n[{i}] Fact #{res['fact_id']} | Category: {res.get('category')}{subj_lbl} | Score: {res.get('score')}")
            print(f"Summary: {res.get('fact_summary')}")
            print(f"Quote: {res.get('verbatim_quote')}")
            print("-" * 50)
    elif args.search:
        results = search_semantic(args.db, args.search, top_k=args.top_k, chat_filter=resolved_chat)
        print(f"\n--- Top {len(results)} Semantic Matches for: '{args.search}' ---")
        for i, res in enumerate(results, 1):
            c_label = res.get("chat_name", res.get("chat_id"))
            print(f"\n[{i}] Thread: {res['thread_id']} | Chat: {c_label} | Date: {res['start_date'][:10]} | Score: {res['score']}")
            print(f"Participants: {res['participants']}")
            snippet = res.get("snippet")
            if snippet and not snippet.get("is_full_thread") and snippet.get("formatted_snippet"):
                msg_range = f"#{snippet['start_msg_id']}-#{snippet['end_msg_id']} ({snippet['msg_count']} of {snippet['total_messages']} msgs)"
                print(f"   📍 Matched Snippet [{msg_range} | Chunk Score: {snippet.get('score', res['score'])}]:")
                print("   " + "-" * 50)
                for line in snippet["formatted_snippet"].split("\n"):
                    print(f"   {line}")
                print("   " + "-" * 50)
            else:
                lines = res["dialogue_text"].split("\n")
                preview = "\n".join(lines[:12])
                if len(lines) > 12:
                    preview += f"\n   ... ({len(lines) - 12} more messages in thread)"
                print(preview)
            print("-" * 50)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
