from pathlib import Path

import pytest

from stock_mates.sec_corpus import SecCorpusRootError, resolve_sec_corpus_root


def test_unconfigured_sec_corpus_root_is_optional(tmp_path) -> None:
    assert resolve_sec_corpus_root(None, repository_root=tmp_path) is None


def test_sec_corpus_root_resolves_beneath_external_root(tmp_path) -> None:
    repository_root = tmp_path / "repository"
    external_root = tmp_path / "external"
    corpus_root = external_root / "sec-corpus"
    repository_root.mkdir()
    corpus_root.mkdir(parents=True)

    resolved = resolve_sec_corpus_root(
        corpus_root,
        repository_root=repository_root,
        external_artifacts_root=external_root,
    )

    assert resolved == corpus_root.resolve()


@pytest.mark.parametrize(
    ("root_factory", "error_code"),
    (
        (lambda tmp_path, repository_root: Path("relative/corpus"), "relative_path"),
        (lambda tmp_path, repository_root: repository_root / "corpus", "inside_repository"),
        (lambda tmp_path, repository_root: tmp_path / "missing", "not_found"),
    ),
)
def test_sec_corpus_root_rejects_unsafe_locations(tmp_path, root_factory, error_code) -> None:
    repository_root = tmp_path / "repository"
    repository_root.mkdir()
    candidate = root_factory(tmp_path, repository_root)
    if error_code == "inside_repository":
        candidate.mkdir()

    with pytest.raises(SecCorpusRootError) as error:
        resolve_sec_corpus_root(candidate, repository_root=repository_root)

    assert error.value.code == error_code
    assert str(candidate) not in str(error.value)


def test_sec_corpus_root_rejects_file(tmp_path) -> None:
    repository_root = tmp_path / "repository"
    corpus_file = tmp_path / "corpus.txt"
    repository_root.mkdir()
    corpus_file.write_text("not a directory", encoding="utf-8")

    with pytest.raises(SecCorpusRootError) as error:
        resolve_sec_corpus_root(corpus_file, repository_root=repository_root)

    assert error.value.code == "not_directory"


def test_sec_corpus_root_must_be_beneath_configured_external_root(tmp_path) -> None:
    repository_root = tmp_path / "repository"
    external_root = tmp_path / "external"
    corpus_root = tmp_path / "other" / "sec-corpus"
    repository_root.mkdir()
    external_root.mkdir()
    corpus_root.mkdir(parents=True)

    with pytest.raises(SecCorpusRootError) as error:
        resolve_sec_corpus_root(
            corpus_root,
            repository_root=repository_root,
            external_artifacts_root=external_root,
        )

    assert error.value.code == "outside_external_root"
