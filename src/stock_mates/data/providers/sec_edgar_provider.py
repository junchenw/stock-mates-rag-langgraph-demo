from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
import time
from typing import TYPE_CHECKING, Any, Callable

import httpx

from stock_mates.config import Settings
from stock_mates.data.exceptions import FilingInventoryError, ProviderDataValidationError, ProviderUnavailableError
from stock_mates.data.http_client import ProviderHttpClient
from stock_mates.data.providers.base import BaseProvider
from stock_mates.data.schemas import (
    CompanyIdentity,
    FundamentalMetric,
    ProviderMetadata,
    ProviderResult,
    ProviderStatus,
    QuarterlyFundamentalMetric,
    QuarterlyKeyMetric,
    SecFiling,
)
from stock_mates.data.sec_filing_selection import (
    SEC_DISCOVERY_FORM_FAMILY,
    SEC_MAX_FILINGS_PER_SYMBOL,
    select_sec_filings_with_form_aware_budget,
)

if TYPE_CHECKING:
    from stock_mates.retrieval.contracts import SourcePolicy
    from stock_mates.retrieval.documents import DocumentSnapshot

# Re-exported from stock_mates.data.sec_filing_selection for existing imports.

SEC_TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
SEC_TARGET_FORMS = {
    "10-K",
    "10-Q",
    "8-K",
    "DEF 14A",
    "4",
    "13F-HR",
    "SC 13D",
    "SC 13G",
    "SCHEDULE 13D",
    "SCHEDULE 13G",
}
SEC_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
SEC_POLICY_ID = "sec-edgar.public-data"
_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_PRIMARY_DOCUMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class FactSpec:
    def __init__(self, metric: str, taxonomy: str, tags: Sequence[str], unit: str) -> None:
        self.metric = metric
        self.taxonomy = taxonomy
        self.tags = tuple(tags)
        self.unit = unit


FACT_SPECS = (
    FactSpec("revenues", "us-gaap", ("Revenues", "SalesRevenueNet"), "USD"),
    FactSpec("net_income", "us-gaap", ("NetIncomeLoss",), "USD"),
    FactSpec("assets", "us-gaap", ("Assets",), "USD"),
    FactSpec("liabilities", "us-gaap", ("Liabilities",), "USD"),
    FactSpec(
        "equity",
        "us-gaap",
        (
            "StockholdersEquity",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ),
        "USD",
    ),
    FactSpec(
        "cash",
        "us-gaap",
        (
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        ),
        "USD",
    ),
    FactSpec("shares_outstanding", "dei", ("EntityCommonStockSharesOutstanding",), "shares"),
)

ANNUAL_FACT_SPECS = (
    FactSpec(
        "revenues",
        "us-gaap",
        (
            "Revenues",
            "RevenuesNetOfInterestExpense",
            "SalesRevenueNet",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
        ),
        "USD",
    ),
    FactSpec("net_income", "us-gaap", ("NetIncomeLoss",), "USD"),
    FactSpec(
        "non_contract_revenue",
        "us-gaap",
        (
            "RevenueNotFromContractWithCustomer",
            "RevenueNotFromContractWithCustomerExcludingInterestIncome",
        ),
        "USD",
    ),
)


KEY_METRIC_SPECS = (
    FactSpec("operating_cash_flow", "us-gaap", ("NetCashProvidedByUsedInOperatingActivities",), "USD"),
    FactSpec("capital_expenditures", "us-gaap", ("PaymentsToAcquirePropertyPlantAndEquipment",), "USD"),
    FactSpec("cash_and_equivalents", "us-gaap", ("CashAndCashEquivalentsAtCarryingValue",), "USD"),
    FactSpec("remaining_performance_obligations", "us-gaap", ("RevenueRemainingPerformanceObligation",), "USD"),
    # #1098: company-level filing facts for report-key-metrics.v4. Two-tag metrics list the
    # preferred tag first; selection, not storage, applies that order.
    FactSpec("operating_income", "us-gaap", ("OperatingIncomeLoss",), "USD"),
    FactSpec("research_and_development", "us-gaap", ("ResearchAndDevelopmentExpense",), "USD"),
    FactSpec("selling_general_and_administrative", "us-gaap",
             ("SellingGeneralAndAdministrativeExpense",), "USD"),
    FactSpec("share_repurchases", "us-gaap", ("PaymentsForRepurchaseOfCommonStock",), "USD"),
    FactSpec("dividends_paid", "us-gaap", ("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"), "USD"),
    FactSpec("long_term_debt", "us-gaap", ("LongTermDebt",), "USD"),
    FactSpec("long_term_debt_current", "us-gaap", ("LongTermDebtCurrent",), "USD"),
    FactSpec("long_term_debt_noncurrent", "us-gaap", ("LongTermDebtNoncurrent",), "USD"),
    FactSpec("current_marketable_securities", "us-gaap",
             ("MarketableSecuritiesCurrent", "ShortTermInvestments"), "USD"),
    # #1110: gate-only short-term borrowing facts. Net cash / net debt is a gap when the filing reports
    # any of them beyond the current portion of long-term debt; they join the calculation in #1196.
    FactSpec("commercial_paper", "us-gaap", ("CommercialPaper",), "USD"),
    FactSpec("short_term_borrowings", "us-gaap", ("ShortTermBorrowings",), "USD"),
    FactSpec("other_short_term_borrowings", "us-gaap", ("OtherShortTermBorrowings",), "USD"),
    FactSpec("debt_current", "us-gaap", ("DebtCurrent",), "USD"),
    # #1217: stand-ins for a standard figure the filing does not tag; each is shown on its own labelled line,
    # and only where the standard figure is absent (report_key_metrics._FALLBACKS).
    FactSpec("regulated_operating_revenue", "us-gaap", ("RegulatedAndUnregulatedOperatingRevenue",), "USD"),
    FactSpec("profit_loss", "us-gaap", ("ProfitLoss",), "USD"),
    # #1395: an operand of the derived gross margin only (report_derived_metrics), never a line of its own.
    FactSpec("gross_profit", "us-gaap", ("GrossProfit",), "USD"),
)
# Key metrics measured over a fiscal year-to-date period; every other key metric is an instant.
KEY_METRIC_DURATIONS = frozenset({
    "operating_cash_flow", "capital_expenditures", "operating_income",
    "research_and_development", "selling_general_and_administrative", "share_repurchases",
    "dividends_paid", "regulated_operating_revenue", "profit_loss", "gross_profit",
})


class TickerEntry:
    def __init__(self, *, symbol: str, cik: str, company_name: str, exchange: str | None) -> None:
        self.symbol = symbol
        self.cik = cik
        self.company_name = company_name
        self.exchange = exchange


class SecEdgarProvider(BaseProvider):
    name = "sec_edgar"

    def __init__(
        self,
        settings: Settings,
        *,
        request_delay_seconds: float = 0.11,
        transport: httpx.BaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self.request_delay_seconds = max(0.0, request_delay_seconds)
        self._user_agent = settings.sec_user_agent
        self.enabled = self._user_agent is not None
        self._ticker_cache: dict[str, TickerEntry] | None = None
        self._monotonic = monotonic
        self._sleeper = sleeper
        self._last_request_started_at: float | None = None
        headers = (
            {"User-Agent": self._user_agent, "Accept-Encoding": "gzip, deflate"}
            if self._user_agent is not None
            else None
        )
        self._client = ProviderHttpClient.from_settings(
            settings,
            provider=self.name,
            headers=headers,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def acquire_8k_snapshot(
        self,
        filing: SecFiling,
        *,
        source_policy: SourcePolicy,
        captured_at: datetime,
    ) -> DocumentSnapshot:
        if filing.form_type not in {"8-K", "8-K/A"} or filing.report_date is None:
            raise self._validation_error("SEC filing acquisition input is invalid.")
        return self.acquire_primary_filing_snapshot(
            filing, source_policy=source_policy, captured_at=captured_at
        )

    def acquire_primary_filing_snapshot(
        self,
        filing: SecFiling,
        *,
        source_policy: SourcePolicy,
        captured_at: datetime,
    ) -> DocumentSnapshot:
        from stock_mates.retrieval.sec_primary_filing import (
            SEC_PRIMARY_FILING_ADMISSION_REGISTRY,
        )

        return self._acquire_primary_document_snapshot(
            filing,
            expected_forms=tuple(
                form for form in SEC_PRIMARY_FILING_ADMISSION_REGISTRY
                if form not in {"10-K/A", "10-Q/A"}
            ),
            require_report_date=False,
            source_policy=source_policy,
            captured_at=captured_at,
        )

    def acquire_8k_manifest(
        self,
        filing: SecFiling,
        *,
        source_policy: SourcePolicy,
    ):
        from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus
        from stock_mates.retrieval.sec_8k_events import parse_sec_filing_detail_manifest

        self._validate_acquisition_policy(source_policy, PolicyDecision, PolicyReviewStatus)
        if filing.form_type not in {"8-K", "8-K/A"} or not _ACCESSION_RE.fullmatch(
            filing.accession_number
        ) or not re.fullmatch(r"[0-9]{10}", filing.cik):
            raise self._validation_error("SEC filing acquisition input is invalid.")
        accession_path = filing.accession_number.replace("-", "")
        url = SEC_ARCHIVE_URL.format(
            cik=str(int(filing.cik)),
            accession=accession_path,
            document=f"{filing.accession_number}-index.html",
        )
        content = self._client.get_bounded_text(
            url,
            max_bytes=1_000_000,
            media_type="text/html",
            before_attempt=self._before_attempt,
        )
        try:
            manifest = parse_sec_filing_detail_manifest(
                content, accession=filing.accession_number
            )
            primary_matches = [
                item
                for item in manifest.documents
                if item.document_type == filing.form_type
                and item.filename == filing.primary_document
            ]
            if len(primary_matches) != 1:
                raise ValueError
            return manifest
        except ValueError:
            raise self._validation_error("SEC filing manifest is invalid.") from None

    def acquire_8k_declaration(
        self,
        filing: SecFiling,
        *,
        source_policy: SourcePolicy,
    ):
        from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus
        from stock_mates.retrieval.sec_8k_events import build_sec_8k_declaration

        self._validate_acquisition_policy(source_policy, PolicyDecision, PolicyReviewStatus)
        if filing.form_type not in {"8-K", "8-K/A"}:
            raise self._validation_error("SEC filing acquisition input is invalid.")
        payload = self._client.get_json(
            SEC_SUBMISSIONS_URL.format(cik=filing.cik),
            before_attempt=self._before_attempt,
        )
        try:
            recent = payload["filings"]["recent"]
            accessions = recent["accessionNumber"]
            forms = recent["form"]
            items = recent["items"]
            if not (
                isinstance(accessions, list)
                and isinstance(forms, list)
                and isinstance(items, list)
                and len(accessions) == len(forms) == len(items)
            ):
                raise ValueError
            matches = [
                item_text
                for accession, form, item_text in zip(accessions, forms, items, strict=True)
                if accession == filing.accession_number and form == filing.form_type
            ]
            if len(matches) != 1 or not isinstance(matches[0], str):
                raise ValueError
            return build_sec_8k_declaration(filing, items=matches[0])
        except Exception:
            raise self._validation_error("SEC-declared filing items are invalid.") from None

    def acquire_8k_exhibit_snapshot(
        self,
        filing: SecFiling,
        *,
        primary_snapshot: DocumentSnapshot,
        manifest,
        exhibit_type: str,
        source_policy: SourcePolicy,
        captured_at: datetime,
    ) -> DocumentSnapshot:
        from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus
        from stock_mates.retrieval.documents import MAX_DOCUMENT_UTF8_BYTES, build_document_snapshot
        from stock_mates.retrieval.sec_8k_events import validate_sec_8k_exhibit_reference

        self._validate_acquisition_policy(source_policy, PolicyDecision, PolicyReviewStatus)
        if (
            manifest.accession != filing.accession_number
            or primary_snapshot.source_version_id != filing.accession_number
            or primary_snapshot.subject_id != filing.cik
            or primary_snapshot.document_id
            != f"sec-edgar:{filing.cik}:{filing.accession_number}:{filing.form_type.lower()}:primary"
        ):
            raise self._validation_error("SEC exhibit acquisition identity is invalid.")
        try:
            document = validate_sec_8k_exhibit_reference(primary_snapshot, manifest, exhibit_type)
        except ValueError:
            raise self._validation_error("SEC exhibit reference is invalid.") from None
        archive_url = SEC_ARCHIVE_URL.format(
            cik=str(int(filing.cik)),
            accession=filing.accession_number.replace("-", ""),
            document=document.filename,
        )
        content = self._client.get_bounded_text(
            archive_url,
            max_bytes=MAX_DOCUMENT_UTF8_BYTES,
            media_type="text/html",
            before_attempt=self._before_attempt,
        )
        try:
            return build_document_snapshot(
                source_id="sec-edgar",
                subject_type="cik",
                subject_id=filing.cik,
                document_id=(
                    f"sec-edgar:{filing.cik}:{filing.accession_number}:"
                    f"{filing.form_type.lower()}:exhibit:{exhibit_type.lower()}"
                ),
                source_version_id=filing.accession_number,
                published_at=filing.acceptance_datetime,
                captured_at=captured_at,
                media_type="text/html",
                source_url=archive_url,
                content=content,
                source_policy=source_policy,
            )
        except Exception:
            raise self._validation_error("SEC exhibit acquisition content is invalid.") from None

    def acquire_segment_label_sources(
        self,
        filing: SecFiling,
        *,
        primary_snapshot: DocumentSnapshot,
        source_policy: SourcePolicy,
        captured_at: datetime,
    ) -> tuple[DocumentSnapshot, ...]:
        """Explicit auxiliary acquisition; callers own persistence and activation."""
        from stock_mates.retrieval.contracts import PolicyDecision, PolicyReviewStatus, SourcePolicy
        from stock_mates.retrieval.documents import (
            MAX_DOCUMENT_UTF8_BYTES, DocumentIntegrityError, build_document_snapshot,
        )
        from stock_mates.retrieval.sec_primary_filing import (
            canonical_sec_archive_url, segment_schema_reference, segment_label_document_id,
            segment_label_source_reference, verify_segment_label_sources,
        )

        try:
            source_policy = SourcePolicy.model_validate(source_policy.model_dump())
            self._validate_acquisition_policy(source_policy, PolicyDecision, PolicyReviewStatus)
            if (not self.enabled or source_policy.internal_analysis is not PolicyDecision.ALLOWED
                    or captured_at.tzinfo is None or filing.acceptance_datetime is None
                    or filing.acceptance_datetime.tzinfo is None
                    or captured_at < filing.acceptance_datetime):
                raise ValueError
            filename = segment_schema_reference(filing=filing, primary_snapshot=primary_snapshot)
        except (ValueError, AttributeError, TypeError):
            raise self._validation_error("SEC segment label source input is invalid.") from None

        sources = []
        for kind in ("schema", "labels"):
            if filename is None:
                break
            url = canonical_sec_archive_url(cik=filing.cik, accession=filing.accession_number,
                                            primary_document=filename)
            content = self._client.get_bounded_text(url, max_bytes=MAX_DOCUMENT_UTF8_BYTES,
                media_type=("application/xml", "text/xml"), before_attempt=self._before_attempt,
                reject_redirects=True)
            try:
                # Validate before snapshot normalization can shorten Unicode values.
                next_filename = segment_label_source_reference(content, source_url=url, kind=kind)
                source = build_document_snapshot(
                    source_id="sec-edgar", subject_type="cik", subject_id=filing.cik,
                    document_id=segment_label_document_id(filing, kind=kind, filename=filename),
                    source_version_id=filing.accession_number, published_at=filing.acceptance_datetime,
                    captured_at=captured_at, media_type="application/xml", source_url=url,
                    content=content, source_policy=source_policy,
                )
            except (ValueError, DocumentIntegrityError):
                raise self._validation_error("SEC segment label source content is invalid.") from None
            sources.append(source)
            filename = next_filename
        try:
            return verify_segment_label_sources(filing=filing, primary_snapshot=primary_snapshot,
                                                sources=tuple(sources))
        except ValueError:
            raise self._validation_error("SEC segment label source closure is invalid.") from None

    def _acquire_primary_document_snapshot(
        self,
        filing: SecFiling,
        *,
        expected_forms: tuple[str, ...],
        require_report_date: bool,
        source_policy: SourcePolicy,
        captured_at: datetime,
    ) -> DocumentSnapshot:
        from stock_mates.retrieval.contracts import (
            PolicyDecision,
            PolicyReviewStatus,
            SourcePolicy,
        )
        from stock_mates.retrieval.documents import (
            MAX_DOCUMENT_UTF8_BYTES,
            DocumentIntegrityError,
            build_document_snapshot,
        )

        try:
            filing = SecFiling.model_validate(filing.model_dump())
            source_policy = SourcePolicy.model_validate(source_policy.model_dump())
        except Exception:
            raise self._validation_error("SEC filing acquisition input is invalid.") from None
        self._validate_acquisition_policy(source_policy, PolicyDecision, PolicyReviewStatus)
        if not self.enabled:
            raise self._validation_error("SEC filing acquisition is unavailable.")
        if (
            filing.form_type not in expected_forms
            or (require_report_date and filing.report_date is None)
            or not re.fullmatch(r"[0-9]{10}", filing.cik)
            or int(filing.cik) == 0
            or not _ACCESSION_RE.fullmatch(filing.accession_number)
            or filing.acceptance_datetime is None
            or filing.acceptance_datetime.tzinfo is None
            or filing.primary_document is None
            or filing.primary_document in {".", ".."}
            or not _PRIMARY_DOCUMENT_RE.fullmatch(filing.primary_document)
        ):
            raise self._validation_error("SEC filing acquisition input is invalid.")
        if captured_at.tzinfo is None:
            raise self._validation_error("SEC filing acquisition input is invalid.")

        archive_url = SEC_ARCHIVE_URL.format(
            cik=str(int(filing.cik)),
            accession=filing.accession_number.replace("-", ""),
            document=filing.primary_document,
        )
        content = self._client.get_bounded_text(
            archive_url,
            max_bytes=MAX_DOCUMENT_UTF8_BYTES,
            media_type="text/html",
            before_attempt=self._before_attempt,
        )
        try:
            return build_document_snapshot(
                source_id="sec-edgar",
                subject_type="cik",
                subject_id=filing.cik,
                document_id=(
                    f"sec-edgar:{filing.cik}:{filing.accession_number}:"
                    f"{filing.form_type.lower()}:primary"
                ),
                source_version_id=filing.accession_number,
                published_at=filing.acceptance_datetime,
                captured_at=captured_at,
                media_type="text/html",
                source_url=archive_url,
                content=content,
                source_policy=source_policy,
            )
        except DocumentIntegrityError:
            raise self._validation_error("SEC filing acquisition content is invalid.") from None

    def _validate_acquisition_policy(self, source_policy, PolicyDecision, PolicyReviewStatus) -> None:
        if (
            source_policy.policy_id != SEC_POLICY_ID
            or source_policy.policy_review_status is not PolicyReviewStatus.REVIEWED
            or source_policy.storage is not PolicyDecision.ALLOWED
        ):
            raise self._validation_error("SEC filing acquisition policy is not permitted.")

    def fetch(self, symbols: Sequence[str]) -> ProviderResult:
        if not self.enabled:
            return ProviderResult(
                provider=self.name,
                status=ProviderStatus(
                    provider=self.name,
                    state="skipped",
                    message="SEC EDGAR provider is disabled because SEC_USER_AGENT is not configured.",
                ),
            )

        normalized_symbols = self._normalize_symbols(symbols)
        ticker_map = self._get_ticker_map()

        company_identities: list[CompanyIdentity] = []
        sec_filings: list[SecFiling] = []
        fundamental_metrics: list[FundamentalMetric] = []
        annual_fundamental_metrics: list[FundamentalMetric] = []
        quarterly_fundamental_metrics: list[QuarterlyFundamentalMetric] = []
        quarterly_key_metrics: list[QuarterlyKeyMetric] = []
        matched_symbols = 0

        for symbol in normalized_symbols:
            ticker_entry = ticker_map.get(symbol)
            if ticker_entry is None:
                continue

            matched_symbols += 1
            submissions = self._fetch_submissions(ticker_entry.cik)
            company_identities.append(self._parse_company_identity(ticker_entry, submissions))
            sec_filings.extend(self._parse_filings(ticker_entry, submissions))

            companyfacts = self._fetch_companyfacts(ticker_entry.cik)
            fundamental_metrics.extend(self._parse_companyfacts(ticker_entry, companyfacts))
            annual_fundamental_metrics.extend(
                self._parse_annual_companyfacts(ticker_entry, companyfacts)
            )
            quarterly_fundamental_metrics.extend(
                self._parse_quarterly_companyfacts(ticker_entry, companyfacts)
            )

            quarterly_key_metrics.extend(
                self._parse_key_metric_companyfacts(ticker_entry, companyfacts)
            )

        if matched_symbols == 0:
            message = "No SEC CIKs found for requested symbols."
        else:
            message = "SEC EDGAR company identity, filings, and facts fetch completed."

        return ProviderResult(
            provider=self.name,
            status=ProviderStatus(provider=self.name, state="success", message=message),
            company_identities=company_identities,
            sec_filings=sec_filings,
            fundamental_metrics=fundamental_metrics,
            annual_fundamental_metrics=annual_fundamental_metrics,
            quarterly_fundamental_metrics=quarterly_fundamental_metrics,
            quarterly_key_metrics=quarterly_key_metrics,
        )

    def _get_ticker_map(self) -> dict[str, TickerEntry]:
        if self._ticker_cache is None:
            payload = self._get_json(SEC_TICKER_URL)
            self._ticker_cache = self._parse_ticker_payload(payload)
        return self._ticker_cache

    def fetch_ticker_symbols(self) -> frozenset[str]:
        """The SEC ticker list's symbols from one request with no retries, parsed as report preparation parses it."""
        if not self.enabled:
            raise ProviderUnavailableError(
                "SEC contact is not configured.", provider=self.name, retryable=False)
        payload = self._client.get_json(SEC_TICKER_URL, max_retries=0, before_attempt=self._before_attempt)
        return frozenset(self._parse_ticker_payload(payload))

    def fetch_recent_filing_inventory(self, cik: str) -> dict:
        """One recent-submissions request, regardless of global retry settings.

        No redirects, ticker lookup, older pages, companyfacts or documents.
        HTTPX timeouts bound each network phase/inactivity, not total latency.
        """
        return self._recent_inventory(cik, documents=False)

    def fetch_recent_filing_metadata(self, cik: str) -> dict:
        """The same single request as the inventory, with primary document and report date."""
        return self._recent_inventory(cik, documents=True)

    def _recent_inventory(self, cik: str, *, documents: bool) -> dict:
        from stock_mates.research.canonical import format_canonical_utc_timestamp_v1
        if not self.enabled:
            raise FilingInventoryError('provider_disabled')
        cik = self._normalize_cik(cik)
        payload = self._client.get_json(
            SEC_SUBMISSIONS_URL.format(cik=cik), max_retries=0,
            before_attempt=self._before_attempt)
        if not isinstance(payload, dict):
            raise FilingInventoryError('response_invalid')
        if self._normalize_cik(payload.get('cik', '')) != cik:
            raise FilingInventoryError('subject_mismatch')
        arrays = self._required_filing_arrays(self._recent_filings(payload))
        entries=[]
        for i, form in enumerate(arrays['form']):
            if form not in {'10-K','10-K/A','10-Q','10-Q/A','8-K','8-K/A'}:
                continue
            accepted=self._parse_optional_datetime(arrays['acceptanceDateTime'][i])
            entry=dict(form=form, accession=arrays['accessionNumber'][i],
                filing_date=self._parse_date(arrays['filingDate'][i]).isoformat(),
                acceptance_time=format_canonical_utc_timestamp_v1(accepted) if accepted else None)
            if documents:
                try:
                    reported=self._parse_optional_date(arrays['reportDate'][i])
                except ValueError as exc:
                    raise FilingInventoryError('response_invalid') from exc
                entry.update(report_date=reported.isoformat() if reported else None,
                    primary_document=self._optional_string(arrays['primaryDocument'][i]))
            entries.append(entry)
        # The report-time inventory is capped here; the metadata caller narrows its own list (#1140).
        if not documents and len(entries)>256:
            raise FilingInventoryError('inventory_capacity')
        older=payload['filings'].get('files', [])
        if not isinstance(older, list) or any(not isinstance(row, dict) for row in older):
            raise FilingInventoryError('response_invalid')
        dates=[self._parse_date(v).isoformat() for v in arrays['filingDate']]
        return dict(status='partial' if older else 'available',
            reason='older_pages_unchecked' if older else None, provider=self.name,
            source='SEC submissions recent filings', cik=cik, as_of=None,
            older_pages=bool(older),oldest_listed_filing_date=min(dates) if dates else None,
            entries=sorted(entries,key=lambda row:row['accession']))

    def _fetch_submissions(self, cik: str) -> dict[str, Any]:
        payload = self._get_json(SEC_SUBMISSIONS_URL.format(cik=cik))
        if not isinstance(payload, dict):
            raise self._validation_error("SEC submissions payload must be a JSON object.")
        return payload

    def _fetch_companyfacts(self, cik: str) -> dict[str, Any]:
        payload = self._get_json(SEC_COMPANYFACTS_URL.format(cik=cik))
        if not isinstance(payload, dict):
            raise self._validation_error("SEC companyfacts payload must be a JSON object.")
        return payload

    def _get_json(self, url: str) -> Any:
        return self._client.get_json(url, before_attempt=self._before_attempt)

    def _before_attempt(self) -> None:
        now = self._monotonic()
        if self._last_request_started_at is not None:
            remaining = self.request_delay_seconds - (now - self._last_request_started_at)
            if remaining > 0:
                self._sleeper(remaining)
                now = self._monotonic()
        self._last_request_started_at = now

    def _parse_ticker_payload(self, payload: Any) -> dict[str, TickerEntry]:
        if not isinstance(payload, dict):
            raise self._validation_error("SEC ticker payload must be a JSON object.")

        ticker_map: dict[str, TickerEntry] = {}
        for item in payload.values():
            if not isinstance(item, dict):
                raise self._validation_error("SEC ticker item must be a JSON object.")

            cik_value = item.get("cik_str")
            ticker_value = item.get("ticker")
            title_value = item.get("title")
            exchange_value = item.get("exchange")

            if not isinstance(cik_value, (int, str)):
                raise self._validation_error("SEC ticker item has invalid CIK.")
            if not isinstance(ticker_value, str) or not ticker_value.strip():
                raise self._validation_error("SEC ticker item has invalid ticker.")
            if not isinstance(title_value, str) or not title_value.strip():
                raise self._validation_error("SEC ticker item has invalid title.")

            symbol = ticker_value.strip().upper()
            exchange = exchange_value.strip() if isinstance(exchange_value, str) and exchange_value.strip() else None
            ticker_map[symbol] = TickerEntry(
                symbol=symbol,
                cik=self._normalize_cik(cik_value),
                company_name=title_value.strip(),
                exchange=exchange,
            )

        return ticker_map

    def _parse_company_identity(
        self,
        ticker_entry: TickerEntry,
        submissions: dict[str, Any],
    ) -> CompanyIdentity:
        company_name = submissions.get("name")
        tickers = self._string_list(submissions.get("tickers"))
        exchanges = self._string_list(submissions.get("exchanges"))

        if not isinstance(company_name, str) or not company_name.strip():
            company_name = ticker_entry.company_name
        if not tickers:
            tickers = [ticker_entry.symbol]
        if not exchanges and ticker_entry.exchange is not None:
            exchanges = [ticker_entry.exchange]

        return CompanyIdentity(
            symbol=ticker_entry.symbol,
            cik=ticker_entry.cik,
            company_name=company_name,
            tickers=tickers,
            exchanges=exchanges,
            sic=self._optional_string(submissions.get("sic")),
            sic_description=self._optional_string(submissions.get("sicDescription")),
            entity_type=self._optional_string(submissions.get("entityType")),
            fiscal_year_end=self._optional_string(submissions.get("fiscalYearEnd")),
            metadata=ProviderMetadata(
                provider=self.name,
                source="SEC submissions company metadata",
                source_url=SEC_SUBMISSIONS_URL.format(cik=ticker_entry.cik),
            ),
        )

    def _parse_filings(
        self,
        ticker_entry: TickerEntry,
        submissions: dict[str, Any],
    ) -> list[SecFiling]:
        recent = self._recent_filings(submissions)
        arrays = self._required_filing_arrays(recent)
        records: list[SecFiling] = []

        for index in range(len(arrays["form"])):
            form_type = str(arrays["form"][index]).strip().upper()
            if form_type not in SEC_TARGET_FORMS:
                continue

            try:
                records.append(
                    SecFiling(
                        symbol=ticker_entry.symbol,
                        cik=ticker_entry.cik,
                        form_type=form_type,
                        accession_number=str(arrays["accessionNumber"][index]).strip(),
                        filing_date=self._parse_date(arrays["filingDate"][index]),
                        report_date=self._parse_optional_date(arrays["reportDate"][index]),
                        acceptance_datetime=self._parse_optional_datetime(
                            arrays["acceptanceDateTime"][index]
                        ),
                        primary_document=self._optional_string(arrays["primaryDocument"][index]),
                        primary_doc_description=self._optional_string(
                            arrays["primaryDocDescription"][index]
                        ),
                        metadata=ProviderMetadata(
                            provider=self.name,
                            source="SEC submissions recent filings",
                            source_url=SEC_SUBMISSIONS_URL.format(cik=ticker_entry.cik),
                        ),
                    )
                )
            except (TypeError, ValueError) as exc:
                raise self._validation_error("SEC submissions filing row contains invalid values.") from exc

        return select_sec_filings_with_form_aware_budget(records)

    def _parse_companyfacts(
        self,
        ticker_entry: TickerEntry,
        payload: dict[str, Any],
    ) -> list[FundamentalMetric]:
        facts = payload.get("facts")
        if not isinstance(facts, dict):
            raise self._validation_error("SEC companyfacts payload must contain a facts object.")

        metrics: list[FundamentalMetric] = []
        for spec in FACT_SPECS:
            metric = self._metric_from_spec(ticker_entry, facts, spec)
            if metric is not None:
                metrics.append(metric)

        return metrics

    def _parse_annual_companyfacts(
        self,
        ticker_entry: TickerEntry,
        payload: dict[str, Any],
    ) -> list[FundamentalMetric]:
        facts = payload.get("facts")
        if not isinstance(facts, dict):
            raise self._validation_error("SEC companyfacts payload must contain a facts object.")

        metrics: list[FundamentalMetric] = []
        for spec in ANNUAL_FACT_SPECS:
            taxonomy_payload = facts.get(spec.taxonomy)
            if taxonomy_payload is None:
                continue
            if not isinstance(taxonomy_payload, dict):
                raise self._validation_error(
                    "SEC companyfacts taxonomy payload must be an object."
                )
            for tag in spec.tags:
                tag_payload = taxonomy_payload.get(tag)
                if tag_payload is None:
                    continue
                metrics.extend(
                    metric
                    for metric in self._metrics_from_tag(
                        ticker_entry, spec, tag, tag_payload
                    )
                    if self._is_eligible_annual_metric(metric)
                )
        return metrics

    def _parse_quarterly_companyfacts(
        self,
        ticker_entry: TickerEntry,
        payload: dict[str, Any],
    ) -> list[QuarterlyFundamentalMetric]:
        facts = payload.get("facts")
        if not isinstance(facts, dict):
            raise self._validation_error("SEC companyfacts payload must contain a facts object.")

        metrics: list[QuarterlyFundamentalMetric] = []
        for spec in ANNUAL_FACT_SPECS:
            taxonomy_payload = facts.get(spec.taxonomy)
            if taxonomy_payload is None:
                continue
            if not isinstance(taxonomy_payload, dict):
                raise self._validation_error(
                    "SEC companyfacts taxonomy payload must be an object."
                )
            for tag in spec.tags:
                tag_payload = taxonomy_payload.get(tag)
                if tag_payload is None:
                    continue
                for metric in self._metrics_from_tag(
                    ticker_entry, spec, tag, tag_payload
                ):
                    classified = self._classify_quarterly_metric(metric)
                    if classified is not None:
                        metrics.append(classified)
        return metrics

    def _parse_key_metric_companyfacts(self, ticker_entry, payload) -> list[QuarterlyKeyMetric]:
        facts = payload.get("facts")
        if not isinstance(facts, dict):
            raise self._validation_error("SEC companyfacts payload must contain a facts object.")
        taxonomy = facts.get("us-gaap", {})
        if not isinstance(taxonomy, dict):
            raise self._validation_error("SEC companyfacts taxonomy payload must be an object.")
        result = []
        for spec in KEY_METRIC_SPECS:
            for tag in spec.tags:
                if tag not in taxonomy:
                    continue
                for metric in self._metrics_from_tag(ticker_entry, spec, tag, taxonomy[tag]):
                    classified = self._classify_key_metric(metric)
                    if classified is not None:
                        result.append(classified)
        return result

    @staticmethod
    def _classify_key_metric(metric: FundamentalMetric) -> QuarterlyKeyMetric | None:
        kind = "ytd" if metric.metric in KEY_METRIC_DURATIONS else "instant"
        try:
            return QuarterlyKeyMetric.model_validate({**metric.model_dump(), "observation_kind": kind})
        except ValueError:
            return None

    def _classify_quarterly_metric(
        self,
        metric: FundamentalMetric,
    ) -> QuarterlyFundamentalMetric | None:
        if (
            metric.form_type not in {"10-Q", "10-Q/A"}
            or metric.fiscal_year is None
            or metric.fiscal_period not in {"Q1", "Q2", "Q3"}
            or metric.start_date is None
            or metric.end_date is None
            or metric.filed_date is None
            or metric.accession_number is None
            or not metric.value.is_finite()
        ):
            return None
        inclusive_days = (metric.end_date - metric.start_date).days + 1
        if 70 <= inclusive_days <= 110:
            observation_kind = "direct_quarter"
        elif metric.fiscal_period == "Q3" and 250 <= inclusive_days <= 310:
            observation_kind = "q3_ytd"
        else:
            return None
        try:
            return QuarterlyFundamentalMetric.model_validate(
                {
                    **metric.model_dump(),
                    "observation_kind": observation_kind,
                    "inclusive_duration_days": inclusive_days,
                }
            )
        except ValueError as exc:
            raise self._validation_error(
                "SEC companyfacts quarterly fact contains invalid metadata."
            ) from exc

    def _is_eligible_annual_metric(self, metric: FundamentalMetric) -> bool:
        if (
            metric.form_type not in {"10-K", "10-K/A"}
            or metric.fiscal_period != "FY"
            or metric.start_date is None
            or metric.end_date is None
            or metric.filed_date is None
            or metric.accession_number is None
            or not metric.value.is_finite()
        ):
            return False
        inclusive_days = (metric.end_date - metric.start_date).days + 1
        return 330 <= inclusive_days <= 400

    def _metric_from_spec(
        self,
        ticker_entry: TickerEntry,
        facts: dict[str, Any],
        spec: FactSpec,
    ) -> FundamentalMetric | None:
        taxonomy_payload = facts.get(spec.taxonomy)
        if taxonomy_payload is None:
            return None
        if not isinstance(taxonomy_payload, dict):
            raise self._validation_error("SEC companyfacts taxonomy payload must be an object.")

        candidates: list[tuple[int, FundamentalMetric]] = []
        for tag_index, tag in enumerate(spec.tags):
            tag_payload = taxonomy_payload.get(tag)
            if tag_payload is None:
                continue
            candidates.extend(
                (tag_index, metric)
                for metric in self._metrics_from_tag(ticker_entry, spec, tag, tag_payload)
            )

        if not candidates:
            return None

        return max(candidates, key=lambda item: self._metric_selection_key(*item))[1]

    def _metrics_from_tag(
        self,
        ticker_entry: TickerEntry,
        spec: FactSpec,
        tag: str,
        tag_payload: Any,
    ) -> list[FundamentalMetric]:
        if not isinstance(tag_payload, dict):
            raise self._validation_error("SEC companyfacts tag payload must be an object.")

        units = tag_payload.get("units")
        if not isinstance(units, dict):
            raise self._validation_error("SEC companyfacts tag payload must contain units.")

        unit_values = units.get(spec.unit)
        if unit_values is None:
            return []
        if not isinstance(unit_values, list):
            raise self._validation_error("SEC companyfacts unit payload must be a list.")

        metrics: list[FundamentalMetric] = []
        for item in unit_values:
            if not isinstance(item, dict):
                raise self._validation_error("SEC companyfacts fact item must be an object.")
            if "val" not in item:
                continue

            try:
                value = Decimal(str(item["val"]))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise self._validation_error("SEC companyfacts fact item contains invalid value.") from exc

            try:
                metrics.append(
                    FundamentalMetric(
                        symbol=ticker_entry.symbol,
                        cik=ticker_entry.cik,
                        metric=spec.metric,
                        taxonomy=spec.taxonomy,
                        tag=tag,
                        label=self._optional_string(tag_payload.get("label")),
                        value=value,
                        unit=spec.unit,
                        fiscal_year=self._optional_int(item.get("fy")),
                        fiscal_period=self._optional_string(item.get("fp")),
                        form_type=self._optional_string(item.get("form")),
                        filed_date=self._parse_optional_date(item.get("filed")),
                        start_date=self._parse_optional_date(item.get("start")),
                        end_date=self._parse_optional_date(item.get("end")),
                        accession_number=self._optional_string(item.get("accn")),
                        frame=self._optional_string(item.get("frame")),
                        metadata=ProviderMetadata(
                            provider=self.name,
                            source="SEC companyfacts",
                            source_url=SEC_COMPANYFACTS_URL.format(cik=ticker_entry.cik),
                        ),
                    )
                )
            except (TypeError, ValueError) as exc:
                raise self._validation_error("SEC companyfacts fact item contains invalid metadata.") from exc

        return metrics

    def _metric_selection_key(
        self,
        tag_index: int,
        metric: FundamentalMetric,
    ) -> tuple[int, int, date, date, int, int]:
        anchor_date = metric.end_date or metric.filed_date
        filed_date = metric.filed_date or date.min
        form_priority = self._form_priority(metric.form_type)
        return (
            1 if anchor_date is not None else 0,
            form_priority,
            metric.end_date or date.min,
            filed_date,
            metric.fiscal_year or 0,
            -tag_index,
        )

    def _form_priority(self, form_type: str | None) -> int:
        if form_type in {"10-K", "10-Q"}:
            return 2
        if form_type == "8-K":
            return 1
        return 0

    def _recent_filings(self, submissions: dict[str, Any]) -> dict[str, Any]:
        filings = submissions.get("filings")
        if not isinstance(filings, dict):
            raise self._validation_error("SEC submissions payload must contain filings object.")
        recent = filings.get("recent")
        if not isinstance(recent, dict):
            raise self._validation_error("SEC submissions filings.recent must be an object.")
        return recent

    def _required_filing_arrays(self, recent: dict[str, Any]) -> dict[str, list[Any]]:
        arrays: dict[str, list[Any]] = {}
        for key in (
            "accessionNumber",
            "filingDate",
            "reportDate",
            "acceptanceDateTime",
            "form",
            "primaryDocument",
            "primaryDocDescription",
        ):
            value = recent.get(key)
            if not isinstance(value, list):
                raise self._validation_error("SEC submissions recent payload is missing required arrays.")
            arrays[key] = value

        lengths = {len(value) for value in arrays.values()}
        if len(lengths) != 1:
            raise self._validation_error("SEC submissions recent arrays must have equal length.")

        return arrays

    def _string_list(self, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]

    def _optional_string(self, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    def _optional_int(self, value: Any) -> int | None:
        if value is None or value == "":
            return None
        return int(value)

    def _parse_date(self, value: Any) -> date:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("date value is required")
        return date.fromisoformat(value.strip())

    def _parse_optional_date(self, value: Any) -> date | None:
        if not isinstance(value, str) or not value.strip():
            return None
        return date.fromisoformat(value.strip())

    def _parse_optional_datetime(self, value: Any) -> datetime | None:
        if not isinstance(value, str) or not value.strip():
            return None
        text = value.strip()
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        return datetime.fromisoformat(text)

    def _sort_date(self, value: Any) -> date:
        try:
            parsed = self._parse_optional_date(value)
        except ValueError as exc:
            raise self._validation_error("SEC companyfacts fact item contains invalid date.") from exc
        return parsed or date.min

    def _sort_year(self, value: Any) -> int:
        try:
            return self._optional_int(value) or 0
        except (TypeError, ValueError):
            return 0

    def _normalize_cik(self, value: str | int) -> str:
        normalized = str(value).strip()
        if not normalized.isdigit() or len(normalized) > 10:
            raise self._validation_error("SEC ticker item has invalid CIK.")
        return normalized.zfill(10)

    def _normalize_symbols(self, symbols: Sequence[str]) -> list[str]:
        if isinstance(symbols, str):
            symbols = (symbols,)
        return [symbol.strip().upper() for symbol in symbols if symbol.strip()]

    def _validation_error(self, message: str) -> ProviderDataValidationError:
        return ProviderDataValidationError(message, provider=self.name, retryable=False)
