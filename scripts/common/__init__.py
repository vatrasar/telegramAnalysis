"""Common utilities and helpers for the telegramAnalysis pipeline."""

from common.config import get_workspace_root, get_config_path, load_config, get_api_key
from common.text import extract_text, parse_iso_date, compute_file_sha256, format_duration
from common.db import get_default_db_path, connect_db, table_exists, get_table_columns
from common.citation_tracker import (
    ensure_citations_table,
    record_citation,
    record_citations_from_text,
    get_cited_quotes_map,
    format_citation_guidance,
)
from common.spheres import (
    SphereSpec,
    SPHERE_SPECS,
    VALID_SPHERES,
    VALID_SPHERES_SET,
    SPHERE_BY_LETTER,
    SPHERE_RANGE_LABEL,
    SPHERE_SECTION_REGEX,
    parse_sphere_letters,
    get_spheres_manifest,
)
from common.chapters import (
    ChapterSpec,
    CHAPTER_SPECS,
    CHAPTER_BY_KEY,
    CHAPTER_KEY_TO_TARGET_AGENT,
    get_chapter_blueprints,
    get_canonical_h2_headings,
)

__all__ = [
    "get_workspace_root",
    "get_config_path",
    "load_config",
    "get_api_key",
    "extract_text",
    "parse_iso_date",
    "compute_file_sha256",
    "format_duration",
    "get_default_db_path",
    "connect_db",
    "table_exists",
    "get_table_columns",
    "ensure_citations_table",
    "record_citation",
    "record_citations_from_text",
    "get_cited_quotes_map",
    "format_citation_guidance",
    "SphereSpec",
    "SPHERE_SPECS",
    "VALID_SPHERES",
    "VALID_SPHERES_SET",
    "SPHERE_BY_LETTER",
    "SPHERE_RANGE_LABEL",
    "SPHERE_SECTION_REGEX",
    "parse_sphere_letters",
    "get_spheres_manifest",
    "ChapterSpec",
    "CHAPTER_SPECS",
    "CHAPTER_BY_KEY",
    "CHAPTER_KEY_TO_TARGET_AGENT",
    "get_chapter_blueprints",
    "get_canonical_h2_headings",
]
