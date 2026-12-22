"""Bounded runtime observations; frozen evaluation vocabularies stay independent."""

REPORT_FILING_EVIDENCE_ABSENT = "report_filing_evidence_absent"
REPORT_FILING_EXTRACTION_ABSENT = "report_filing_extraction_absent"
MAX_DIAGNOSTIC_REASONS = 64
PRODUCT_RETRIEVAL_REJECTION_CODES = frozenset({
    "product_fusion_variant_inventory_invalid",
    "product_fusion_scope_mismatch",
    "product_fusion_query_inventory_invalid",
    "product_fusion_source_ranking_invalid",
    "product_fusion_chunk_identity_mismatch",
    "product_fusion_policy_scope_mismatch",
    "product_fusion_package_invalid",
    "product_fusion_package_digest_mismatch",
})


RESEARCH_DIAGNOSTIC_CODES = frozenset(
    {
        "transport_failure",
        "schema_invalid",
        "oversized_output",
        "graph_invalid",
        "planner_graph_empty_without_flags",
        "planner_graph_incomplete",
        "planner_graph_duplicate_local_id",
        "planner_graph_unbound_synthesis",
        "planner_graph_duplicate_reference",
        "planner_graph_self_reference",
        "planner_graph_unknown_need_reference",
        "planner_graph_unknown_synthesis_reference",
        "planner_graph_forward_reference",
        "planner_graph_unconsumed_need",
        "planner_graph_cycle",
        "planner_graph_canonicalization_failed",
        "graphless_ambiguity",
        "graphless_unsupported_requirement",
        "graphless_ambiguity_and_unsupported_requirement",
        "absent_plan",
        "authority_access_agreement",
        "planner_consistency",
        "policy_authorization",
        "policy_context_authority_mismatch",
        "policy_context_source_unapproved",
        "policy_context_unclassified",
        "policy_authorization_unclassified",
        "policy_semantic_requirements_non_ready",
        "policy_knowledge_access_not_permitted",
        "policy_approved_scope_missing",
        "policy_non_ready_unclassified",
        "policy_scope_source_bindings_empty",
        "policy_scope_source_bindings_limit",
        "policy_scope_filing_forms_limit",
        "policy_plan_digest_mismatch",
        "policy_source_binding_digest_mismatch",
        "policy_scope_duplicate_source_ids",
        "policy_scope_duplicate_filing_forms",
        "policy_scope_document_forms_missing",
        "policy_scope_cutoff_noncanonical",
        "policy_approval_digest_invalid",
        "root_construction",
        "need_binding",
        "need_binding_unclassified",
        "need_binding_plan_mismatch",
        "need_binding_need_unknown",
        "need_binding_access_noncanonical",
        "need_binding_authority_count",
        "need_binding_record_broadening",
        "need_binding_record_order",
        "need_binding_filing_broadening",
        "need_binding_filing_order",
        "need_binding_metric_missing",
        "need_binding_metric_unknown",
        "need_binding_metric_missing_or_unknown",
        "need_binding_period_missing",
        "need_binding_period_unparseable",
        "need_binding_metric_period_unavailable",
        "resolved_plan_validation",
        "identity_lookup_exhausted",
    }
)


POLICY_SEMANTIC_FLAGS = frozenset({
    "filing_form", "fiscal_period", "macro", "multiple_capabilities", "news",
    "persistence_execution", "provider_selection", "retrieval_execution", "social",
    "source_policy_override", "unsupported_filing_form", "unsafe_request",
})

RESEARCH_DIAGNOSTIC_CODES = RESEARCH_DIAGNOSTIC_CODES | {
    "mixed_input_contract_mismatch", "mixed_gatherer_missing", "mixed_gathering_failed",
    "mixed_gathering_contract_invalid", "mixed_replay_access_mismatch",
    "mixed_manifest_validation_failed", "mixed_citation_validation_failed",
    "mixed_synthesis_failed", "mixed_synthesis_contract_invalid",
    "mixed_synthesis_citation_broadening", "mixed_synthesis_result_invalid",
    "mixed_answer_validation_failed", "mixed_persistence_failed",
    "evidence_acceptance_manifest_mismatch", "evidence_acceptance_unbound_passage",
    "evidence_acceptance_conflicting_passage", "evidence_acceptance_input_invalid",
    "evidence_acceptance_output_invalid", "evidence_acceptance_response_incomplete",
    "comparison_requires_bounded_completion_request", "comparison_dispatch_halted",
    "journey_evidence_absent", REPORT_FILING_EVIDENCE_ABSENT,
    REPORT_FILING_EXTRACTION_ABSENT, "unclassified",
    "report_build_unavailable", "report_evidence_invalid",
    "singleton_scope_projection_failed",
    "product_metric_definition_ambiguous", "product_structured_metric_unsupported",
    "annual_observation_ambiguous",
    "request_source_cutoff_fidelity",
} | PRODUCT_RETRIEVAL_REJECTION_CODES | {
    f"policy_semantic_flag_{field}_{flag}"
    for field in ("ambiguities", "unsupported_requirements") for flag in POLICY_SEMANTIC_FLAGS
} | {f"policy_semantic_flag_count_{count}" for count in range(1, 33)}


def research_diagnostic_reasons(codes) -> tuple[str, ...]:
    reasons = []
    for code in codes:
        safe = code if type(code) is str and code in RESEARCH_DIAGNOSTIC_CODES else "unclassified"
        if safe not in reasons:
            reasons.append(safe)
        if len(reasons) == MAX_DIAGNOSTIC_REASONS:
            break
    return tuple(reasons) or ("unclassified",)
