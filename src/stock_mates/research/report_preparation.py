"""Prepare one company's complete SEC evidence before a report, then pin it (#1013).

Generate Report calls :meth:`ReportPreparation.prepare` under the company lock with
the report's single frozen cutoff. It makes one official SEC metadata request,
compares it with local readiness (raw operations, the selected V3 build, stored
financial observations and the selected dense index) and runs only the missing
steps through the existing bounded stages: exact acquisition (#1008), admission
and incremental V3 materialization (#1009), financial observations (#1010) and
incremental dense indexing (#1011). Unchanged evidence downloads, processes and
embeds nothing. The selection is published last and only when it changed, then
superseded builds and indexes are removed. Any failure leaves the previous
selection in place and is recorded with its classified code.

A report run pins the preparation it used (:meth:`ReportPreparation.pin`); Continue
reopens that pin while it is still the company's selection (:meth:`ReportPreparation.reopen`)
and never prepares again (#1029).
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import threading
from typing import Callable

from stock_mates.report_preparation_store import (
    DENSE_DIRECTORY,
    V3_DIRECTORY,
    PreparationSelectionV1,
    PreparationStoreError,
    company_lock,
    ensure_layout,
    publish_selection,
    read_selection,
    write_record,
)

# Reports use 10-K and 10-Q only for now (#1145): the latest annual plus the quarterlies after it. 8-Ks are
# neither requested nor admitted, so a build made when they were is unusable and is rebuilt.
FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A")
BUILD_FORMS = ("10-K", "10-Q")
SEC_LIMITS = dict(
    max_requests=300, max_metadata_pages=3, max_documents=48, max_artifact_bytes=64 * 1024 * 1024,
    max_total_bytes=200 * 1024 * 1024, max_retries=2, max_elapsed_seconds=900)
# Embedding ceilings per preparation. Rendered UTF-8 bytes bound tokens (about 4x real
# tokens), so the cost ceiling (`max_cost_micro_usd`) is a conservative bound; the elapsed ceiling covers
# the preflight's worst-case per-call timeout estimate, not expected time. Unchanged
# evidence makes no call at all.
DENSE_LIMITS = dict(
    max_calls=400, max_input_tokens=20_000_000, max_cost_micro_usd=200_000, max_elapsed_seconds=50_000,
    max_memory_bytes=8 * 1024 ** 3, max_storage_bytes=8 * 1024 ** 3, requests_per_minute=300,
    tokens_per_minute=3_000_000, minimum_dispatch_interval_seconds=1)


def _uncertain_code(preflight, metadata):
    """Name the refusal for ``uncertain`` freshness (#1140): only a complete listing with no 10-K at all is
    "not listed"; an unreadable, late or conflicting 10-K, or a partial listing, stays "uncertain"."""
    if ("no_annual_anchor" in preflight.limitations and "local_identity_conflict" not in preflight.limitations
            and metadata.status == "available" and not any(entry.form == "10-K" for entry in metadata.entries)):
        return "report_annual_filing_not_listed"
    return "report_freshness_uncertain"


class ReportPreparationUnavailable(ValueError):
    """A classified, sanitized preparation refusal; the message is the stable code."""


@dataclass
class PreparedEvidence:
    selection: PreparationSelectionV1
    database_path: Path
    dense_directory: Path
    record_path: Path
    summary: dict
    _engines: list = field(default_factory=list)

    def source_session_factory(self):
        """Read-only sessions over the selected immutable V3 database."""
        from sqlalchemy.orm import sessionmaker
        engine = read_only_engine(self.database_path)
        self._engines.append(engine)
        return sessionmaker(bind=engine, expire_on_commit=False)

    def dense_configuration(self, adapter):
        from stock_mates.research.dense_retrieval import DenseProductConfiguration
        return DenseProductConfiguration(
            embedding_adapter=adapter,
            index_by_subject={self.selection.cik: (self.dense_directory, self.selection.dense_index_digest)})

    def close(self):
        for engine in self._engines:
            engine.dispose()
        self._engines.clear()


def read_only_engine(database_path: Path):
    """An immutable, query-only SQLite engine; any write fails."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    def connect():
        connection = sqlite3.connect(Path(database_path).as_uri() + "?mode=ro&immutable=1", uri=True,
                                     check_same_thread=False)
        connection.execute("PRAGMA query_only=ON")
        if connection.execute("PRAGMA query_only").fetchone() != (1,):
            connection.close()
            raise ReportPreparationUnavailable("report_preparation_failed")
        return connection

    return create_engine("sqlite://", creator=connect, poolclass=NullPool)


class ReportPreparation:
    """Bounded, idempotent preparation of one company for one report cutoff."""

    def __init__(self, *, settings, session_factory, repository_root: Path,
                 provider_factory: Callable | None = None, downloader_factory: Callable | None = None,
                 embedding_adapter_factory: Callable | None = None, candidate_head: str | None = None,
                 available_memory_bytes: Callable[[], int] | None = None,
                 clock: Callable[[], datetime] | None = None, lock_timeout_seconds: float = 3600.0):
        corpus_root = settings.effective_sec_corpus_root
        if settings.external_artifacts_root is None or corpus_root is None:
            raise ValueError("report_preparation_configuration_invalid")
        if settings.sec_user_agent is None:
            raise ValueError("report_preparation_configuration_invalid")
        self.settings = settings
        self.session_factory = session_factory
        self.repository_root = Path(repository_root)
        self.external_root = Path(settings.external_artifacts_root).resolve(strict=True)
        self.corpus_root = Path(corpus_root).resolve(strict=True)
        self.provider_factory = provider_factory or self._provider
        self.downloader_factory = downloader_factory or self._downloader
        self.embedding_adapter_factory = embedding_adapter_factory or self._embedding_adapter
        # One embedding backend setting (#1121): the profile every selected index must have.
        from stock_mates.retrieval.dense_contracts import settings_embedding
        self.embedding_profile, self.embedding_pricing = settings_embedding(settings)
        self.candidate_head = candidate_head
        self.available_memory_bytes = available_memory_bytes
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock_timeout_seconds = lock_timeout_seconds
        self._local = threading.local()  # per-request dense readiness memo
        root = ensure_layout(self.external_root)
        self.v3_parent = root / V3_DIRECTORY
        self.dense_parent = root / DENSE_DIRECTORY

    # Default external boundaries; tests inject fakes.
    def _provider(self):
        from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
        return SecEdgarProvider(self.settings)

    def _downloader(self):
        from stock_mates.sec_corpus_acquisition import SecCorpusDownloader
        return SecCorpusDownloader(corpus_root=self.corpus_root, user_agent=self.settings.sec_user_agent)

    def _embedding_adapter(self, pricing=None):
        if self.embedding_profile.schema_version == "embedding-profile.v2":
            from stock_mates.llm.embeddings import LocalEmbeddingAdapter
            return LocalEmbeddingAdapter(self.settings, profile=self.embedding_profile,
                                         pricing=pricing or self.embedding_pricing)
        from stock_mates.llm.embeddings import OpenAIEmbeddingAdapter
        return OpenAIEmbeddingAdapter(self.settings, pricing=pricing or self.embedding_pricing)

    @contextmanager
    def lock(self, symbol: str):
        """Resolve the issuer, then hold its CIK lock; yields the CIK for :meth:`prepare`.

        Share classes of one issuer (one CIK, one selection) serialize, so a concurrent
        preparation never replaces or removes the evidence of an in-flight report.
        """
        try:
            cik = self._cik(symbol.strip().upper())
        except ReportPreparationUnavailable as error:
            # Refusals before the lock (cold-start identity or SEC) are recorded too.
            preparation_id = secrets.token_hex(16)
            self._record(preparation_id, {
                "schema_version": "report-preparation-record.v1", "preparation_id": preparation_id,
                "symbol": symbol.strip().upper(), "status": "failed", "error_code": str(error),
                "stage": "identity", "finished_at": _utc(self.clock())})
            raise
        try:
            with company_lock(self.external_root, cik, timeout_seconds=self.lock_timeout_seconds):
                yield cik
        except PreparationStoreError as error:
            raise ReportPreparationUnavailable(error.code) from None

    # ------------------------------------------------------------- continue
    def pin(self, prepared: PreparedEvidence) -> dict:
        """The record a run keeps of the preparation it used (#1029): small, never a copy."""
        acquisition = prepared.summary.get("steps", {}).get("acquisition") or {}
        return {"preparation_id": prepared.summary.get("preparation_id"),
                "acquisition_operation_id": acquisition.get("operation_id"),
                "skipped_8k": sorted(prepared.summary.get("skipped_8k") or ()),
                "selection": prepared.selection.model_dump(mode="json")}

    def pinned_current(self, selection: PreparationSelectionV1) -> bool:
        """The pin is still the company's selection: a cheap digest check, no network.

        The full build and index verification runs in :meth:`reopen`, under the lock.
        """
        try:
            current = read_selection(self.external_root, selection.cik)
        except PreparationStoreError:
            return False
        return current is not None and all(getattr(current, n) == getattr(selection, n) for n in _PINNED)

    @contextmanager
    def reopen(self, selection: PreparationSelectionV1, skipped_8k=()):
        """Continue on a run's pinned preparation (#1029): no SEC request, acquisition,
        processing, embedding, publication or preparation record.

        Holds the pinned CIK's company lock directly (``lock`` may ask SEC for an unknown
        ticker). Because only the current selection is ever reused, retention, which keeps
        every selected build and index, can never remove the evidence under the run.
        """
        try:
            with company_lock(self.external_root, selection.cik, timeout_seconds=self.lock_timeout_seconds):
                if not self.pinned_current(selection) or not self._selection_usable(selection):
                    raise ReportPreparationUnavailable("report_continue_evidence_changed")
                prepared = PreparedEvidence(
                    selection=selection,
                    database_path=self.v3_parent / selection.v3_receipt_digest / "application-v3.sqlite3",
                    dense_directory=self.dense_parent / selection.dense_index_digest / "index",
                    record_path=None, summary={"skipped_8k": sorted(skipped_8k)} if skipped_8k else {})
                try:
                    yield prepared
                finally:
                    prepared.close()
        except PreparationStoreError as error:
            raise ReportPreparationUnavailable(error.code) from None

    # ------------------------------------------------------------------ prepare
    def prepare(self, symbol: str, cutoff: str, cik: str) -> PreparedEvidence:
        """Run only the missing steps; the caller holds :meth:`lock` (which gave ``cik``)."""
        symbol = symbol.strip().upper()
        preparation_id = secrets.token_hex(16)
        summary: dict = {"schema_version": "report-preparation-record.v1", "preparation_id": preparation_id,
                         "symbol": symbol, "cutoff": cutoff, "started_at": _utc(self.clock()),
                         "steps": {}, "limitations": []}
        try:
            prepared = self._prepare(symbol, cik, cutoff, preparation_id, summary)
        except ReportPreparationUnavailable as error:
            summary.update(status="failed", error_code=str(error), finished_at=_utc(self.clock()))
            self._record(preparation_id, summary)
            raise
        except Exception as error:
            # Sanitized classification only: the exception type and any stable stage code.
            summary.update(status="failed", error_code="report_preparation_failed",
                           error_type=type(error).__name__, stage_code=getattr(error, "code", None),
                           finished_at=_utc(self.clock()))
            self._record(preparation_id, summary)
            raise ReportPreparationUnavailable("report_preparation_failed") from None
        summary.update(status="selected", finished_at=_utc(self.clock()))
        prepared.record_path = self._record(preparation_id, summary)
        return prepared

    def _record(self, preparation_id, summary):
        try:
            return write_record(self.external_root, preparation_id, summary)
        except (OSError, PreparationStoreError):
            return None

    def _prepare(self, symbol, cik, cutoff, preparation_id, summary):
        from stock_mates.research.sec_freshness_preflight import PreflightRequestV1, resolve_sec_freshness

        steps = summary["steps"]
        identity_known = self._identity_cik(symbol) == cik
        self._local.memo = {}
        summary["cik"] = cik
        request = PreflightRequestV1(cik=cik, cutoff=cutoff, forms=FORMS, source_policy_id="sec-edgar.public-data")
        metadata = self._official_metadata(cik, cutoff)
        steps["metadata"] = {"requests": 1, "status": metadata.status}
        reasons: set[str] = set()  # why anything is rebuilt (#1523)
        try:
            selection = read_selection(self.external_root, cik)
        except PreparationStoreError:
            selection = None
            summary["limitations"].append("prior_selection_unusable")
        if selection is None:
            reasons.add("cold")
        problem = None if selection is None else self._selection_problem(selection)
        if problem in ("unusable", "embedding_profile_changed"):
            selection = None
            summary["limitations"].append("prior_selection_unusable")
            reasons.add("cold" if problem == "unusable" else problem)
        # A selected build made by other processing versions is rebuilt, reusing unchanged vectors (#1523).
        stale = problem == "processing_versions_changed"
        if stale:
            reasons.add(problem)

        warm: dict = {}

        def evaluate(current, reuse=None):
            # ``reuse`` is a corpus readiness (raw, v3, dense) read earlier in this call with nothing written to
            # the corpus, the build or the index since; the financial part is always recomputed because
            # ``_financials`` may have written.
            corpus = reuse if reuse is not None else self._corpus_readiness(cik, cutoff, current)
            if current is selection and selection is not None:
                warm["corpus"] = corpus
            local = self._with_financials(symbol, request, metadata, corpus)
            preflight = resolve_sec_freshness(request, metadata, local)
            if current is not None:
                # Admitted under the selected plan but absent from its build: an 8-K the
                # materializer skipped as unmappable (every other form fails closed).
                forms_ = {item.accession: item.form for item in preflight.filings}
                skipped.update(f.accession for f in local.filings if f.admitted and not f.v3_member
                               and forms_.get(f.accession) in _SKIPPABLE)
            return preflight

        skipped: set[str] = set()

        preflight = evaluate(selection)
        steps["preflight"] = {"freshness": preflight.freshness, "digest": preflight.digest,
                              "requirements": [r.kind for r in preflight.requirements]}
        if preflight.freshness == "uncertain":
            raise ReportPreparationUnavailable(_uncertain_code(preflight, metadata))
        forms = {item.accession: item.form for item in preflight.filings}
        acquire = [r for r in preflight.requirements if r.kind == "acquire_raw" and _admitted(forms[r.accession])]
        kinds = {r.kind for r in preflight.requirements}
        if acquire and selection is not None:
            reasons.add("new_filing")

        operation = None
        if acquire or not identity_known or "prepare_financial_observations" in kinds:
            # One bounded cycle; it also refreshes the metadata identity and financials need.
            operation = self._acquire(preflight, steps)
            self._save_identity(symbol, cik, operation)

        # An acquisition writes the raw corpus: the check after it is read again (and is what the final reuses).
        current = evaluate(selection, warm.get("corpus") if operation is None else None)
        kinds = {r.kind for r in current.requirements
                 if not (r.kind == "process" and r.accession in skipped)}
        build = None if selection is None else self._selected_build(selection)
        materialized = selection is None or "process" in kinds or stale
        summary["rebuild_reasons"] = sorted(reasons)
        if materialized:
            build = self._materialize(cik, selection, steps)
        else:
            steps["process"] = {"status": "current"}
        # #1110: every preparation re-reads the retained Companyfacts, even when revenue and net income are
        # already stored, so facts added to the parser (the net-debt gate's short-term borrowing tags) always
        # reach the store before a report. Unchanged facts reuse their rows; a changed value fails closed.
        self._financials(symbol, cik, cutoff, operation, steps,
                         refresh="prepare_financial_observations" not in kinds)
        # Figures the fresh Companyfacts still lacks are recorded gaps, never a refusal (#1129);
        # read before scope and any embedding.
        missing = self._financial_missing(symbol, current)
        if missing:
            summary["financial_gaps"] = list(missing)
        dense_digest = self._dense(symbol, cik, cutoff, build, selection, preparation_id, steps)

        candidate = PreparationSelectionV1(
            preparation_id=preparation_id, symbol=symbol, cik=cik, cutoff=cutoff,
            preflight_digest=preflight.digest, plan_relative_path=build["plan_relative_path"],
            plan_digest=build["plan_digest"], admission_manifest_digest=build["admission_manifest_digest"],
            v3_receipt_digest=build["receipt_digest"], build_id=build["build_id"],
            database_sha256=build["database_sha256"], dense_index_digest=dense_digest,
            limitations=tuple(sorted(set(summary["limitations"]) | set(preflight.limitations))),
            published_at=_utc(self.clock()))
        skipped.clear()
        reusable = (not materialized and "corpus" in warm and all(
            getattr(candidate, name) == getattr(selection, name) for name in (
                "plan_relative_path", "plan_digest", "v3_receipt_digest", "build_id", "dense_index_digest")))
        final = evaluate(candidate, warm["corpus"] if reusable else None)
        gaps = _gaps(final, self._admitted_accessions(candidate), skipped)
        if skipped:
            summary["skipped_8k"] = sorted(skipped)
            candidate = candidate.model_copy(update={"limitations": tuple(sorted(
                {*candidate.limitations, "sec_8k_unmappable_skipped"}))})
        remaining = [r for r in final.requirements if (r.kind, r.accession) not in gaps
                     and not (r.kind == "process" and r.accession in skipped)
                     and r.kind != "prepare_financial_observations"]  # financials always ran above
        summary["gaps"] = sorted(f"{kind}:{accession}" for kind, accession in gaps)
        if remaining:
            summary["remaining"] = [r.kind for r in remaining]
            raise ReportPreparationUnavailable("report_preparation_incomplete")

        changed = selection is None or any(getattr(selection, name) != getattr(candidate, name) for name in (
            "v3_receipt_digest", "dense_index_digest", "plan_digest"))
        if changed:
            publish_selection(self.external_root, candidate)
            summary["selection"] = {"published": True, **_selection_summary(candidate)}
            summary["retention"] = self._retention(candidate)
        else:
            candidate = selection
            summary["selection"] = {"published": False, **_selection_summary(selection)}
        database = self.v3_parent / candidate.v3_receipt_digest / "application-v3.sqlite3"
        return PreparedEvidence(selection=candidate, database_path=database,
                                dense_directory=self.dense_parent / candidate.dense_index_digest / "index",
                                record_path=None, summary=summary)

    # ----------------------------------------------------------- identity/SEC
    def _identity_cik(self, symbol):
        from stock_mates.research.resolve import normalize_cik
        from stock_mates.storage.company_identity import CompanyIdentityRepository
        with self.session_factory() as session:
            try:
                identity = CompanyIdentityRepository(session).latest(symbol)
            except ValueError:
                identity = None
        return normalize_cik(identity.cik) if identity is not None and identity.cik else None

    def _cik(self, symbol):
        known = self._identity_cik(symbol)
        if known is not None:
            return known
        provider = self.provider_factory()
        try:
            entry = provider._get_ticker_map().get(symbol)
        except Exception:
            raise ReportPreparationUnavailable("report_sec_unavailable") from None
        finally:
            provider.close()
        if entry is None:
            raise ReportPreparationUnavailable("report_company_identity_unavailable")
        return entry.cik

    def _official_metadata(self, cik, cutoff):
        from stock_mates.data.exceptions import FilingInventoryError
        from stock_mates.research.sec_freshness_preflight import OfficialMetadataV1, window_official_metadata
        provider = self.provider_factory()
        try:
            raw = provider.fetch_recent_filing_metadata(cik)
        except Exception:
            raise ReportPreparationUnavailable("report_sec_unavailable") from None
        finally:
            provider.close()
        try:
            # #1140: a list over the cap is narrowed to the filings the preflight uses; the local filings are
            # read only then, and an error reading them is not an SEC failure.
            windowed = window_official_metadata(raw, cutoff, lambda: self._local_accessions(cik))
        except FilingInventoryError as error:
            code = "report_filing_inventory_capacity" if str(error) == "inventory_capacity" else "report_sec_unavailable"
            raise ReportPreparationUnavailable(code) from None
        try:
            metadata = OfficialMetadataV1.model_validate(windowed)
        except Exception:
            raise ReportPreparationUnavailable("report_sec_unavailable") from None
        if metadata.status == "unavailable" or metadata.cik != cik:
            raise ReportPreparationUnavailable("report_sec_unavailable")
        return metadata

    def _local_accessions(self, cik):
        from stock_mates.sec_exact_acquisition import collect_raw_readiness
        return {filing.accession for filing in collect_raw_readiness(self.corpus_root, cik).filings}

    def _acquire(self, preflight, steps):
        from stock_mates.sec_exact_acquisition import AcquisitionLimitsV1, acquire_exact_sec_sources
        from stock_mates.sec_corpus_acquisition import SecCorpusAcquisitionError
        try:
            with self.downloader_factory() as downloader:
                result = acquire_exact_sec_sources(
                    downloader=downloader, preflight=preflight, limits=AcquisitionLimitsV1(**SEC_LIMITS),
                    live=True)
        except SecCorpusAcquisitionError as error:
            steps["acquisition"] = {"status": "failed", "error_code": error.code}
            raise ReportPreparationUnavailable("report_acquisition_failed") from None
        steps["acquisition"] = {
            "operation_id": result.operation_id, "status": result.status, "error_code": result.error_code,
            "downloaded": result.downloaded, "reused": result.reused, "failed": result.failed,
            "gaps": result.gaps, "bytes": result.bytes}
        if result.status != "complete":
            raise ReportPreparationUnavailable("report_acquisition_failed")
        return result.operation_id

    def _operations(self, cik):
        """Complete exact-acquisition operations for the issuer, oldest first.

        Operation IDs have one-second resolution with a random suffix, so order by the
        time each operation fetched its (always refreshed) metadata; later metadata wins
        when a V2 admission merges the operations.
        """
        from stock_mates.sec_exact_acquisition import _operations
        found = [(max((a.acquired_at for a in artifacts.values()), default=""), receipt.operation_id, receipt)
                 for receipt, artifacts in _operations(self.corpus_root)
                 if receipt.cik == cik and receipt.status == "complete"]
        return [receipt for *_key, receipt in sorted(found, key=lambda item: item[:2])]

    def _save_identity(self, symbol, cik, operation_id):
        """Verified identity from the operation's retained ticker catalog and Submissions."""
        from stock_mates.sec_exact_acquisition import _operations, _blob_matches
        from stock_mates.storage.company_identity import CompanyIdentityRepository
        artifacts = next((a for r, a in _operations(self.corpus_root) if r.operation_id == operation_id), None)
        payloads = {}
        for name, role in (("tickers", "catalog/company-tickers"), ("submissions", f"issuers/CIK{cik}/submissions")):
            item = (artifacts or {}).get(role)
            if item is None or not _blob_matches(self.corpus_root, item.relative_path, item.sha256, item.byte_count):
                raise ReportPreparationUnavailable("report_company_identity_unavailable")
            payloads[name] = json.loads((self.corpus_root / item.relative_path).read_bytes())
        provider = self.provider_factory()
        try:
            entry = provider._parse_ticker_payload(payloads["tickers"]).get(symbol)
            if entry is None or entry.cik != cik:
                raise ReportPreparationUnavailable("report_company_identity_mismatch")
            identity = provider._parse_company_identity(entry, payloads["submissions"])
        except ReportPreparationUnavailable:
            raise
        except Exception:
            raise ReportPreparationUnavailable("report_company_identity_unavailable") from None
        finally:
            provider.close()
        with self.session_factory() as session:
            CompanyIdentityRepository(session).save(identity)
            session.commit()

    # ------------------------------------------------------------ readiness
    def _selection_usable(self, selection):
        """The selected build and index verify on this embedding profile (processing versions are not checked)."""
        return self._selection_problem(selection) in (None, "processing_versions_changed")

    def _selection_problem(self, selection):
        """None when the selection is reusable as is; else ``unusable``, ``embedding_profile_changed`` or
        ``processing_versions_changed`` (#1523)."""
        from stock_mates.retrieval.dense_incremental import load_prior_vectors
        from stock_mates.sec_lexical_v3_materialization import load_verified_application_v3_files
        try:
            plan = json.loads((self.corpus_root / selection.plan_relative_path).read_bytes())
            if tuple(plan["admitted_forms"]) != BUILD_FORMS:
                return "unusable"
            load_verified_application_v3_files(directory=self.v3_parent / selection.v3_receipt_digest,
                                               expected_receipt_digest=selection.v3_receipt_digest)
            load_prior_vectors(self.dense_parent / selection.dense_index_digest / "index",
                               expected_index_digest=selection.dense_index_digest, profile=self.embedding_profile)
        except ValueError as error:
            return "embedding_profile_changed" if str(error) == "dense_reuse_profile_incompatible" else "unusable"
        except Exception:
            return "unusable"
        return None if self.processing_versions_current(selection) else "processing_versions_changed"

    def processing_versions_current(self, selection):
        return build_versions_current(self.v3_parent, selection.v3_receipt_digest,
                                      mda_headings=self.settings.sec_mda_headings)

    def _corpus_readiness(self, cik, cutoff, selection):
        from stock_mates.sec_exact_acquisition import collect_raw_readiness
        from stock_mates.sec_lexical_v3_materialization import application_v3_readiness
        local = collect_raw_readiness(self.corpus_root, cik)
        if selection is not None:
            local = application_v3_readiness(
                local, corpus_root=self.corpus_root, plan_relative_path=selection.plan_relative_path,
                expected_plan_digest=selection.plan_digest,
                directory=self.v3_parent / selection.v3_receipt_digest,
                expected_receipt_digest=selection.v3_receipt_digest)
            if local.index_status == "compatible" and not self._dense_current(selection, cik, cutoff):
                local = local.model_copy(update={"index_status": "incompatible"})
        return local

    def _with_financials(self, symbol, request, metadata, local):
        from stock_mates.research.sec_freshness_preflight import resolve_sec_freshness
        from stock_mates.sec_financial_readiness import financial_readiness
        provisional = resolve_sec_freshness(request, metadata, local)
        with self.session_factory() as session:
            ready = financial_readiness(session, symbol=symbol, preflight=provisional).ready
        return local.model_copy(update={"financial_observations_present": ready})

    def _financial_missing(self, symbol, preflight):
        from stock_mates.sec_financial_readiness import financial_readiness
        with self.session_factory() as session:
            return financial_readiness(session, symbol=symbol, preflight=preflight).missing

    def _root(self, database, build_id, cik, cutoff):
        from sqlalchemy.orm import Session
        from stock_mates.research.product_engine import _ready_policy_decision
        from stock_mates.research.ranked_corpus import load_ranked_corpus
        engine = read_only_engine(database)
        try:
            with Session(engine) as session:
                return load_ranked_corpus(session=session, build_id=build_id, cik=cik, cutoff_at=cutoff,
                                          decision=_ready_policy_decision())
        finally:
            engine.dispose()

    def _dense_current(self, selection, cik, cutoff):
        # One preparation re-evaluates the same pair several times; verify it once.
        memo = getattr(self._local, "memo", None)
        if memo is None:
            memo = self._local.memo = {}
        key = (selection.v3_receipt_digest, selection.dense_index_digest, cik, cutoff)
        if key not in memo:
            memo[key] = self._verify_dense(selection, cik, cutoff)
        return memo[key]

    def _verify_dense(self, selection, cik, cutoff):
        from stock_mates.retrieval.dense_contracts import digest, render_document
        from stock_mates.retrieval.lancedb_index import load_lancedb_index
        try:
            root, chunks, *_ = self._root(self.v3_parent / selection.v3_receipt_digest / "application-v3.sqlite3",
                                          selection.build_id, cik, cutoff)
            by_id = {c.chunk_id: c for c in chunks}
            rendered = {c.chunk_id: digest("dense-document-input.v1",
                                           render_document(by_id[c.chunk_id].context, by_id[c.chunk_id].body))
                        for c in root.candidates}
            index = load_lancedb_index(self.dense_parent / selection.dense_index_digest / "index",
                                       expected_digest=selection.dense_index_digest, inventory=root,
                                       rendered_digests=rendered)
        except Exception:
            return False
        # A selection on another embedding profile is not current: re-prepare, never mix (#1121).
        return index.manifest.profile == self.embedding_profile

    def _admitted_accessions(self, selection):
        from stock_mates.grounded_research.corpus_admission import ADMISSION_ROOT, CorpusAdmissionManifestV1
        path = self.corpus_root / ADMISSION_ROOT / "admissions" / selection.plan_digest / (
            "corpus-admission-manifest-v1.json")
        manifest = CorpusAdmissionManifestV1.model_validate_json(path.read_bytes())
        return {e.candidate.accession for e in manifest.entries if e.disposition == "admitted"}

    # --------------------------------------------------------------- stages
    def _selected_build(self, selection):
        return dict(plan_relative_path=selection.plan_relative_path, plan_digest=selection.plan_digest,
                    admission_manifest_digest=selection.admission_manifest_digest,
                    receipt_digest=selection.v3_receipt_digest, build_id=selection.build_id,
                    database_sha256=selection.database_sha256)

    def _materialize(self, cik, selection, steps):
        from stock_mates.grounded_research.corpus_admission import (
            ADMISSION_ROOT, CorpusAdmissionError, admit_corpus, build_admission_plan_v2, canonical_digest,
            freeze_admission_plan, verify_admission)
        from stock_mates.sec_exact_acquisition import OPERATIONS_ROOT
        from stock_mates.sec_lexical_v3_materialization import materialize_application_v3
        receipts = [(OPERATIONS_ROOT / r.operation_id / "receipt.json").as_posix() for r in self._operations(cik)]
        if not receipts:
            raise ReportPreparationUnavailable("report_preparation_incomplete")
        try:
            plan = build_admission_plan_v2(corpus_root=self.corpus_root, operation_receipt_paths=receipts,
                                           issuer_ciks=[cik], admitted_forms=BUILD_FORMS)
            digest = canonical_digest(plan)
            relative = (ADMISSION_ROOT / "plans" / f"{digest}.json").as_posix()
            if not (self.corpus_root / relative).exists():
                freeze_admission_plan(self.corpus_root, plan, expected_plan_digest=digest)
            if (self.corpus_root / ADMISSION_ROOT / "admissions" / digest).exists():
                admission = verify_admission(self.corpus_root, plan_relative_path=relative,
                                             expected_plan_digest=digest)
            else:
                admission = admit_corpus(self.corpus_root, plan_relative_path=relative,
                                         expected_plan_digest=digest)
        except CorpusAdmissionError as error:
            steps["process"] = {"status": "failed", "error_code": error.code}
            raise ReportPreparationUnavailable("report_preparation_failed") from None
        reuse = {}
        prior = selection.v3_receipt_digest if selection is not None else self._latest_bound_build(cik)
        if prior is not None:
            reuse = dict(reuse_from=self.v3_parent / prior, expected_reuse_receipt_digest=prior)
        result = materialize_application_v3(
            corpus_root=self.corpus_root, plan_relative_path=relative, expected_plan_digest=digest,
            expected_admission_manifest_digest=admission.manifest_digest, output_parent=self.v3_parent,
            retention_settings=None, skip_unmappable_8k=True, mda_headings=self.settings.sec_mda_headings, **reuse)
        steps["process"] = {
            "status": "reused" if result.reused else "built", "plan_digest": digest,
            "receipt_digest": result.receipt_digest, "build_id": result.receipt.build_id,
            "processed": len(result.processed_snapshot_ids), "reused": len(result.reused_snapshot_ids),
            "skipped_8k": list(result.skipped_accessions),
            "storage": result.storage}
        return dict(plan_relative_path=relative, plan_digest=digest,
                    admission_manifest_digest=admission.manifest_digest, receipt_digest=result.receipt_digest,
                    build_id=result.receipt.build_id, database_sha256=result.receipt.database_sha256)

    def _financials(self, symbol, cik, cutoff, operation, steps, *, refresh=False):
        """Store the Companyfacts facts eligible at the cutoff. A ``refresh`` (the stored figures are already
        current, #1110) with no operation covering the cutoff re-reads the latest operation at its own cutoff:
        the facts the store already holds, through the current parser."""
        from stock_mates.research.canonical import parse_canonical_utc_timestamp_v1 as parse
        from stock_mates.sec_financial_readiness import SecFinancialReadinessError, prepare_sec_financial_observations
        operations = self._operations(cik)
        covering = [r.operation_id for r in operations if parse(r.cutoff) >= parse(cutoff)]
        operation_id = operation if operation in covering else (covering[-1] if covering else None)
        if operation_id is None and refresh and operations:
            operation_id, cutoff = operations[-1].operation_id, operations[-1].cutoff
        if operation_id is None:
            raise ReportPreparationUnavailable("report_preparation_incomplete")
        try:
            result = prepare_sec_financial_observations(
                self.corpus_root, operation_id, symbol=symbol, cik=cik, cutoff=cutoff,
                session_factory=self.session_factory, settings=self.settings)
        except SecFinancialReadinessError as error:
            steps["financials"] = {"status": "failed", "error_code": error.code}
            raise ReportPreparationUnavailable("report_preparation_failed") from None
        steps["financials"] = {"status": result.status, "operation_id": operation_id, "inserted": result.inserted,
                               "existing": result.existing, "bytes": result.bytes}

    def _scope(self, symbol, cik, cutoff, database, build_id, steps):
        """The report's own scope selection over the new build, before any embedding (#1126).

        A refusal the run would raise anyway stops here at zero cost, so the invalid-key
        rehearsal reaches it too. Other errors take the generic preparation failure.
        """
        from types import SimpleNamespace
        from sqlalchemy.orm import Session
        from stock_mates.research.report_notes_scope import POLICY
        from stock_mates.research.report_planner_led import eligible_topic_chunks
        from stock_mates.research.report_planner_led_runtime import load_planner_led_sources
        from stock_mates.research.report_runs import REPORT_CODES
        binding = SimpleNamespace(build_id=build_id, cutoff=cutoff,
                                  issuer_identities={symbol: SimpleNamespace(symbol=symbol, cik=cik)})
        engine = read_only_engine(database)
        try:
            with Session(engine) as session:
                sources, _ = load_planner_led_sources(binding, session, symbol)
                eligible_topic_chunks(sources, cutoff=cutoff, report_scope_policy=POLICY)
        except ValueError as error:
            if str(error) not in REPORT_CODES:
                raise
            steps["scope"] = {"status": "failed", "error_code": str(error)}
            raise ReportPreparationUnavailable(str(error)) from None
        finally:
            engine.dispose()
        steps["scope"] = {"status": "checked"}

    def _dense(self, symbol, cik, cutoff, build, selection, preparation_id, steps):
        from stock_mates.retrieval import dense_incremental
        from stock_mates.retrieval.dense_materialization import MaterializationLimitsV1, load_source, source_state
        if (selection is not None and selection.v3_receipt_digest == build["receipt_digest"]
                and self._dense_current(selection, cik, cutoff)):
            steps["dense"] = {"status": "current", "embedded_vectors": 0, "calls": 0}
            return selection.dense_index_digest
        database = self.v3_parent / build["receipt_digest"] / "application-v3.sqlite3"
        self._scope(symbol, cik, cutoff, database, build["build_id"], steps)
        root, *_ = self._root(database, build["build_id"], cik, cutoff)
        spec = dense_incremental.IncrementalDenseSpecV1(
            operation_id=f"report-prep-{preparation_id}", candidate_head=self._head(),
            database_sha256=build["database_sha256"], inventory=root, pricing=self.embedding_pricing,
            limits=MaterializationLimitsV1(**DENSE_LIMITS))
        rendered = load_source(database, spec)
        prior, reuse = None, {}
        # Reuse only vectors of the active profile: the selection's index when it has that
        # profile, else the latest bound index of this profile's scope (#1121).
        candidates = [] if selection is None else [selection.dense_index_digest]
        candidates.append(self._latest_bound_index(dense_incremental.scope_key(root, spec.profile)))
        for prior_digest in dict.fromkeys(d for d in candidates if d is not None):
            directory = self.dense_parent / prior_digest / "index"
            try:
                prior = dense_incremental.load_prior_vectors(directory, expected_index_digest=prior_digest,
                                                             profile=spec.profile)
            except ValueError:
                continue
            reuse = dict(reuse_from=directory, expected_reuse_index_digest=prior_digest)
            break
        memory = self._memory()
        bound = dense_incremental.bound_index(spec, rendered, self.dense_parent)
        if bound is None:
            ready = dense_incremental.preflight(spec, rendered, self.dense_parent, prior=prior,
                                                available_memory_bytes=memory)
            expected = ready["preflight_digest"]
        else:
            expected = None

        def unchanged():
            if source_state(database) != spec.database_sha256:
                raise ValueError("dense_source_changed")
        runtime = {}

        def adapter():
            made = self.embedding_adapter_factory(spec.pricing)
            if getattr(made, "runtime_build", None) is not None:
                runtime["runtime_build"] = made.runtime_build
            if getattr(made, "pin", None) is not None:
                runtime["embedding_pin"] = dict(made.pin)
            return made
        try:
            result = dense_incremental.prepare_incremental(
                spec, rendered, self.dense_parent, expected_preflight_digest=expected,
                available_memory_bytes=memory,
                adapter_factory=adapter,
                verify_source=unchanged, retention_settings=None, repository_root=self.repository_root, **reuse)
        except ValueError as error:
            steps["dense"] = {"status": "failed", "error_code": str(error) if str(error).startswith("dense_")
                              else "dense_failed"}
            # #1401: a local embedding server's cause is the user's to fix, so it reaches the run unchanged.
            local = str(error).startswith("dense_local_")
            raise ReportPreparationUnavailable(str(error) if local else "report_preparation_failed") from None
        steps["dense"] = {key: result.get(key) for key in (
            "status", "index_digest", "reused_vectors", "embedded_vectors", "accounting", "storage")}
        if spec.profile.schema_version == "embedding-profile.v2":
            steps["dense"].update(embedding_profile_digest=spec.profile.profile_digest, **runtime)
        return result["index_digest"]

    def _latest_bound_build(self, cik):
        """Without a usable selection, the latest verified bound build for this issuer alone."""
        from stock_mates.sec_lexical_v3_materialization import load_bindings, load_verified_application_v3_files
        try:
            bindings = [b for b in load_bindings(self.v3_parent) if b.ciks == (cik,)]
        except Exception:
            return None
        for binding in sorted(bindings, key=lambda b: (b.published_at, b.receipt_digest), reverse=True):
            try:
                load_verified_application_v3_files(directory=self.v3_parent / binding.receipt_digest,
                                                   expected_receipt_digest=binding.receipt_digest)
            except Exception:
                continue
            return binding.receipt_digest
        return None

    def _latest_bound_index(self, scope):
        from stock_mates.retrieval.dense_incremental import load_dense_bindings
        try:
            bindings = [b for b in load_dense_bindings(self.dense_parent) if b.scope_key == scope]
        except Exception:
            return None
        latest = max(bindings, key=lambda b: (b.published_at, b.index_digest), default=None)
        return None if latest is None else latest.index_digest

    def _retention(self, selection):
        """Remove superseded builds and indexes; failures are reported, never raised."""
        from stock_mates.retrieval.dense_retention import apply_dense_retention, plan_dense_retention
        from stock_mates.sec_lexical_v3_retention import RetentionError, apply_retention, plan_retention
        outcome = {}
        for name, plan, apply, kwargs in (
                ("v3", plan_retention, apply_retention,
                 dict(protect_receipt_digests=(selection.v3_receipt_digest,))),
                ("dense", plan_dense_retention, apply_dense_retention,
                 dict(repository_root=self.repository_root,
                      protect_index_digests=(selection.dense_index_digest,)))):
            parent = self.v3_parent if name == "v3" else self.dense_parent
            try:
                preview = plan(parent, settings=self.settings, **kwargs)
                result = apply(parent, preview, settings=self.settings, **kwargs)
                outcome[name] = {"status": "applied", "removed": len(result.removed),
                                 "bytes_before": result.bytes_before, "bytes_after": result.bytes_after}
            except RetentionError as error:
                outcome[name] = {"status": "skipped", "code": error.code}
            except Exception:
                outcome[name] = {"status": "failed", "code": "retention_failed"}
        return outcome

    def _head(self):
        if self.candidate_head is not None:
            return self.candidate_head
        try:
            head = subprocess.run(["git", "-C", str(self.repository_root), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True, timeout=10, encoding="utf-8").stdout.strip()
        except (OSError, subprocess.SubprocessError):
            head = ""
        return head if len(head) == 40 and all(c in "0123456789abcdef" for c in head) else "0" * 40

    def _memory(self):
        if self.available_memory_bytes is not None:
            return self.available_memory_bytes()
        from stock_mates.dense_index_command import available_memory_bytes
        return available_memory_bytes()


def build_versions_current(v3_parent, receipt_digest, *, mda_headings=False):
    """Today's processing versions produced this build: some binding of it records them (#1523).

    A rebuild that reproduces a build byte for byte binds it again under the new versions; its older binding stays.
    """
    from stock_mates.sec_lexical_v3_materialization import UNMAPPABLE_8K_POLICY, load_bindings, processing_versions
    try:
        bindings = [b for b in load_bindings(v3_parent) if b.receipt_digest == receipt_digest]
    except Exception:
        return False
    return any({k: v for k, v in b.processing_versions.items() if k not in UNMAPPABLE_8K_POLICY}
               == processing_versions(mda_headings=mda_headings) for b in bindings)


def _admitted(form):
    from stock_mates.grounded_research.corpus_admission import ADMITTED_FORMS
    return form in ADMITTED_FORMS


_SKIPPABLE = frozenset({"8-K", "8-K/A"})
# The selection fields a continued run must still find selected (#1029).
_PINNED = ("v3_receipt_digest", "build_id", "plan_digest", "dense_index_digest", "database_sha256")


def _gaps(preflight, admitted, skipped=frozenset()):
    """Requirements the source policy or an unmappable 8-K leaves open: recorded, never blocking."""
    forms = {item.accession: item.form for item in preflight.filings}
    gaps = set()
    for requirement in preflight.requirements:
        if requirement.kind == "acquire_raw" and not _admitted(forms[requirement.accession]):
            gaps.add((requirement.kind, requirement.accession))
        elif requirement.kind == "process" and requirement.accession not in admitted:
            gaps.add((requirement.kind, requirement.accession))
        elif requirement.kind == "process" and requirement.accession in skipped:
            gaps.add(("sec_8k_unmappable", requirement.accession))
    return gaps


def _selection_summary(selection):
    return {"build_id": selection.build_id, "v3_receipt_digest": selection.v3_receipt_digest,
            "dense_index_digest": selection.dense_index_digest, "plan_digest": selection.plan_digest}


def _utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


__all__ = ["ReportPreparation", "ReportPreparationUnavailable", "PreparedEvidence", "read_only_engine"]
