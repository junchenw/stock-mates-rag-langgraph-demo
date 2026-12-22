from __future__ import annotations

import logging
from pathlib import Path

from stock_mates.config import Settings, require_models
from stock_mates.llm import LiteLLMClient
from stock_mates.storage.db import (
    create_engine_for_path,
    create_session_factory,
    init_database,
)
from stock_mates.research.report_admission import ReportRunStore
from stock_mates.research.report_runs import LISTED_RUNS
from stock_mates.workbench.dependencies import WorkbenchDependencies

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SECTION_POLICY = 'report-section-writer.adaptive.v2'
logger = logging.getLogger(__name__)


def retain_report_runs(directory, repository_root, now):
    """Drop operational run files the retention rule no longer keeps (#1083)."""
    try:
        ReportRunStore(directory, repository_root=repository_root).apply_retention(
            now, (), listed=LISTED_RUNS)
    except Exception:
        logger.warning('report_run_retention_failed')


def _receipt_reader(settings):
    relative = settings.effective_report_receipt_directory
    if relative is None:
        return None
    from stock_mates.external_artifacts import resolve_external_artifact
    from stock_mates.research.report_planner_led_receipt import PlannerReceiptReader
    try:
        if settings.report_receipt_directory_derived:
            # The derived <root>/report-receipts folder is created on first use, never at load.
            root = Path(settings.external_artifacts_root).resolve(strict=True)
            repository = _REPOSITORY_ROOT.resolve(strict=True)
            if root == repository or root.is_relative_to(repository):
                raise ValueError('external root inside the repository')
            candidate = root / relative
            if not candidate.exists() and not candidate.is_symlink():
                candidate.mkdir(mode=0o700)
        directory = resolve_external_artifact(settings.external_artifacts_root,
            Path(relative), repository_root=_REPOSITORY_ROOT,
            expected_kind='directory')
    except (OSError, ValueError):
        raise ValueError('planner_receipt_destination_invalid') from None
    return PlannerReceiptReader(directory, highlight_rules=settings.report_highlight_rules)


def build_dependencies(settings: Settings, *, replay_saved_receipts: bool = False,
                       planner_led_config: dict | None = None) -> WorkbenchDependencies:
    # No built-in model (#1123): every startup, replay and generation-off included, needs both models selected.
    require_models(settings)
    # Replay and generation-off startups never import the runtime, so receipt-only
    # startup stays source-free.
    if (settings.report_receipt_directory_derived
            and not replay_saved_receipts and planner_led_config is None):
        # A derived receipt directory turns generation on only when the install can
        # actually generate; any configuration failure keeps today's generation-off
        # startup instead of a crash (#1070).
        # Explicit directories still fail closed with their own error.
        try:
            return _build_dependencies(settings)
        except (OSError, ValueError) as error:
            logger.warning('Report generation is off: the derived receipt directory could not be '
                           'used (%s). Set STOCK_MATES_REPORT_RECEIPT_DIRECTORY explicitly to see the '
                           'failure, or STOCK_MATES_DERIVE_EXTERNAL_PATHS=false.', error)
            settings = settings.model_copy(update={'report_receipt_directory': None})
    return _build_dependencies(settings, replay_saved_receipts=replay_saved_receipts,
                               planner_led_config=planner_led_config)


def _backend_model(settings):
    """The report model STOCK_MATES_LLM_MODEL names (bare profile id), with its provider name (#1179, #1123)."""
    from stock_mates.config import llm_model_id
    from stock_mates.llm.chat_providers import report_provider
    model = llm_model_id(settings)
    try:
        return model, report_provider(model)[0]
    except ValueError:
        raise ValueError('report_llm_backend_invalid') from None


def _chat_backend_stages(settings):
    """Planner and writer stages on the backend model, from its profile (#1120, #1179).

    Effort defaults (#1148) and the service tier come from the model profile. The writer stage also drives section
    plan and repair. Each stage's STOCK_MATES_REPORT_*_EFFORT setting may override its effort; receipts record it.
    """
    from stock_mates.llm.model_profiles import profile_value
    model, _provider = _backend_model(settings)
    defaults, allowed, tier = (profile_value(model, field) for field in ('stage_efforts', 'allowed_efforts', 'service_tier'))
    stages = {}
    for name, effort in defaults.items():
        if f'report_{name}_effort' in settings.model_fields_set:
            effort = getattr(settings, f'report_{name}_effort')
            if effort not in allowed:
                raise ValueError('report_llm_backend_effort_invalid')
        stages[name] = {'model': model, 'effort': effort, 'service_tier': tier}
    return stages


def _report_stages(settings):
    """The product's report configuration stages from settings: backend model, its writer parameters, embedding."""
    from stock_mates.research.report_pool_direct_writer import writer_parameters
    stages = _chat_backend_stages(settings)
    stages.update(writer_parameters(stages['writer']['model']))
    stages.update(_embedding_stage(settings))
    return stages


def _writer_timeout(model):
    """The writer client's timeout, from the model profile (#1177): adaptive section-plan and writer requests carry
    the whole pool and outlast the shared LLM timeout on large issuers (#907, #906, #967)."""
    from stock_mates.llm.model_profiles import profile_value
    return float(profile_value(model, 'writer_timeout_seconds'))


def _embedding_stage(settings):
    """The embedding stage of the model STOCK_MATES_EMBEDDING_MODEL selects (#1121, #1123): the recorded model name
    (never the selection id), effort and tier come from its catalog entry."""
    from stock_mates.config import embedding_model_selection
    entry = embedding_model_selection(settings)
    return {'embedding': {'model': entry.pricing.model, 'effort': entry.effort, 'service_tier': entry.service_tier}}


def _litellm_report_client(settings, model, timeout_seconds):
    return LiteLLMClient(settings, model=model, timeout_seconds=timeout_seconds, max_retries=0)


def _anthropic_client(settings, model, timeout_seconds):
    from stock_mates.llm.anthropic_messages import AnthropicMessagesClient
    return AnthropicMessagesClient(settings, model=model, timeout_seconds=timeout_seconds)


# The zero-retry client per provider in llm/chat_providers.py (#1179); never per model. Reports and the writer's
# answer mode (#1289) share it.
_PROVIDER_CLIENTS = {'openai': _litellm_report_client, 'anthropic': _anthropic_client}


def _report_client(settings, model, timeout_seconds):
    """Zero-retry client for one report stage, built for the model's provider (#1179)."""
    from stock_mates.llm.chat_providers import report_provider
    return _PROVIDER_CLIENTS[report_provider(model)[0]](settings, model, timeout_seconds)


def _answer_client(settings):
    """The writer's answer mode on the backend model (#1289): zero retries, at most its profile's writer timeout."""
    from stock_mates.llm.model_profiles import profile
    model, _provider = _backend_model(settings)
    item = profile(model)
    if item is None or item.writer_timeout_seconds is None:
        raise ValueError('report_llm_backend_invalid')
    return _report_client(settings, model, min(settings.llm_timeout_seconds, float(item.writer_timeout_seconds)))


def _build_dependencies(settings: Settings, *, replay_saved_receipts: bool = False,
                        planner_led_config: dict | None = None) -> WorkbenchDependencies:
    if replay_saved_receipts and (planner_led_config is not None
            or settings.sec_corpus_root is not None):
        raise ValueError('report_replay_configuration_invalid')
    reader = _receipt_reader(settings)
    if replay_saved_receipts:
        if reader is None:
            raise ValueError('planner_receipt_destination_required')
        from stock_mates.workbench.errors import WorkbenchError
        def denied_database():
            raise WorkbenchError(status_code=409, code='receipt_replay_database_forbidden',
                                 message='Receipt replay cannot access a database.')
        return WorkbenchDependencies(session_factory=denied_database,engine=None,
            planner_receipt_reader=reader,
            replay_saved_receipts=True)
    producer = (
        planner_led_config is not None or reader is not None)
    product = producer and planner_led_config is None
    pool_configuration=None
    if producer:
        # An unvalidated copy (model_copy) must never act as a silent rollback.
        if settings.report_section_contract != SECTION_POLICY:
            raise ValueError('report_section_contract_invalid')
        from stock_mates.research.report_pool_direct_writer import PoolDirectConfiguration, configuration_record
        stages=_report_stages(settings)
        pool_configuration=PoolDirectConfiguration.model_validate((planner_led_config or {}).get('configuration',stages))
        configuration_record(pool_configuration)
    if product and (settings.external_artifacts_root is None or settings.sec_user_agent is None
                        or settings.ensure_sec_corpus_root(repository_root=_REPOSITORY_ROOT) is None):
        raise ValueError('report_preparation_configuration_invalid')
    if product:
        # Each selected model's provider names its own key; an OpenAI key is needed only by an OpenAI chat or
        # embedding model (#1228). The backend check keeps its own refusal for an unknown provider.
        _backend_model(settings)
        if settings.missing_provider_keys:
            raise ValueError('planner_client_binding_invalid')
        from stock_mates.retrieval.dense_contracts import refuse_model_mismatch, settings_embedding
        selected = settings_embedding(settings)[1].model
        if selected != pool_configuration.embedding.model:
            refuse_model_mismatch('report_embedding_binding_invalid', built=pool_configuration.embedding.model,
                                  selected=selected, subject='report configuration', log=logger)
    if producer:
        from stock_mates.research.report_planner_led_runtime import validate_planner_clients
        options=dict(planner_led_config or {})
        options.pop('configuration',None)
        # #1292: the planner's structure stage carries the whole pool, so its client takes the pool-sized timeout too.
        planner_client=options.pop('client') if 'client' in options else _report_client(
            settings,pool_configuration.planner.model,
            max(settings.llm_timeout_seconds,_writer_timeout(pool_configuration.planner.model)))
        writer_client=(options.pop('writer_client') if 'writer_client' in options else
            planner_client if 'client' in (planner_led_config or {}) else
            _report_client(settings,pool_configuration.writer.model,
                           max(settings.llm_timeout_seconds,_writer_timeout(pool_configuration.writer.model))))
        validate_planner_clients(pool_configuration,planner_client,writer_client)
    engine = create_engine_for_path(settings.database_path)
    init_database(engine)
    session_factory = create_session_factory(engine)

    planner_led_runner=None
    if producer:
        from stock_mates.research.report_planner_led_runtime import PlannerLedReportRunner, ProductPlannerLedReports
        if product:
            def filing_inventory_source(cik):
                # Lazy: readers and source-free replay never construct
                # a metadata provider. The method itself enforces zero retries.
                from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
                provider=SecEdgarProvider(settings)
                try:
                    return provider.fetch_recent_filing_inventory(cik)
                finally:
                    provider.close()
            options.update(receipt_directory=reader.directory,filing_inventory_source=filing_inventory_source)
            from stock_mates.research.report_preparation import ReportPreparation
            # A held company lock refuses at once (report_preparation_busy) instead of
            # holding a background slot while it waits: no hidden queue (#1028).
            options['preparation']=ReportPreparation(settings=settings,session_factory=session_factory,
                                                     repository_root=_REPOSITORY_ROOT,
                                                     lock_timeout_seconds=0)
        options['report_section_policy']=SECTION_POLICY
        from stock_mates.research.report_planner_led_runtime import ADAPTIVE_CONTEXT_POLICIES
        if product and SECTION_POLICY in ADAPTIVE_CONTEXT_POLICIES:
            # Inspectable company-context copies live beside receipts, outside Git (#978).
            context_directory=Path(settings.external_artifacts_root).resolve(strict=True)/'company-context'
            context_directory.mkdir(exist_ok=True)
            options['company_context_directory']=context_directory
        options.setdefault('extension_sentences',settings.report_extension_sentences)
        options.setdefault('reliability_rules',settings.report_reliability_rules)
        runner_type=ProductPlannerLedReports if product else PlannerLedReportRunner
        planner_led_runner=runner_type(session_factory=session_factory,
            client=planner_client,writer_client=writer_client,configuration=pool_configuration,
            repository_root=_REPOSITORY_ROOT,**options)
    guard = None
    if product:
        # One backend owns the operational state (#1027): a second one is refused before any
        # reconciliation, run-status write or execution. ReportBackendBusy is deliberately
        # not a ValueError, so the derived-directory fallback never hides it as generation-off.
        from stock_mates.research.report_admission import (
            ReportRunStore, acquire_operational_guard, release_operational_guard)
        try:
            acquire_operational_guard(reader.directory)
        except BaseException:
            engine.dispose()
            raise
        guard = reader.directory
        try:
            # Owners that exited without releasing are released truthfully; nothing executes.
            reconciled = ReportRunStore(guard, repository_root=_REPOSITORY_ROOT).reconcile()
        except BaseException:
            release_operational_guard(guard)
            engine.dispose()
            raise
        if reconciled['skipped']:
            logger.warning('Report run reconciliation skipped %d malformed run(s).', reconciled['skipped'])
    dependencies = WorkbenchDependencies(
        session_factory=session_factory,
        engine=engine,
        answer_llm_client=_answer_client(settings),
        planner_led_runner=planner_led_runner,
        planner_receipt_reader=reader,
        external_artifacts_root=(Path(settings.external_artifacts_root)
                                 if settings.external_artifacts_root is not None else None),
        operational_guard=guard,
        ticker_check=_ticker_check(settings) if product else None,
    )
    if guard is not None:
        try:
            retain_report_runs(guard, _REPOSITORY_ROOT, dependencies.clock())
        except BaseException:
            release_operational_guard(guard)
            engine.dispose()
            raise
    return dependencies


def _ticker_check(settings: Settings):
    from stock_mates.data.providers.sec_edgar_provider import SecEdgarProvider
    from stock_mates.workbench.ticker_check import TickerCheck
    return TickerCheck(lambda: SecEdgarProvider(settings))
