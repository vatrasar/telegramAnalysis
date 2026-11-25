"""Cast of Characters SQLite staging, verification, and Markdown rendering engine."""

from .store import (
    ensure_cast_table,
    upsert_cast_row,
    upsert_cast_rows_batch,
    list_cast_rows,
    delete_cast_row,
    list_missing_entities,
    check_cast_gate,
)
from .verifier import (
    verify_cast_rows,
    build_cast_verification_questions,
)
from .renderer import (
    render_cast_markdown,
    write_cast_markdown,
)

__all__ = [
    "ensure_cast_table",
    "upsert_cast_row",
    "upsert_cast_rows_batch",
    "list_cast_rows",
    "delete_cast_row",
    "list_missing_entities",
    "check_cast_gate",
    "verify_cast_rows",
    "build_cast_verification_questions",
    "render_cast_markdown",
    "write_cast_markdown",
]
