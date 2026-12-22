"""#1070: minimal .env.example, deprecations, retired settings and derived paths."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

import stock_mates.config as config_module
from stock_mates.config import DEPRECATED_SETTINGS, Settings, load_settings
from tests.model_selection import GPT, HAIKU, OPENAI_EMBEDDING, VOYAGE, models
from tests.test_config import clear_config_env

REPOSITORY = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = REPOSITORY / ".env.example"


@pytest.fixture
def env(monkeypatch):
    """load_settings() over process variables only: no settings file is discovered."""
    clear_config_env(monkeypatch)
    for key in ("STOCK_MATES_DENSE_PRODUCT_CATALOG",
                "STOCK_MATES_REPORT_RECEIPT_DIRECTORY", "STOCK_MATES_SEC_CORPUS_ROOT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config_module, "discover_local_env_file", lambda **_kwargs: None)
    return monkeypatch


def _config_warnings(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records
            if record.name == "stock_mates.config" and record.levelno == logging.WARNING]


def _active_example_lines() -> dict[str, str]:
    values = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "artifacts"
    root.mkdir()
    return root


# --- minimal example, removed and deprecated keys ---------------------------------


REQUIRED_KEYS = {"STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT", "STOCK_MATES_SEC_USER_AGENT",
                 "STOCK_MATES_LLM_MODEL", "STOCK_MATES_EMBEDDING_MODEL"}


def _example_keys() -> set[str]:
    """Every `KEY=` line, active or commented out, at the start of a line."""
    import re
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    return set(re.findall(r"^#? ?(STOCK_MATES_[A-Z0-9_]+)=", text, flags=re.MULTILINE))


def test_env_example_active_lines_are_the_required_settings_and_nothing_has_a_default():
    # Required first and blank (no built-in model); the one value is the owner's #1281 paid-check choice.
    assert set(_active_example_lines()) == REQUIRED_KEYS | {"STOCK_MATES_PAID_CHECK_WORKERS"}
    assert {key for key, value in _active_example_lines().items() if value} == {"STOCK_MATES_PAID_CHECK_WORKERS"}
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    # The required block comes before the optional one, and the provider keys are optional lines (#1228).
    required_at, optional_at = text.index("# REQUIRED"), text.index("# OPTIONAL")
    assert all(required_at < text.index(f"\n{key}=") < optional_at for key in REQUIRED_KEYS)
    assert "# STOCK_MATES_OPENAI_API_KEY=\n# STOCK_MATES_ANTHROPIC_API_KEY=" in text
    assert text.index("# STOCK_MATES_OPENAI_API_KEY=") < optional_at


def test_example_lists_exactly_the_approved_models_and_names_the_key_each_needs():
    import re
    from stock_mates.config import llm_models, required_provider_keys
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    from types import SimpleNamespace
    listed = dict(re.findall(r"^#\s+((?:anthropic|openai|local)/\S+)\s+(.*)$",
                             ENV_EXAMPLE.read_text(encoding="utf-8"), flags=re.MULTILINE))
    assert set(listed) == set(llm_models()) | set(EMBEDDING_MODELS)
    for model, note in listed.items():
        chat, embedding = (model, None) if model in llm_models() else (None, model)
        for key in required_provider_keys(SimpleNamespace(llm_model=chat, embedding_model=embedding)):
            assert f"STOCK_MATES_{key.upper()}" in note, model
    assert not any("default" in note for note in listed.values())  # no model is marked as a default


def test_init_and_doctor_name_every_required_setting_in_the_example(tmp_path, monkeypatch):
    from stock_mates.workbench.cli import doctor, init
    guide = "\n".join(init.guide_lines())
    for key in REQUIRED_KEYS:
        assert key in guide, key
    clear_config_env(monkeypatch)
    settings = Settings(_env_file=None)
    outcome = "\n".join(check.detail for check in doctor.settings_checks(settings, REPOSITORY))
    for key in REQUIRED_KEYS:
        assert key in outcome, key


def test_example_drops_the_retired_and_dead_keys():
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    for dead in ("YFINANCE_ENABLED", "BLS_MACRO_REPORT_ENABLED", "TREASURY_RATES_REPORT_ENABLED", "REPORT_LANGUAGE",
                 "LOG_LEVEL", "ENVIRONMENT", "DENSE_PRODUCT_CATALOG", "SEC_LEXICAL_V3_BUILD_ID", "REPORT_SECTION_CONTRACT",
                 "REPORT_PLANNER_MODEL", "REPORT_WRITER_MODEL", "REPORT_EMBEDDING_MODEL", "LLM_BACKEND",
                 "EMBEDDING_BACKEND", "LOCAL_EMBEDDING_MODEL=", "LLM_PROVIDER", "GEMINI_API_KEY", "OLLAMA_BASE_URL"):
        assert f"STOCK_MATES_{dead}" not in text, dead
    assert "Library" not in text


def test_a_straight_copy_of_the_example_refuses_until_both_models_are_picked(env, tmp_path):
    from stock_mates.config import ModelNotSelected
    from stock_mates.workbench import lifecycle
    for key, value in _active_example_lines().items():
        env.setenv(key, value)
    env.setenv("STOCK_MATES_DATABASE_PATH", str(tmp_path / "app.sqlite3"))
    with pytest.raises(ModelNotSelected, match="STOCK_MATES_LLM_MODEL is not set(.|\n)*STOCK_MATES_EMBEDDING_MODEL is not set"):
        lifecycle.build_dependencies(load_settings())


def test_workbench_starts_from_only_the_minimal_example_lines(env, tmp_path):
    from stock_mates.workbench import lifecycle
    filled = {"STOCK_MATES_SEC_USER_AGENT": "Synthetic test test@example.com",
              **{f"STOCK_MATES_{name}_MODEL": value for name, value in (("LLM", GPT), ("EMBEDDING", OPENAI_EMBEDDING))}}
    env.setenv("STOCK_MATES_OPENAI_API_KEY", "synthetic-only")  # an optional line in the example (#1228)
    for key, value in _active_example_lines().items():
        env.setenv(key, filled.get(key, value))
    env.setenv("STOCK_MATES_DATABASE_PATH", str(tmp_path / "app.sqlite3"))
    settings = load_settings()
    assert settings.external_artifacts_root is None
    assert settings.effective_report_receipt_directory is None
    assert settings.effective_sec_corpus_root is None
    deps = lifecycle.build_dependencies(settings)
    try:
        assert deps.planner_led_runner is None  # generation off until the root, key and contact are set
        assert deps.ticker_check is None  # the ticker check belongs to the product shape (#1350)
    finally:
        deps.engine.dispose()


def test_environment_setting_is_removed_and_ignored(env):
    assert "environment" not in Settings.model_fields
    env.setenv("STOCK_MATES_ENVIRONMENT", "production")
    assert not hasattr(load_settings(), "environment")


def test_retired_report_settings_are_removed_and_ignored(env, caplog):
    # #1071: the build id, dense catalog and preparation-off rollback no longer exist; leftovers do nothing.
    for name in ("report_preparation_enabled", "sec_lexical_v3_build_id", "dense_product_catalog"):
        assert name not in Settings.model_fields
        env.setenv(f"STOCK_MATES_{name.upper()}", "false" if name == "report_preparation_enabled" else "x" * 64)
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        settings = load_settings()
    assert not any(hasattr(settings, name) for name in (
        "report_preparation_enabled", "sec_lexical_v3_build_id", "dense_product_catalog"))
    assert _config_warnings(caplog) == []


@pytest.mark.parametrize("key", sorted(DEPRECATED_SETTINGS))
def test_each_deprecated_key_warns_exactly_once_and_keeps_working(env, caplog, key):
    value = {"report_section_contract": "report-section-writer.adaptive.v2"}[key]
    env.setenv(f"STOCK_MATES_{key.upper()}", value)
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        settings = load_settings()
    named = [message for message in _config_warnings(caplog) if f"STOCK_MATES_{key.upper()}" in message]
    assert named == [DEPRECATED_SETTINGS[key]]


def test_blank_deprecated_line_still_warns_so_it_is_removed(env, caplog):
    env.setenv("STOCK_MATES_REPORT_SECTION_CONTRACT", "")
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        load_settings()
    assert _config_warnings(caplog) == [DEPRECATED_SETTINGS["report_section_contract"]]


def test_no_warning_without_deprecated_keys(env, caplog):
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        load_settings()
    assert _config_warnings(caplog) == []


def test_stale_explicit_paths_warn(env, caplog, tmp_path):
    root = _root(tmp_path)
    env.setenv("STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT", str(root))
    env.setenv("STOCK_MATES_REPORT_RECEIPT_DIRECTORY", "gone")
    env.setenv("STOCK_MATES_SEC_CORPUS_ROOT", str(tmp_path / "gone-corpus"))
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        load_settings()
    warnings = _config_warnings(caplog)
    assert any("STOCK_MATES_REPORT_RECEIPT_DIRECTORY" in item for item in warnings)
    assert any("STOCK_MATES_SEC_CORPUS_ROOT" in item for item in warnings)


def test_output_affecting_defaults_are_pinned():
    settings = Settings(_env_file=None)
    assert (settings.report_section_contract, settings.llm_model, settings.embedding_model,
            settings.report_planner_effort, settings.report_writer_effort,
            settings.report_extension_sentences,
            settings.report_language, settings.llm_timeout_seconds,
            settings.yfinance_enabled,
            settings.bls_macro_report_enabled, settings.treasury_rates_report_enabled,
            settings.provider_timeout_seconds, settings.provider_max_retries,
            settings.derive_external_paths) == (
        "report-section-writer.adaptive.v2", None, None, "medium", "medium", 2, "en", 60.0,
        False, True, True, 10.0, 3, True)


# --- derived paths ---------------------------------------------------------------


def _generation_env(env, root):
    env.setenv("STOCK_MATES_LLM_MODEL", GPT)
    env.setenv("STOCK_MATES_EMBEDDING_MODEL", OPENAI_EMBEDDING)
    env.setenv("STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT", str(root))
    env.setenv("STOCK_MATES_OPENAI_API_KEY", "synthetic-only")
    env.setenv("STOCK_MATES_SEC_USER_AGENT", "Synthetic test test@example.com")


def test_blank_paths_derive_from_the_root_without_creating_anything(env, tmp_path):
    root = _root(tmp_path)
    _generation_env(env, root)
    settings = load_settings()
    assert settings.sec_corpus_root is None and settings.report_receipt_directory is None
    assert settings.effective_report_receipt_directory == "report-receipts"
    assert settings.derived_sec_corpus_root == root / "sec-corpus"
    assert settings.effective_sec_corpus_root is None  # not created yet
    assert list(root.iterdir()) == []  # load_settings() never writes
    assert settings.ensure_sec_corpus_root(repository_root=REPOSITORY) == root / "sec-corpus"
    assert (root / "sec-corpus").is_dir()


def test_explicit_paths_win(env, tmp_path):
    root = _root(tmp_path)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    _generation_env(env, root)
    env.setenv("STOCK_MATES_SEC_CORPUS_ROOT", str(corpus))
    env.setenv("STOCK_MATES_REPORT_RECEIPT_DIRECTORY", "mine")
    settings = load_settings()
    assert settings.effective_sec_corpus_root == corpus
    assert settings.effective_report_receipt_directory == "mine"
    assert settings.derived_sec_corpus_root is None


def test_off_switch_restores_absent_paths(env, tmp_path):
    root = _root(tmp_path)
    _generation_env(env, root)
    env.setenv("STOCK_MATES_DERIVE_EXTERNAL_PATHS", "false")
    settings = load_settings()
    assert settings.effective_report_receipt_directory is None
    assert settings.ensure_sec_corpus_root(repository_root=REPOSITORY) is None
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("missing", ["STOCK_MATES_OPENAI_API_KEY", "STOCK_MATES_SEC_USER_AGENT"])
def test_receipts_are_not_derived_without_generation_prerequisites(env, caplog, tmp_path, missing):
    root = _root(tmp_path)
    _generation_env(env, root)
    env.delenv(missing)
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        settings = load_settings()
    assert settings.effective_report_receipt_directory is None
    assert any("Report generation stays off" in item and missing in item for item in _config_warnings(caplog))


def test_receipts_need_only_the_keys_the_selected_models_name(env, caplog, tmp_path):
    # #1228: local embeddings with an Anthropic chat model derive without any OpenAI key.
    root = _root(tmp_path)
    _generation_env(env, root)
    env.delenv("STOCK_MATES_OPENAI_API_KEY")
    env.setenv("STOCK_MATES_LLM_MODEL", HAIKU)
    env.setenv("STOCK_MATES_EMBEDDING_MODEL", VOYAGE)
    env.setenv("STOCK_MATES_ANTHROPIC_API_KEY", "synthetic-only")
    assert load_settings().effective_report_receipt_directory == "report-receipts"
    # The chat provider's own key is what is missing when only the OpenAI key is set.
    env.delenv("STOCK_MATES_ANTHROPIC_API_KEY")
    env.setenv("STOCK_MATES_OPENAI_API_KEY", "synthetic-only")
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        settings = load_settings()
    assert settings.effective_report_receipt_directory is None
    assert any("STOCK_MATES_ANTHROPIC_API_KEY" in item for item in _config_warnings(caplog))


def test_receipts_derive_with_the_key_part_unresolved_when_models_are_unset(env, tmp_path):
    # Startup still refuses through require_models; deriving never raises.
    root = _root(tmp_path)
    _generation_env(env, root)
    env.delenv("STOCK_MATES_LLM_MODEL")
    env.delenv("STOCK_MATES_EMBEDDING_MODEL")
    assert load_settings().effective_report_receipt_directory == "report-receipts"


def test_missing_root_derives_nothing(env, caplog, tmp_path):
    _generation_env(env, tmp_path / "deleted-root")
    with caplog.at_level(logging.WARNING, logger="stock_mates.config"):
        settings = load_settings()
    assert settings.effective_report_receipt_directory is None and settings.derived_sec_corpus_root is None
    assert any("STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT" in item for item in _config_warnings(caplog))


def test_directly_built_settings_never_derive(tmp_path):
    root = _root(tmp_path)
    settings = Settings(_env_file=None, external_artifacts_root=root, openai_api_key="synthetic-only",
                        sec_user_agent="Synthetic test test@example.com")
    assert settings.effective_report_receipt_directory is None
    assert settings.derived_sec_corpus_root is None


@pytest.mark.parametrize("update", [
    {"report_receipt_directory": None}, {"sec_corpus_root": None},
    {"external_artifacts_root": Path("/elsewhere")}, {"openai_api_key": None},
    {"derive_external_paths": True}, {"sec_user_agent": "x y@z"}])
def test_copies_that_update_a_derivation_input_drop_derivation(env, tmp_path, update):
    root = _root(tmp_path)
    _generation_env(env, root)
    settings = load_settings()
    copied = settings.model_copy(update=update)
    assert copied.effective_report_receipt_directory is None
    assert copied.derived_sec_corpus_root is None
    unrelated = settings.model_copy(update={"llm_timeout_seconds": 180})
    assert unrelated.effective_report_receipt_directory == "report-receipts"


# --- startup with derived receipts --------------------------------------------------


def test_derived_receipts_start_generation_with_no_selection_yet(env, tmp_path):
    from stock_mates.workbench import lifecycle
    root = _root(tmp_path)
    _generation_env(env, root)
    env.setenv("STOCK_MATES_DATABASE_PATH", str(tmp_path / "app.sqlite3"))
    deps = lifecycle.build_dependencies(load_settings())
    try:
        assert deps.planner_led_runner is not None
        assert deps.planner_led_runner.preparation is not None
        assert deps.planner_receipt_reader.directory == (root / "report-receipts").resolve()
        assert (root / "sec-corpus").is_dir()
        assert not (root / "report-preparation" / "selections").exists() or not any(
            (root / "report-preparation" / "selections").iterdir())
    finally:
        deps.engine.dispose()


def test_derived_receipts_that_cannot_start_keep_generation_off(env, caplog, tmp_path):
    from stock_mates.workbench import lifecycle
    root = _root(tmp_path)
    _generation_env(env, root)
    env.setenv("STOCK_MATES_DATABASE_PATH", str(tmp_path / "app.sqlite3"))
    fault = "root_inside_repository"
    settings = load_settings()
    # A root inside the repository cannot hold receipts; simulate it without writing there.
    env.setattr(lifecycle, "_REPOSITORY_ROOT", root)
    with caplog.at_level(logging.WARNING, logger="stock_mates.workbench.lifecycle"):
        deps = lifecycle.build_dependencies(settings)
    try:
        if fault == "root_inside_repository":
            assert not (root / "report-receipts").exists()  # nothing written inside the repository
        assert deps.planner_led_runner is None and deps.planner_receipt_reader is None
        assert any("Report generation is off" in record.getMessage() for record in caplog.records)
    finally:
        deps.engine.dispose()


def test_explicit_receipts_still_fail_closed(tmp_path):
    from stock_mates.workbench import lifecycle
    root = _root(tmp_path)
    (root / "receipts").mkdir()
    settings = Settings(_env_file=None, external_artifacts_root=root, report_receipt_directory="receipts",
                        sec_corpus_root=None, sec_user_agent="Synthetic test test@example.com",
                        openai_api_key="synthetic-only", database_path=tmp_path / "app.sqlite3", **models())
    with pytest.raises(ValueError, match="^report_preparation_configuration_invalid$"):
        lifecycle.build_dependencies(settings)


def test_derived_corpus_is_never_created_inside_the_repository(env, tmp_path):
    root = _root(tmp_path)
    _generation_env(env, root)
    settings = load_settings()
    # Treat the root's parent as the repository: the derived folder must not be created.
    assert settings.ensure_sec_corpus_root(repository_root=tmp_path) is None
    assert not (root / "sec-corpus").exists()
