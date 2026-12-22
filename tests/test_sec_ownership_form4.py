from __future__ import annotations

import ast
import json
from datetime import date, datetime, timezone
from pathlib import Path


from stock_mates.data.schemas import ProviderMetadata, SecFiling
from stock_mates.retrieval import (
    build_document_snapshot,
    build_static_registry,
    extract_sec_filing,
)
from stock_mates.retrieval.contracts import SourcePolicy
from stock_mates.retrieval.sec_primary_filing import (
    build_sec_primary_filing_metadata,
    canonical_sec_archive_url,
)


def _policy(**updates: object) -> SourcePolicy:
    base = next(
        policy
        for policy in build_static_registry().source_policies
        if policy.policy_id == "sec-edgar.public-data"
    )
    values = base.model_dump(mode="json")
    values.update(updates)
    return SourcePolicy(**values)


def test_provider_modules_have_no_storage_writes() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "stock_mates" / "data"
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("stock_mates.storage")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value.id == "storage":
                    raise AssertionError(f"provider storage reference in {path}")


def test_def14a_extraction_unchanged() -> None:
    from stock_mates.retrieval.documents import build_document_snapshot as build_snap
    from stock_mates.data.schemas import SecFiling as Filing

    filing = Filing(
        symbol="AAPL",
        cik="0000999001",
        form_type="DEF 14A",
        accession_number="0000999001-26-000010",
        filing_date=date(2026, 3, 1),
        report_date=date(2026, 2, 28),
        acceptance_datetime=datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc),
        primary_document="def14a.htm",
        metadata=ProviderMetadata(provider="sec_edgar", source="fixture"),
    )
    html = "<html><body><h1>Proxy Statement</h1><p>Item discussion.</p></body></html>"
    snapshot = build_snap(
        source_id="sec-edgar",
        subject_type="cik",
        subject_id=filing.cik,
        document_id=f"sec-edgar:{filing.cik}:{filing.accession_number}:def 14a:primary",
        source_version_id=filing.accession_number,
        published_at=filing.acceptance_datetime,
        captured_at=datetime(2026, 7, 26, tzinfo=timezone.utc),
        media_type="text/html",
        source_url=canonical_sec_archive_url(
            cik=filing.cik,
            accession=filing.accession_number,
            primary_document=filing.primary_document or "",
        ),
        content=html,
        source_policy=_policy(),
    )
    metadata = build_sec_primary_filing_metadata(snapshot=snapshot, filing=filing)
    manifest, sections = extract_sec_filing(snapshot, metadata)
    assert manifest.form == "DEF 14A"
    assert manifest.typed_outcomes == ()
    assert sections
