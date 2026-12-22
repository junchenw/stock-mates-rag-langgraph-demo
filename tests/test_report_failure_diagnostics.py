
def test_diagnostic_reasons_are_capped_and_deduplicated():
    from stock_mates.research.diagnostics import MAX_DIAGNOSTIC_REASONS, RESEARCH_DIAGNOSTIC_CODES, research_diagnostic_reasons
    codes = sorted(RESEARCH_DIAGNOSTIC_CODES)
    assert len(codes) > MAX_DIAGNOSTIC_REASONS
    reasons = research_diagnostic_reasons([*codes, *codes])
    assert reasons == tuple(codes[:MAX_DIAGNOSTIC_REASONS])
    assert research_diagnostic_reasons(["not-a-code", "not-a-code"]) == ("unclassified",)
