from __future__ import annotations

import json


def _coverage_v2_inventory_and_spec():
    from test_structural_corpus_materialization import _application_v3_fixture
    from test_whole_filing_coverage import _issuer_identity

    from stock_mates.research.contracts import (
        ResearchQuestion,
        build_question_routing_input,
    )
    from stock_mates.research.whole_filing_coverage import (
        VerifiedFilingSelectorV4,
    )
    from stock_mates.research.whole_filing_coverage import (
        WholeFilingCoverageLimitsV2,
        build_whole_filing_coverage_policy_spec_v2,
        build_whole_filing_coverage_upstream_bounds_v1,
    )
    from tests.coverage_builders import build_whole_filing_coverage_inventory_for_v4_route

    inputs, document, build, chunks = _application_v3_fixture()
    filing = inputs.filings[0]
    policy_spec = build_whole_filing_coverage_policy_spec_v2(
        database_sha256="d" * 64,
        build_id=build.build_id,
        build_digest=build.build_digest,
        limits=WholeFilingCoverageLimitsV2(),
        calibration_result_digest="c" * 64,
        upstream_bounds=build_whole_filing_coverage_upstream_bounds_v1(),
    )
    inventory = build_whole_filing_coverage_inventory_for_v4_route(
        routing_input=build_question_routing_input(
            ResearchQuestion(symbol="AAPL", question="Annual filing overview")
        ),
        verified_filing_selector=VerifiedFilingSelectorV4(
            cik=filing.cik,
            form=filing.form,
            accession=filing.accession,
            snapshot_id=filing.snapshot_id,
            snapshot_digest=filing.snapshot_digest,
            acceptance_time=filing.acceptance_time,
            build_id=build.build_id,
            build_digest=build.build_digest,
        ),
        verified_route_digest="b" * 64,
        issuer_identity=_issuer_identity(),
        build=build,
        build_chunks=chunks,
        snapshots=inputs.snapshots,
        filing_metadata=inputs.filings,
        structural_documents=(document,),
        coverage_policy_spec_v2=policy_spec,
        source_database_sha256="d" * 64,
    )
    return inventory, policy_spec


def test_coverage_identity_names_no_model_price_or_cost():
    """#1205: the coverage bound is structural; no model, route, price or USD cost is part of it."""
    from stock_mates.research.whole_filing_coverage import (
        build_whole_filing_coverage_upstream_bounds_v1,
        frozen_whole_filing_coverage_calibration_result_v2,
        prospective_whole_filing_coverage_calibration_result_v2,
    )
    from stock_mates.research.whole_filing_summary import (
        default_whole_filing_summary_execution_profile_v4,
    )

    emitted = json.dumps([
        default_whole_filing_summary_execution_profile_v4().model_dump(mode="json"),
        build_whole_filing_coverage_upstream_bounds_v1().model_dump(mode="json"),
        frozen_whole_filing_coverage_calibration_result_v2().model_dump(mode="json"),
        prospective_whole_filing_coverage_calibration_result_v2().model_dump(mode="json"),
    ]).lower()
    for forbidden in ("gpt", "luna", "openai", "route", "pricing", "usd", "cost"):
        assert forbidden not in emitted, forbidden
