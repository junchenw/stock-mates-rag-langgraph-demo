from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys

import lancedb  # Import before pytest-socket; LanceDB uses a local asyncio socketpair.
import pytest

from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from stock_mates import lancedb_migration_command as command
from stock_mates.retrieval import artifact_publication
from stock_mates.retrieval.dense_index import DenseIndexManifestV1
from stock_mates.retrieval.dense_materialization import (
    load_source, rendered_digests, sha256_file, source_state,
)
from stock_mates.retrieval.lancedb_contracts import LanceDBIndexManifestV2
from stock_mates.retrieval.lancedb_index import load_lancedb_index
from stock_mates.retrieval.lancedb_migration import (
    LanceDBMigrationLimitsV1, LanceDBMigrationSpecV1, convert, preflight,
    source_artifact_state, verify_migration,
)
from tests.test_dense_retrieval import product_fixture, vector


@pytest.fixture
def prepared(tmp_path):
    def signed_vectors(inputs, identities):
        values = vector()
        values[1] = -0.0
        return [values[:] for _ in inputs]

    session, _, _, root, source, _, rendered_digests = product_fixture(
        tmp_path, document_vectors=signed_vectors,
    )
    session.close()
    database = tmp_path / "research.sqlite3"
    spec = LanceDBMigrationSpecV1(
        operation_id="synthetic-lancedb-01",
        candidate_head="a" * 40,
        database_sha256=source_state(database),
        source_index_digest=DenseIndexManifestV1.model_validate_json(
            (source / "manifest.json").read_bytes(),
        ).index_digest,
        source_manifest_sha256=sha256_file(source / "manifest.json"),
        source_matrix_sha256=sha256_file(source / "vectors.npy"),
        inventory=root,
        limits=LanceDBMigrationLimitsV1(
            max_elapsed_seconds=600, max_memory_bytes=2**32, max_storage_bytes=2**32,
        ),
    )
    rendered = load_source(database, spec)
    assert set(rendered_digests) == set(rendered)
    destination = tmp_path / "operations" / spec.operation_id
    destination.parent.mkdir()
    return spec, rendered, source, destination, database


def run_conversion(prepared):
    spec, rendered, source, destination, database = prepared
    ready = preflight(spec, rendered, source, destination, available_memory_bytes=2**40)
    unchanged = lambda: source_state(database) == spec.database_sha256 or (_ for _ in ()).throw(
        ValueError("source changed")
    )
    result = convert(
        spec, rendered, source, destination,
        expected_preflight_digest=ready["preflight_digest"],
        available_memory_bytes=2**40, verify_source=unchanged,
    )
    return ready, result


def test_migrates_without_historical_receipts_and_verifies_through_loader(prepared):
    spec, rendered, source, destination, database = prepared
    before = source_artifact_state(source)
    assert before["receipt_count"] == 0 and before["receipts_digest"] is None
    _, result = run_conversion(prepared)
    assert (destination / "manifest.json").is_file()
    assert not list(destination.glob("*.partial"))
    native = load_lancedb_index(
        destination, expected_digest=result["index_digest"],
        inventory=spec.inventory,
        rendered_digests=rendered_digests(rendered),
    )
    assert type(native.manifest) is LanceDBIndexManifestV2
    verified = verify_migration(
        spec, rendered, source, destination,
        expected_index_digest=result["index_digest"],
        expected_result_digest=result["result_digest"],
        verify_source=lambda: None,
    )
    assert verified == result
    assert result["provider_calls"] == result["embedding_calls"] == 0
    assert source_artifact_state(source) == before


def test_optional_receipts_are_fingerprinted_but_not_required(prepared):
    spec, rendered, source, destination, _ = prepared
    (source / "call-000001.receipt.json").write_text('{"retained":true}', encoding="utf-8")
    ready = preflight(spec, rendered, source, destination, available_memory_bytes=2**40)
    assert ready["source_receipt_count"] == 1
    assert len(ready["source_receipts_digest"]) == 64


def test_changed_optional_receipt_invalidates_independent_verification(prepared):
    spec, rendered, source, destination, _ = prepared
    receipt = source / "call-000001.receipt.json"
    receipt.write_text('{"retained":true}', encoding="utf-8")
    _, result = run_conversion(prepared)
    receipt.write_text('{"retained":false}', encoding="utf-8")
    with pytest.raises(ValueError, match="proof_invalid"):
        verify_migration(
            spec, rendered, source, destination,
            expected_index_digest=result["index_digest"],
            expected_result_digest=result["result_digest"],
            verify_source=lambda: None,
        )


def test_fresh_process_verification_uses_published_artifact(prepared):
    spec, _, source, destination, database = prepared
    _, result = run_conversion(prepared)
    script = """
import os, sys
from pathlib import Path
from stock_mates.retrieval.dense_materialization import load_source, source_state
from stock_mates.retrieval.lancedb_migration import LanceDBMigrationSpecV1, verify_migration
spec = LanceDBMigrationSpecV1.model_validate_json(sys.argv[1])
database, source, destination = map(Path, sys.argv[2:5])
rendered = load_source(database, spec)
verify_migration(spec, rendered, source, destination,
    expected_index_digest=sys.argv[5], expected_result_digest=sys.argv[6],
    verify_source=lambda: source_state(database) == spec.database_sha256 or (_ for _ in ()).throw(ValueError()))
# Verification passed. Leave without interpreter finalization: LanceDB/Arrow native threads
# can still hold a GIL state at shutdown and abort the process (PyGILState_Release, signal 6).
# A failure raises above and exits non-zero as before.
sys.stdout.flush(); sys.stderr.flush(); os._exit(0)
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    completed = subprocess.run(
        [sys.executable, "-B", "-s", "-c", script, spec.model_dump_json(),
         str(database), str(source), str(destination), result["index_digest"], result["result_digest"]],
        cwd=Path(__file__).resolve().parents[1], env=environment,
        capture_output=True, text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_repeated_import_reproduces_logical_content_digest(prepared):
    spec, rendered, source, destination, database = prepared
    _, first = run_conversion(prepared)
    second_spec = spec.model_copy(update={"operation_id": "synthetic-lancedb-02"})
    second_destination = destination.parent / second_spec.operation_id
    ready = preflight(
        second_spec, rendered, source, second_destination,
        available_memory_bytes=2**40,
    )
    second = convert(
        second_spec, rendered, source, second_destination,
        expected_preflight_digest=ready["preflight_digest"],
        available_memory_bytes=2**40,
        verify_source=lambda: source_state(database) == spec.database_sha256
            or (_ for _ in ()).throw(ValueError("source changed")),
    )
    assert second["content_digest"] == first["content_digest"]


def test_manifest_link_is_commit_point_even_if_temporary_cleanup_fails(prepared, monkeypatch):
    spec, rendered, source, destination, _ = prepared
    original = Path.unlink

    def fail_partial_cleanup(path, *args, **kwargs):
        if path.name == "manifest.json.partial":
            raise OSError("synthetic cleanup failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_partial_cleanup)
    _, result = run_conversion(prepared)
    assert (destination / "manifest.json").is_file()
    assert (destination / "manifest.json.partial").is_file()
    assert load_lancedb_index(
        destination, expected_digest=result["index_digest"], inventory=spec.inventory,
        rendered_digests=rendered_digests(rendered),
    )


def test_interrupted_manifest_publication_never_appears_complete(prepared, monkeypatch):
    _, _, _, destination, _ = prepared
    original = artifact_publication.os.link

    def interrupt_manifest(source, target):
        if Path(target).name == "manifest.json":
            raise OSError("stop")
        return original(source, target)

    monkeypatch.setattr(artifact_publication.os, "link", interrupt_manifest)
    with pytest.raises(OSError):
        run_conversion(prepared)
    assert not (destination / "manifest.json").exists()
    assert (destination / "result.json").exists()


@pytest.mark.parametrize("damage", ["manifest", "matrix", "inventory", "destination"])
def test_preflight_rejects_invalid_source_or_destination(prepared, damage):
    spec, rendered, source, destination, _ = prepared
    if damage == "manifest":
        spec = spec.model_copy(update={"source_manifest_sha256": "0" * 64})
    elif damage == "matrix":
        spec = spec.model_copy(update={"source_matrix_sha256": "0" * 64})
    elif damage == "inventory":
        rendered.pop(next(iter(rendered)))
    else:
        destination.mkdir()
    with pytest.raises((ValueError, KeyError)):
        preflight(spec, rendered, source, destination, available_memory_bytes=2**40)


def test_cli_preflight_convert_and_verify_without_provider(prepared, monkeypatch, capsys):
    spec, _, source, destination, database = prepared
    external = database.parent
    spec_path = external / "migration-spec.json"
    spec_path.write_bytes(spec.model_dump_json().encode())
    settings = SimpleNamespace(external_artifacts_root=external)
    from stock_mates import config
    monkeypatch.setattr(config, "load_settings", lambda: settings)
    monkeypatch.setattr(command, "candidate_identity", lambda *_: None)
    monkeypatch.setattr(command, "available_memory_bytes", lambda: 2**40)
    args = ["--spec", spec_path.name, "--expected-spec-sha256", sha256_file(spec_path),
            "--database", database.name, "--source-index", source.name,
            "--destination", destination.relative_to(external).as_posix()]
    assert command.main(["preflight", *args]) == 0
    ready = json.loads(capsys.readouterr().out)
    assert not destination.exists()
    assert command.main(["convert", *args, "--live", "--expected-preflight-digest", ready["preflight_digest"]]) == 0
    result = json.loads(capsys.readouterr().out)
    assert command.main(["verify", *args, "--expected-index-digest", result["index_digest"],
                         "--expected-result-digest", result["result_digest"]]) == 0
    assert json.loads(capsys.readouterr().out) == result


def test_help_and_import_are_passive(monkeypatch, capsys):
    from stock_mates import config
    monkeypatch.setattr(config, "load_settings", lambda: pytest.fail("help loaded settings"))
    with pytest.raises(SystemExit) as stopped:
        command.main(["--help"])
    assert stopped.value.code == 0
    assert "convert" in capsys.readouterr().out

    script = """
import sys
import stock_mates.lancedb_migration_command
assert 'lancedb' not in sys.modules
assert 'numpy' not in sys.modules
assert 'openai' not in sys.modules
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    completed = subprocess.run(
        [sys.executable, "-B", "-s", "-c", script],
        cwd=Path(__file__).resolve().parents[1], env=environment,
        capture_output=True, text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_migrated_index_is_a_zero_call_reuse_source(prepared, tmp_path):
    from stock_mates.retrieval import dense_incremental
    from stock_mates.retrieval.dense_contracts import EmbeddingPricingV1, vector_bytes
    from stock_mates.retrieval.dense_materialization import MaterializationLimitsV1
    spec, rendered, _source, destination, database = prepared
    _, result = run_conversion(prepared)
    incremental_spec = dense_incremental.IncrementalDenseSpecV1(
        operation_id="synthetic-incremental-01", candidate_head="a" * 40,
        database_sha256=spec.database_sha256, inventory=spec.inventory, pricing=OPENAI_PRICING,
        limits=MaterializationLimitsV1(
            max_calls=10, max_input_tokens=10**6, max_cost_micro_usd=10**6, max_elapsed_seconds=600,
            max_memory_bytes=2**34, max_storage_bytes=2**34, requests_per_minute=10,
            tokens_per_minute=10**6, minimum_dispatch_interval_seconds=1))
    parent = tmp_path / "dense"
    parent.mkdir()
    prior = dense_incremental.load_prior_vectors(destination, expected_index_digest=result["index_digest"])
    ready = dense_incremental.preflight(incremental_spec, rendered, parent, prior=prior,
                                        available_memory_bytes=2**40)
    assert ready["call_ceiling"] == 0 and ready["missing_chunk_ids"] == []
    reused = dense_incremental.prepare_incremental(
        incremental_spec, rendered, parent, expected_preflight_digest=ready["preflight_digest"],
        available_memory_bytes=2**40, adapter_factory=lambda: pytest.fail("provider constructed"),
        verify_source=lambda: None, reuse_from=destination,
        expected_reuse_index_digest=result["index_digest"])
    # An unbound migrated index is copied once into the managed parent.
    assert (reused["embedded_vectors"], reused["accounting"]["intents"]) == (0, 0)
    assert reused["storage"]["copied_vector_bytes"] == len(rendered) * 1536 * 4
    copied = lancedb.connect(reused["directory"]).open_table("vectors").to_arrow().to_pylist()
    assert {r["chunk_id"]: vector_bytes(tuple(r["vector"])) for r in copied} == {
        k: vector_bytes(v[3]) for k, v in prior.rows.items()}
