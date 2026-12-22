from __future__ import annotations


def test_admission_survives_for_prior_ownership_families() -> None:
    from stock_mates.retrieval.sec_ownership import SEC_OWNERSHIP_ADMISSION_REGISTRY

    assert "4" in SEC_OWNERSHIP_ADMISSION_REGISTRY
    assert "13F-HR" in SEC_OWNERSHIP_ADMISSION_REGISTRY
    assert "SCHEDULE 13D" in SEC_OWNERSHIP_ADMISSION_REGISTRY
    assert "SCHEDULE 13G" in SEC_OWNERSHIP_ADMISSION_REGISTRY
    assert "SC 13D/A" not in SEC_OWNERSHIP_ADMISSION_REGISTRY
