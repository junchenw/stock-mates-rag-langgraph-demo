from __future__ import annotations

import importlib
from pathlib import Path

import pytest


def _resolver():
    module = importlib.import_module("stock_mates.external_artifacts")
    return module.resolve_external_artifact


def test_resolves_exact_root_relative_file(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    artifact = external_root / "evaluation" / "development.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("synthetic\n", encoding="utf-8")

    resolved = _resolver()(
        external_root,
        Path("evaluation/development.json"),
        repository_root=repository,
        expected_kind="file",
    )

    assert resolved == artifact.resolve()


def test_resolves_exact_root_relative_directory(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    artifact = external_root / "sec-corpus"
    artifact.mkdir(parents=True)

    resolved = _resolver()(
        external_root,
        Path("sec-corpus"),
        repository_root=repository,
        expected_kind="directory",
    )

    assert resolved == artifact.resolve()


@pytest.mark.parametrize("relative_path", [Path(), Path("..") / "outside.json"])
def test_rejects_noncanonical_relative_paths(
    tmp_path: Path, relative_path: Path,
) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    external_root.mkdir()
    (tmp_path / "outside.json").write_text("synthetic\n", encoding="utf-8")

    with pytest.raises(ValueError, match="relative"):
        _resolver()(
            external_root,
            relative_path,
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_absolute_artifact_path(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    external_root.mkdir()
    artifact = tmp_path / "outside.json"
    artifact.write_text("synthetic\n", encoding="utf-8")

    with pytest.raises(ValueError, match="relative"):
        _resolver()(
            external_root,
            artifact,
            repository_root=repository,
            expected_kind="file",
        )


@pytest.mark.skipif(
    not Path("C:artifact.json").drive,
    reason="drive-relative paths are Windows-only",
)
def test_rejects_drive_relative_artifact_path(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    external_root.mkdir()

    with pytest.raises(ValueError, match="relative"):
        _resolver()(
            external_root,
            Path("C:artifact.json"),
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_relative_external_root(monkeypatch, tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    artifact = tmp_path / "external" / "artifact.json"
    artifact.parent.mkdir()
    artifact.write_text("synthetic\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match="absolute"):
        _resolver()(
            Path("external"),
            Path("artifact.json"),
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_unconfigured_external_root(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()

    with pytest.raises(ValueError, match="not configured"):
        _resolver()(
            None,
            Path("artifact.json"),
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_missing_external_root(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()

    with pytest.raises(ValueError, match="unavailable"):
        _resolver()(
            tmp_path / "missing",
            Path("artifact.json"),
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_external_root_inside_repository(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    external_root = repository / "external"
    external_root.mkdir(parents=True)
    (external_root / "artifact.json").write_text("synthetic\n", encoding="utf-8")

    with pytest.raises(ValueError, match="outside"):
        _resolver()(
            external_root,
            Path("artifact.json"),
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_symlinked_artifact_component(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    external_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "artifact.json").write_text("synthetic\n", encoding="utf-8")
    linked = external_root / "linked"
    try:
        linked.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")

    with pytest.raises(ValueError, match="symlink"):
        _resolver()(
            external_root,
            Path("linked/artifact.json"),
            repository_root=repository,
            expected_kind="file",
        )


def test_rejects_wrong_artifact_shape(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    artifact = external_root / "artifact.json"
    artifact.parent.mkdir()
    artifact.write_text("synthetic\n", encoding="utf-8")

    with pytest.raises(ValueError, match="directory"):
        _resolver()(
            external_root,
            Path("artifact.json"),
            repository_root=repository,
            expected_kind="directory",
        )


def test_rejects_unknown_artifact_shape(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    external_root.mkdir()
    artifact = external_root / "artifact.json"
    artifact.write_text("synthetic\n", encoding="utf-8")

    with pytest.raises(ValueError, match="kind"):
        _resolver()(
            external_root,
            Path("artifact.json"),
            repository_root=repository,
            expected_kind="socket",
        )


def test_filename_does_not_determine_access_class(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    external_root = tmp_path / "external"
    artifact = external_root / "qualification" / "holdout.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("synthetic\n", encoding="utf-8")

    resolved = _resolver()(
        external_root,
        Path("qualification/holdout.json"),
        repository_root=repository,
        expected_kind="file",
    )

    assert resolved == artifact.resolve()
