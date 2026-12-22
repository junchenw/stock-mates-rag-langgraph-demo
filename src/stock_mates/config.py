from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, PrivateAttr, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


logger = logging.getLogger(__name__)

# Standard folders under STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT used when the specific
# setting is blank (#1070). Explicit values always win.
DERIVED_SEC_CORPUS_DIRECTORY = "sec-corpus"
DERIVED_RECEIPT_DIRECTORY = "report-receipts"
# Any update of these through model_copy drops derivation from the copy, so a
# harness that sets or clears one never inherits a path derived from older values.
_DERIVATION_INPUTS = frozenset({
    "external_artifacts_root", "derive_external_paths", "sec_corpus_root",
    "report_receipt_directory", "openai_api_key", "sec_user_agent",
})
# Read settings that are on their way out: each keeps working and load_settings()
# logs one warning per call when the key is present in the environment or .env.
DEPRECATED_SETTINGS = {
    "report_section_contract": "STOCK_MATES_REPORT_SECTION_CONTRACT is deprecated: its only valid value "
                               "is the default. Remove it from .env.",
}


class Settings(BaseSettings):
    log_level: str = "INFO"
    report_language: str = "en"
    database_path: Path = Path("data/stock_mates.sqlite3")
    external_artifacts_root: Path | None = None
    # Settings loaded from the environment derive blank SEC corpus and receipt
    # paths from the external root (effective_* accessors). False restores the
    # pre-#1070 behaviour: a blank path is absent.
    derive_external_paths: bool = True
    sec_corpus_root: Path | None = None
    # Owner-set disk budget for external_artifacts_root, in GiB. Storage status
    # reports usage against it; nothing is enforced or removed automatically.
    external_artifacts_budget_gib: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    provider_timeout_seconds: float = 10.0
    provider_max_retries: int = 3
    # #1281: worker count of the parallel paid-check driver, TOTAL across concurrent paid batches (org-wide limits).
    # Unset: the driver's own default. The per-batch spend ceiling is never a setting.
    paid_check_workers: int | None = Field(default=None, ge=1)
    # Named by the static capability catalog's BLS and Treasury bindings (and yfinance further down); kept
    # for the multi-source profile work (#955). They toggle nothing at run time today.
    bls_macro_report_enabled: bool = True
    treasury_rates_report_enabled: bool = True
    # Retained acquisition opt-in; no longer enables Workbench generation.
    report_receipt_directory: str | None = None
    # Display-only highlight rules for the readable view when a saved report opens (growth to one decimal marked
    # calculated, free cash flow inputs that reproduce the result, no net cash on a single long-term debt total,
    # segment measures named as tagged). On by default; receipts and their checks are unchanged.
    report_highlight_rules: bool = True
    # The only producer since #1052. Blank selects it; the retired `none` and
    # adaptive v1 values and unknown values fail closed. Saved-report readers
    # never read this setting.
    report_section_contract: Literal['report-section-writer.adaptive.v2'] = 'report-section-writer.adaptive.v2'
    # The chat model for report generation and Library Q&A and the embedding model for report retrieval (#1123).
    # Stock Mates has no built-in choice: both are required, unset or blank means unset, and require_models()
    # refuses startup with the menu. llm_model is `<provider>/<id>` of a report profile in llm/model_profiles.json
    # (the profile picks the client, efforts, tier and prices); embedding_model is `<provider>/<id>` of an
    # approved embedding model in llm/embedding_profiles.json (its profile, pricing and, under `local`, file).
    llm_model: str | None = None
    embedding_model: str | None = None
    # Per-stage effort overrides; the defaults come from the chat model's profile.
    report_planner_effort: str = 'medium'
    report_writer_effort: str = 'medium'
    # Plumbing for `local/...` embedding models: an owner-run llama-server (loopback only; Stock Mates never starts
    # it) and its GGUF file, else the model's default under the external root. The URL is an address, not a model
    # choice, so it keeps its default (owner decision on #1181).
    local_embedding_url: str = 'http://127.0.0.1:8091'
    local_embedding_model_path: Path | None = None
    # Repair v5 (#1049): sentences an audit extension may add to a claim; recorded in each receipt.
    report_extension_sentences: int = Field(2, ge=2, le=3)
    # The report reliability rules (owner D2): planner v8 trims a structure repair's length overruns and writer
    # section-tag rule v2 re-tags a claim filed under a question ID's stem. On by default; each run records the
    # policies it used, so saved reports replay whatever this is set to.
    report_reliability_rules: bool = True
    yfinance_enabled: bool = False
    # #1552 switch, on by default (owner go 2026-12-15): new report-preparation builds extract 10-Q MD&A headings
    # (extractor 10q-mda.v6 with packing, #1562, #1558); false keeps v1 and is the rollback. Turning it on or off
    # rebuilds the evidence on the next report; stored builds and receipts are untouched, and frozen evaluation follows
    # each registered case's own versions.
    sec_mda_headings: bool = True
    # Extra Host names the Workbench answers to besides loopback (a Tailscale name or IP), comma-separated, no
    # ports or wildcards (#1391). Checked by the Workbench at startup; it never changes the loopback bind.
    workbench_allowed_hosts: str = ''

    llm_timeout_seconds: float = 60.0
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    sec_user_agent: str | None = None

    model_config = SettingsConfigDict(
        env_prefix="STOCK_MATES_",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator(
        "external_artifacts_root",
        "sec_corpus_root",
        "external_artifacts_budget_gib",
        "report_receipt_directory",
        "openai_api_key",
        "anthropic_api_key",
        "sec_user_agent",
        "local_embedding_model_path",
        "llm_model",
        "embedding_model",
        mode="before",
    )
    @classmethod
    def _blank_optional_values_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("paid_check_workers", mode="before")
    @classmethod
    def _paid_check_workers_positive_integer(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            if not text.isascii() or not text.isdigit():
                raise ValueError("must be a positive integer")
            return int(text)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("must be a positive integer")
        return value

    @field_validator("report_section_contract", mode="before")
    @classmethod
    def _blank_section_contract_is_default(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return cls.model_fields["report_section_contract"].default
        if value in ('none', 'report-section-writer.adaptive.v1'):
            raise ValueError(
                'report_section_contract_retired: use report-section-writer.adaptive.v2 or leave it unset')
        return value

    @field_validator("local_embedding_url", mode="before")
    @classmethod
    def _blank_local_embedding_url_is_default(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return cls.model_fields["local_embedding_url"].default
        return value

    # Only load_settings() turns derivation on; Settings(...) built directly never
    # derives, so harnesses and tests keep their exact explicit configuration.
    _derive_paths: bool = PrivateAttr(default=False)

    def model_copy(self, *, update: dict[str, Any] | None = None, deep: bool = False) -> "Settings":
        copied = super().model_copy(update=update, deep=deep)
        if update and _DERIVATION_INPUTS.intersection(update):
            copied._derive_paths = False
        return copied

    def _derivation_root(self) -> Path | None:
        if not (self._derive_paths and self.derive_external_paths) or self.external_artifacts_root is None:
            return None
        root = Path(self.external_artifacts_root)
        if not root.is_absolute() or root.is_symlink() or not root.is_dir():
            return None
        return root

    @property
    def derived_sec_corpus_root(self) -> Path | None:
        """<root>/sec-corpus when the setting is blank and derivation applies; may not exist yet."""
        root = None if self.sec_corpus_root is not None else self._derivation_root()
        return None if root is None else root / DERIVED_SEC_CORPUS_DIRECTORY

    @property
    def effective_sec_corpus_root(self) -> Path | None:
        """The explicit SEC corpus root, else the derived one when it already exists."""
        if self.sec_corpus_root is not None:
            return self.sec_corpus_root
        derived = self.derived_sec_corpus_root
        return derived if derived is not None and derived.is_dir() and not derived.is_symlink() else None

    def ensure_sec_corpus_root(self, *, repository_root: Path) -> Path | None:
        """Effective corpus root, creating the derived folder on first use (never at load).

        Nothing is created inside the repository; the caller's validation then rejects it.
        """
        derived = self.derived_sec_corpus_root
        if derived is not None and not derived.exists() and not derived.is_symlink():
            repository = Path(repository_root).resolve(strict=True)
            parent = derived.parent.resolve(strict=True)
            if parent != repository and not parent.is_relative_to(repository):
                derived.mkdir(mode=0o700)
        return self.effective_sec_corpus_root

    @property
    def report_receipt_directory_derived(self) -> bool:
        return (self.report_receipt_directory is None and self._derivation_root() is not None
                and not self.missing_provider_keys and self.sec_user_agent is not None)

    @property
    def missing_provider_keys(self) -> tuple[str, ...]:
        """Settings fields of the selected models' provider keys that are unset (#1228)."""
        return tuple(name for name in required_provider_keys(self) if getattr(self, name) is None)

    @property
    def effective_report_receipt_directory(self) -> str | None:
        """Explicit root-relative receipt directory, else report-receipts when generation can run."""
        if self.report_receipt_directory is not None:
            return self.report_receipt_directory
        return DERIVED_RECEIPT_DIRECTORY if self.report_receipt_directory_derived else None


def local_env_path(*, cwd: Path | None = None) -> Path | None:
    """Where the checkout's local .env lives (beside the git common dir, so a worktree's is the primary
    checkout's), whether or not it exists yet; None outside a git checkout (#1324)."""
    working_directory = Path.cwd() if cwd is None else Path(cwd)
    try:
        completed = subprocess.run(
            [
                "git",
                "-C",
                str(working_directory),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            check=False,
            capture_output=True,
            text=True, encoding="utf-8",
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    common_directory = Path(completed.stdout.strip()).resolve()
    if common_directory.name != ".git":
        return None
    return common_directory.parent / ".env"


def discover_local_env_file(*, cwd: Path | None = None) -> Path | None:
    env_file = local_env_path(cwd=cwd)
    return env_file.resolve() if env_file is not None and env_file.is_file() else None


def load_settings() -> Settings:
    settings = Settings(_env_file=discover_local_env_file())
    settings._derive_paths = True
    _log_configuration_warnings(settings)
    return settings


def _log_configuration_warnings(settings: Settings) -> None:
    """One warning per deprecated key present and per stale path; never raises (#1070)."""
    for key, message in DEPRECATED_SETTINGS.items():
        if key in settings.model_fields_set:
            logger.warning(message)
    root = settings.external_artifacts_root
    if root is not None and not Path(root).is_dir():
        logger.warning("STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT points at a missing directory; "
                       "external features and derived paths are off.")
    elif root is not None and settings.report_receipt_directory is not None and not (
            Path(root) / settings.report_receipt_directory).is_dir():
        logger.warning("STOCK_MATES_REPORT_RECEIPT_DIRECTORY points at a missing directory.")
    if settings.sec_corpus_root is not None and not Path(settings.sec_corpus_root).is_dir():
        logger.warning("STOCK_MATES_SEC_CORPUS_ROOT points at a missing directory.")
    if (settings.derive_external_paths and settings._derivation_root() is not None
            and settings.report_receipt_directory is None
            and not settings.report_receipt_directory_derived):
        missing = [f"STOCK_MATES_{name.upper()}" for name in settings.missing_provider_keys]
        if settings.sec_user_agent is None:
            missing.append("STOCK_MATES_SEC_USER_AGENT")
        logger.warning("Report generation stays off: the receipt directory is not derived until %s "
                       "is set.", " and ".join(missing))


class ModelNotSelected(ValueError):
    """The chat or embedding model is missing or unknown; the message lists the menu (#1123)."""


def _menu(values: list[str]) -> str:
    return ", ".join(sorted(values))


def llm_models() -> list[str]:
    """`<provider>/<id>` of every report model profile, from llm/model_profiles.json."""
    from stock_mates.llm import model_profiles
    return [f"{item.capacity.provider}/{item.id}" for item in model_profiles._profiles().values()
            if item.backend_policy is not None and item.capacity is not None]


def _chosen(settings: Any, field: str) -> str | None:
    value = getattr(settings, field, None)
    return value if isinstance(value, str) and value.strip() else None


def _llm_problem(settings: Any) -> str | None:
    value, menu = _chosen(settings, "llm_model"), llm_models()
    if value is None:
        return ("STOCK_MATES_LLM_MODEL is not set. Stock Mates has no default model; pick one of the report models "
                f"in src/stock_mates/llm/model_profiles.json: {_menu(menu)}.")
    if value not in menu:
        return f"STOCK_MATES_LLM_MODEL is not a report model. Pick one of: {_menu(menu)}."
    return None


def _embedding_problem(settings: Any) -> str | None:
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    value, menu = _chosen(settings, "embedding_model"), list(EMBEDDING_MODELS)
    if value is None:
        return ("STOCK_MATES_EMBEDDING_MODEL is not set. Stock Mates has no default embedding model; pick one of: "
                f"{_menu(menu)}.")
    if value not in menu:
        return f"STOCK_MATES_EMBEDDING_MODEL is not an embedding model. Pick one of: {_menu(menu)}."
    return None


def require_models(settings: Any) -> None:
    """Refuse unless the chat and embedding models are both selected and known; one message lists every problem."""
    problems = [p for p in (_llm_problem(settings), _embedding_problem(settings)) if p is not None]
    if problems:
        raise ModelNotSelected("\n".join(problems))


def llm_model_id(settings: Any) -> str:
    """The chat model's bare profile id (what receipts record and the provider is called with)."""
    problem = _llm_problem(settings)
    if problem is not None:
        raise ModelNotSelected(problem)
    return _chosen(settings, "llm_model").partition("/")[2]


def required_provider_keys(settings: Any) -> tuple[str, ...]:
    """Key settings the selected chat and embedding models need, read from their profiles (#1228).

    Each model's provider names its own key (``CHAT_PROVIDERS``); a provider with none, such as a local
    embedding server, needs none. An unselected or unknown model contributes nothing and never raises:
    startup refuses it through ``require_models``.
    """
    from stock_mates.llm.chat_providers import CHAT_PROVIDERS, report_provider
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    providers = []
    if _llm_problem(settings) is None:
        try:
            providers.append(report_provider(_chosen(settings, "llm_model").partition("/")[2])[0])
        except ValueError:
            pass
    if _embedding_problem(settings) is None:
        providers.append(EMBEDDING_MODELS[_chosen(settings, "embedding_model")].provider)
    keys = (getattr(CHAT_PROVIDERS.get(provider), "api_key_setting", None) for provider in providers)
    return tuple(dict.fromkeys(key for key in keys if key is not None))


def embedding_model_selection(settings: Any):
    """The approved embedding catalog entry the settings select (llm/embedding_profiles.json)."""
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    problem = _embedding_problem(settings)
    if problem is not None:
        raise ModelNotSelected(problem)
    return EMBEDDING_MODELS[_chosen(settings, "embedding_model")]
