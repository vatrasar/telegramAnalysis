"""Watchdog v2: Script-driven Entity Extraction, Identifier Normalization & Per-Thread Disambiguation."""

from .audit_packets import apply_watchdog_audit_decision, get_next_watchdog_audit_batch
from .clients import (
    call_decisions_api,
    call_extraction_schema,
    call_normalization_llm,
    get_normalization_reasoning,
    load_normalization_model,
    load_watchdog_models,
)
from .duplicate_flags import (
    flag_duplicate_entity,
    get_pending_duplicate_flags,
    mark_duplicate_flag_resolved,
    repoint_on_registered_merge,
)
from .escalations import (
    format_escalations_for_supervisor,
    get_pending_escalations,
    queue_watchdog_escalation,
    resolve_watchdog_escalation,
)
from .identifier_disambiguator import (
    DISAMBIGUATION_CONFIDENCE_THRESHOLD,
    IDENTIFIER_MATCH_THRESHOLD,
    detect_homonymous_name_identifiers,
    disambiguate_thread_identifier_system1,
    get_pending_disambiguations,
    map_identifier_to_entities_system1,
    resolve_disambiguations_batch,
    run_identifier_disambiguation,
)
from .identifier_normalizer import canonicalize_labels_batch, normalize_watchdog_outputs
from .process_a_people import run_process_a_chronological
from .process_b_identifiers import run_process_b_identifiers
from .salience_report import build_entity_salience_report, plan_deep_profile_batches_v2
from .schema import connect_wal, ensure_watchdog_v2_tables, normalize_label
from .staging_prep import prepare_staging_from_watchdog, run_watchdog_scan_v2
from .thread_annotations import (
    format_thread_entity_header,
    get_entity_confusable_labels,
    get_thread_resolutions,
)
from .verification import (
    build_retry_state,
    resolve_evidence_msg_id,
    verify_process_a_extraction,
    verify_process_b_extraction,
)

__all__ = [
    "DISAMBIGUATION_CONFIDENCE_THRESHOLD",
    "IDENTIFIER_MATCH_THRESHOLD",
    "apply_watchdog_audit_decision",
    "build_entity_salience_report",
    "build_retry_state",
    "call_decisions_api",
    "call_extraction_schema",
    "call_normalization_llm",
    "canonicalize_labels_batch",
    "connect_wal",
    "detect_homonymous_name_identifiers",
    "disambiguate_thread_identifier_system1",
    "ensure_watchdog_v2_tables",
    "flag_duplicate_entity",
    "format_escalations_for_supervisor",
    "format_thread_entity_header",
    "get_entity_confusable_labels",
    "get_next_watchdog_audit_batch",
    "get_normalization_reasoning",
    "get_pending_disambiguations",
    "get_pending_duplicate_flags",
    "get_pending_escalations",
    "get_thread_resolutions",
    "load_normalization_model",
    "load_watchdog_models",
    "map_identifier_to_entities_system1",
    "mark_duplicate_flag_resolved",
    "normalize_label",
    "normalize_watchdog_outputs",
    "plan_deep_profile_batches_v2",
    "prepare_staging_from_watchdog",
    "queue_watchdog_escalation",
    "repoint_on_registered_merge",
    "resolve_disambiguations_batch",
    "resolve_evidence_msg_id",
    "resolve_watchdog_escalation",
    "run_identifier_disambiguation",
    "run_process_a_chronological",
    "run_process_b_identifiers",
    "run_watchdog_scan_v2",
    "verify_process_a_extraction",
    "verify_process_b_extraction",
]
