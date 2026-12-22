import subprocess
from pathlib import Path

import stock_mates.config as config_module
from stock_mates.config import Settings, load_settings


CONFIG_ENV_KEYS = (
    "STOCK_MATES_REPORT_RECEIPT_DIRECTORY",
    "STOCK_MATES_LOG_LEVEL",
    "STOCK_MATES_REPORT_LANGUAGE",
    "STOCK_MATES_DATABASE_PATH",
    "STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT",
    "STOCK_MATES_SEC_CORPUS_ROOT",
    "STOCK_MATES_DENSE_PRODUCT_CATALOG",
    "STOCK_MATES_PROVIDER_TIMEOUT_SECONDS",
    "STOCK_MATES_PROVIDER_MAX_RETRIES",
    "STOCK_MATES_BLS_MACRO_REPORT_ENABLED",
    "STOCK_MATES_TREASURY_RATES_REPORT_ENABLED",
    "STOCK_MATES_YFINANCE_ENABLED",
    "STOCK_MATES_LLM_TIMEOUT_SECONDS",
    "STOCK_MATES_PAID_CHECK_WORKERS",
    "STOCK_MATES_LLM_MODEL",
    "STOCK_MATES_EMBEDDING_MODEL",
    "STOCK_MATES_OPENAI_API_KEY",
    "STOCK_MATES_ANTHROPIC_API_KEY",
    "STOCK_MATES_SEC_USER_AGENT",
    "STOCK_MATES_DERIVE_EXTERNAL_PATHS",
    "STOCK_MATES_REPORT_SECTION_CONTRACT",
    "STOCK_MATES_EXTERNAL_ARTIFACTS_BUDGET_GIB",
)


def clear_config_env(monkeypatch) -> None:
    for key in CONFIG_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _git(repository: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _repository_with_detached_worktree(tmp_path: Path) -> tuple[Path, Path]:
    repository = tmp_path / "repository"
    worktree = tmp_path / "detached"
    repository.mkdir()
    _git(repository, "init")
    (repository / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    _git(repository, "add", "tracked.txt")
    _git(
        repository,
        "-c",
        "user.name=Stock Mates Tests",
        "-c",
        "user.email=tests@example.invalid",
        "commit",
        "-m",
        "baseline",
    )
    _git(repository, "worktree", "add", "--detach", str(worktree), "HEAD")
    return repository, worktree


def test_local_env_discovery_uses_primary_checkout_for_detached_worktree(
    tmp_path,
) -> None:
    repository, worktree = _repository_with_detached_worktree(tmp_path)
    env_file = repository / ".env"
    env_file.write_text("STOCK_MATES_LOG_LEVEL=SHARED\n", encoding="utf-8")
    (worktree / ".env").write_text(
        "STOCK_MATES_APP_NAME=Wrong worktree config\n", encoding="utf-8"
    )

    assert config_module.discover_local_env_file(cwd=repository) == env_file.resolve()
    assert config_module.discover_local_env_file(cwd=worktree) == env_file.resolve()


def test_load_settings_uses_discovered_env_with_process_precedence(
    monkeypatch, tmp_path,
) -> None:
    repository, worktree = _repository_with_detached_worktree(tmp_path)
    (repository / ".env").write_text(
        "STOCK_MATES_LOG_LEVEL=SHARED\n"
        "STOCK_MATES_OPENAI_API_KEY=file-secret\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(worktree)
    clear_config_env(monkeypatch)

    settings = load_settings()

    assert settings.log_level == "SHARED"
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "file-secret"

    monkeypatch.setenv("STOCK_MATES_LOG_LEVEL", "PROCESS")
    assert load_settings().log_level == "PROCESS"


def test_default_settings_does_not_load_cwd_env(monkeypatch, tmp_path) -> None:
    clear_config_env(monkeypatch)
    (tmp_path / ".env").write_text(
        "STOCK_MATES_LOG_LEVEL=IMPLICIT\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    assert Settings().log_level == "INFO"


def test_local_env_discovery_fails_closed_when_git_is_unavailable(
    monkeypatch, tmp_path,
) -> None:
    monkeypatch.setattr(
        config_module.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError()),
    )

    assert config_module.discover_local_env_file(cwd=tmp_path) is None


def test_explicit_env_file_behavior_is_preserved(monkeypatch, tmp_path) -> None:
    clear_config_env(monkeypatch)
    env_file = tmp_path / "explicit.env"
    env_file.write_text("STOCK_MATES_LOG_LEVEL=EXPLICIT\n", encoding="utf-8")

    assert Settings(_env_file=env_file).log_level == "EXPLICIT"


def test_config_defaults_load(monkeypatch) -> None:
    clear_config_env(monkeypatch)

    settings = Settings(_env_file=None)

    assert "environment" not in Settings.model_fields
    assert settings.log_level == "INFO"
    assert settings.report_language == "en"
    assert settings.database_path.as_posix() == "data/stock_mates.sqlite3"
    assert settings.external_artifacts_root is None
    assert settings.sec_corpus_root is None
    assert settings.provider_timeout_seconds == 10.0
    assert settings.provider_max_retries == 3
    assert settings.bls_macro_report_enabled is True
    assert settings.treasury_rates_report_enabled is True
    assert settings.yfinance_enabled is False
    assert not {"llm_provider", "research_planner", "gemini_api_key", "deepseek_api_key",
                "qwen_api_key", "ollama_base_url"} & set(Settings.model_fields)  # retired (#1185)
    assert settings.llm_timeout_seconds == 60.0
    assert settings.openai_api_key is None


def test_config_reads_bls_macro_report_kill_switch(monkeypatch) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("STOCK_MATES_BLS_MACRO_REPORT_ENABLED", "false")

    assert Settings(_env_file=None).bls_macro_report_enabled is False


def test_config_reads_treasury_rates_report_kill_switch(monkeypatch) -> None:
    monkeypatch.setenv("STOCK_MATES_TREASURY_RATES_REPORT_ENABLED", "false")

    assert Settings(_env_file=None).treasury_rates_report_enabled is False


def test_config_reads_database_path(monkeypatch, tmp_path) -> None:
    clear_config_env(monkeypatch)
    database_path = tmp_path / "stock-mates.sqlite3"
    monkeypatch.setenv("STOCK_MATES_DATABASE_PATH", str(database_path))

    settings = Settings(_env_file=None)

    assert settings.database_path == database_path


def test_config_reads_external_sec_corpus_paths(monkeypatch, tmp_path) -> None:
    clear_config_env(monkeypatch)
    external_root = tmp_path / "external"
    corpus_root = external_root / "sec-corpus"
    monkeypatch.setenv("STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT", str(external_root))
    monkeypatch.setenv("STOCK_MATES_SEC_CORPUS_ROOT", str(corpus_root))

    settings = Settings(_env_file=None)

    assert settings.external_artifacts_root == external_root
    assert settings.sec_corpus_root == corpus_root


def test_config_blank_external_sec_corpus_paths_normalize_to_none(monkeypatch) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT", " ")
    monkeypatch.setenv("STOCK_MATES_SEC_CORPUS_ROOT", "")

    settings = Settings(_env_file=None)

    assert settings.external_artifacts_root is None
    assert settings.sec_corpus_root is None


def test_config_blank_optional_secret_values_normalize_to_none(monkeypatch) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("STOCK_MATES_OPENAI_API_KEY", "   ")
    monkeypatch.setenv("STOCK_MATES_ANTHROPIC_API_KEY", " ")

    settings = Settings(_env_file=None)

    assert settings.openai_api_key is None
    assert settings.anthropic_api_key is None


def test_config_secret_values_are_redacted(monkeypatch) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("STOCK_MATES_OPENAI_API_KEY", "sk-test-secret")
    monkeypatch.setenv("STOCK_MATES_ANTHROPIC_API_KEY", "anthropic-secret")

    settings = Settings(_env_file=None)

    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "sk-test-secret"
    assert "sk-test-secret" not in repr(settings)
    assert "anthropic-secret" not in repr(settings)
    assert "sk-test-secret" not in str(settings.model_dump())
    assert "anthropic-secret" not in str(settings.model_dump())
    assert "sk-test-secret" not in str(settings.model_dump(mode="json"))
    assert "anthropic-secret" not in str(settings.model_dump(mode="json"))


def test_config_reads_phase_1_optional_settings(monkeypatch) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("STOCK_MATES_REPORT_LANGUAGE", "zh")
    monkeypatch.setenv("STOCK_MATES_PROVIDER_TIMEOUT_SECONDS", "15.5")
    monkeypatch.setenv("STOCK_MATES_PROVIDER_MAX_RETRIES", "4")
    monkeypatch.setenv("STOCK_MATES_YFINANCE_ENABLED", "true")
    monkeypatch.setenv("STOCK_MATES_LLM_TIMEOUT_SECONDS", "45.5")
    monkeypatch.setenv("STOCK_MATES_SEC_USER_AGENT", "Stock Mates dev@example.com")

    settings = Settings(_env_file=None)

    assert settings.report_language == "zh"
    assert settings.provider_timeout_seconds == 15.5
    assert settings.provider_max_retries == 4
    assert settings.yfinance_enabled is True
    assert settings.llm_timeout_seconds == 45.5
    assert settings.sec_user_agent == "Stock Mates dev@example.com"
    assert isinstance(settings.database_path, Path)


def test_env_example_documents_external_sec_corpus_paths() -> None:
    env_example = Path(".env.example").read_text(encoding="utf-8")

    assert "STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT=" in env_example
    assert "STOCK_MATES_SEC_CORPUS_ROOT=" in env_example
