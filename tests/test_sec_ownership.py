from __future__ import annotations

from datetime import date, datetime, timezone


from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import build_document_snapshot, build_static_registry
from stock_mates.retrieval.sec_ownership import ownership_document_id
from stock_mates.retrieval.sec_primary_filing import canonical_sec_archive_url


def _policy():
    return next(
        policy
        for policy in build_static_registry().source_policies
        if policy.policy_id == "sec-edgar.public-data"
    )


def _filing(form: str = "4", **updates: object) -> SecFiling:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "cik": "0000999001",
        "form_type": form,
        "accession_number": "0000999001-26-000003",
        "filing_date": date(2026, 2, 1),
        "report_date": date(2026, 1, 31),
        "acceptance_datetime": datetime(2026, 2, 1, 10, 30, tzinfo=timezone.utc),
        "primary_document": "form4.xml",
        "metadata": ProviderMetadata(provider="sec_edgar", source="fixture"),
    }
    values.update(updates)
    return SecFiling(**values)


def _snapshot(
    filing: SecFiling | None = None,
    *,
    media_type: str = "application/xml",
    **updates: object,
):
    filing = filing or _filing()
    values: dict[str, object] = {
        "source_id": "sec-edgar",
        "subject_type": "cik",
        "subject_id": filing.cik,
        "document_id": ownership_document_id(
            cik=filing.cik,
            accession=filing.accession_number,
            form=filing.form_type,
        ),
        "source_version_id": filing.accession_number,
        "published_at": filing.acceptance_datetime,
        "captured_at": datetime(2026, 7, 25, tzinfo=timezone.utc),
        "media_type": media_type,
        "source_url": canonical_sec_archive_url(
            cik=filing.cik,
            accession=filing.accession_number,
            primary_document=filing.primary_document or "",
        ),
        "content": (
            "<ownershipDocument><issuerCik>0000999001</issuerCik></ownershipDocument>"
        ),
        "source_policy": _policy(),
    }
    values.update(updates)
    return build_document_snapshot(**values)


def test_space_bearing_ownership_forms_lower_case_deterministically() -> None:
    for form, token in (
        ("SC 13D", "sc 13d"),
        ("SC 13G", "sc 13g"),
        ("SCHEDULE 13D", "schedule 13d"),
        ("SCHEDULE 13G", "schedule 13g"),
    ):
        filing = _filing(form, primary_document="ownership.xml")
        assert ownership_document_id(
            cik=filing.cik,
            accession=filing.accession_number,
            form=form,
        ) == (
            f"sec-edgar:{filing.cik}:{filing.accession_number}:"
            f"{token}:ownership-xml"
        )
