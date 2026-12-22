from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import lancedb  # Import before pytest-socket; LanceDB uses a local asyncio socketpair.
import httpx
import pytest
from pydantic import SecretStr

from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from tests.model_selection import openai_adapter
from stock_mates import dense_index_command as command
from stock_mates.llm.embeddings import OpenAIEmbeddingAdapter
from stock_mates.research.bindings import build_resolved_corpus_binding_v1
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.retrieval import dense_incremental as incremental
from stock_mates.retrieval import dense_retention as retention
from stock_mates.retrieval.artifact_publication import json_bytes
from stock_mates.retrieval.dense_contracts import EmbeddingPricingV1, vector_bytes
from stock_mates.retrieval.dense_materialization import (
    MaterializationLimitsV1, load_source, rendered_digests, source_state,
)
from stock_mates.retrieval.lancedb_index import load_lancedb_index
from stock_mates.sec_lexical_v3_materialization import tree_bytes
from stock_mates.sec_lexical_v3_retention import LOG_NAME, RetentionError
from tests.test_dense_retrieval import product_fixture
from tests.test_sec_lexical_v3_materialization import _settings

CONTENT = "<html><body>" + "".join(
    f"<h1>Item {k}. Section {k}</h1><p>Paragraph {k} discusses topic number {k} in detail. "
    + ("More words here. " * 40) + "</p>" for k in range(1, 41)) + "</body></html>"
T0 = datetime(2026, 11, 4, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.waits = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        assert 0 < seconds <= 60
        self.waits.append(seconds)
        self.now += seconds


def text_vector(text):
    axis = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16) % 1536
    return [float(i == axis) for i in range(1536)]


class Embedder:
    """Fake provider through the real adapter; counts every request and input."""

    def __init__(self, fail_on_call=None):
        self.requests = []
        self.fail_on_call = fail_on_call

    def __call__(self):
        def respond(request):
            data = json.loads(request.content)
            self.requests.append(data["input"])
            if self.fail_on_call == len(self.requests):
                return httpx.Response(500, json={"error": {"message": "synthetic"}})
            return httpx.Response(200, json={
                "object": "list", "model": "text-embedding-3-small",
                "data": [dict(object="embedding", index=i, embedding=text_vector(text))
                         for i, text in enumerate(data["input"])],
                "usage": {"prompt_tokens": sum(len(s.encode("utf-8")) for s in data["input"]),
                          "total_tokens": 1},
            })
        return openai_adapter(SimpleNamespace(openai_api_key=SecretStr("synthetic-key")),
                                      transport=httpx.MockTransport(respond))

    @property
    def inputs(self):
        return [text for batch in self.requests for text in batch]


def no_provider():
    pytest.fail("provider constructed")


def make_spec(root, database_sha256, operation_id="synthetic-incremental-01"):
    return incremental.IncrementalDenseSpecV1(
        operation_id=operation_id, candidate_head="a" * 40, database_sha256=database_sha256,
        inventory=root, pricing=OPENAI_PRICING,
        limits=MaterializationLimitsV1(
            max_calls=100, max_input_tokens=1_000_000, max_cost_micro_usd=1_000_000,
            max_elapsed_seconds=12000, max_memory_bytes=2**34, max_storage_bytes=2**34,
            requests_per_minute=100, tokens_per_minute=1_000_000, minimum_dispatch_interval_seconds=1,
        ),
    )


def variant(root, *, build_id=None, keep=None):
    """A re-resolved root: another build identity and/or a subset of candidates."""
    values = root.model_dump(mode="python")
    values.pop("binding_digest")
    if build_id is not None:
        values.update(build_id=build_id, build_digest=hashlib.sha256(build_id.encode()).hexdigest())
    if keep is not None:
        values["candidates"] = tuple(c for c in root.candidates if c.chunk_id in keep)
        snapshots = {c.snapshot_id for c in values["candidates"]}
        values["documents"] = tuple(d for d in root.documents if d.snapshot_id in snapshots)
    return build_resolved_corpus_binding_v1(**values)


@pytest.fixture
def env(tmp_path):
    session, _, _, root, _, _, _ = product_fixture(tmp_path, filing_content=CONTENT)
    session.close()
    database = tmp_path / "research.sqlite3"
    spec = make_spec(root, source_state(database))
    rendered = load_source(database, spec)
    parent = tmp_path / "dense"
    parent.mkdir()
    return SimpleNamespace(tmp=tmp_path, root=root, spec=spec, rendered=rendered, parent=parent,
                           database=database)


def prepare(spec, rendered, parent, *, embedder=None, prior=None, minute=0, **kwargs):
    loaded = None
    if prior is not None:
        loaded = incremental.load_prior_vectors(prior[0], expected_index_digest=prior[1])
    ready = incremental.preflight(spec, rendered, parent, prior=loaded, available_memory_bytes=2**40)
    clock = Clock()
    return incremental.prepare_incremental(
        spec, rendered, parent, expected_preflight_digest=ready["preflight_digest"],
        available_memory_bytes=2**40, adapter_factory=embedder or no_provider,
        verify_source=lambda: None,
        reuse_from=prior[0] if prior else None, expected_reuse_index_digest=prior[1] if prior else None,
        clock=clock.monotonic, sleep=clock.sleep, now=lambda: T0 + timedelta(minutes=minute), **kwargs)


def subset(rendered, root):
    return {c.chunk_id: rendered[c.chunk_id] for c in root.candidates}


def tree_digest(path):
    entries = []
    for current, _dirs, files in sorted(os.walk(path)):
        for name in sorted(files):
            file = Path(current, name)
            if ".locks" not in file.parts:
                entries.append((str(file.relative_to(path)), hashlib.sha256(file.read_bytes()).hexdigest()))
    return entries


def table_bytes(directory):
    rows = lancedb.connect(directory).open_table("vectors").to_arrow().to_pylist()
    return {r["chunk_id"]: vector_bytes(tuple(r["vector"])) for r in rows}


def index_directories(parent):
    return sorted(p.name for p in parent.iterdir() if incremental._DIGEST.fullmatch(p.name))


def test_cold_start_embeds_everything_then_identical_inventory_reuses_directly(env):
    embedder = Embedder()
    first = prepare(env.spec, env.rendered, env.parent, embedder=embedder)
    assert first["status"] == "created" and first["coverage"] == 40
    assert first["embedded_vectors"] == 40 and first["reused_vectors"] == 0
    assert [len(batch) for batch in embedder.requests] == [32, 8]
    assert first["accounting"]["observed"]["calls"] == 2
    assert first["accounting"]["observed"]["input_tokens"] == sum(
        len(t.encode("utf-8")) for t in embedder.inputs)
    storage = first["storage"]
    assert storage["copied_vector_bytes"] == 0 and storage["embedded_vector_bytes"] == 40 * 1536 * 4
    assert storage["parent_bytes_after"] > storage["parent_bytes_before"] == 0
    assert storage["index_bytes_written"] > 0 and storage["temporary_bytes_at_publish"] > 0

    before = tree_digest(env.parent)
    again = prepare(env.spec.model_copy(update={"operation_id": "synthetic-incremental-02"}),
                    env.rendered, env.parent)
    assert again["status"] == "reused" and again["index_digest"] == first["index_digest"]
    assert again["storage"]["index_bytes_written"] == 0 and again["embedded_vectors"] == 0
    assert tree_digest(env.parent) == before


def test_changed_build_with_unchanged_chunks_copies_exact_vectors_without_calls(env):
    first = prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    root = variant(env.root, build_id="synthetic-build-2")
    spec = make_spec(root, env.spec.database_sha256, "synthetic-incremental-02")
    second = prepare(spec, env.rendered, env.parent, prior=(Path(first["directory"]), first["index_digest"]),
                     minute=1)
    assert second["status"] == "created" and second["index_digest"] != first["index_digest"]
    assert second["embedded_vectors"] == 0 and second["reused_vectors"] == 40
    assert second["accounting"]["intents"] == 0
    assert second["storage"]["copied_vector_bytes"] == 40 * 1536 * 4
    assert table_bytes(Path(first["directory"])) == table_bytes(Path(second["directory"]))
    load_lancedb_index(Path(second["directory"]), expected_digest=second["index_digest"], inventory=root,
                       rendered_digests=rendered_digests(env.rendered))


def test_only_new_or_changed_chunks_are_embedded(env):
    ids = sorted(env.rendered)
    smaller = variant(env.root, keep=set(ids[1:]))
    first = prepare(make_spec(smaller, env.spec.database_sha256), subset(env.rendered, smaller), env.parent,
                    embedder=Embedder())
    assert first["embedded_vectors"] == 39
    rendered = dict(env.rendered)
    rendered[ids[-1]] = rendered[ids[-1]] + " Revised."
    root = variant(env.root, build_id="synthetic-build-2")
    embedder = Embedder()
    second = prepare(make_spec(root, env.spec.database_sha256, "synthetic-incremental-02"), rendered,
                     env.parent, embedder=embedder,
                     prior=(Path(first["directory"]), first["index_digest"]), minute=1)
    assert sorted(embedder.inputs) == sorted([rendered[ids[0]], rendered[ids[-1]]])
    assert (second["embedded_vectors"], second["reused_vectors"]) == (2, 38)
    old, new = table_bytes(Path(first["directory"])), table_bytes(Path(second["directory"]))
    assert all(new[key] == old[key] for key in ids[1:-1])


def test_same_inventory_with_different_rendered_inputs_fails_closed(env):
    prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    rendered = dict(env.rendered)
    key = next(iter(rendered))
    rendered[key] += " Revised."
    with pytest.raises(ValueError, match="dense_binding_invalid"):
        prepare(env.spec, rendered, env.parent)


@pytest.mark.parametrize("tamper", ["profile", "manifest_entry", "vector_file", "digest"])
def test_incompatible_or_tampered_prior_fails_closed_without_writes(env, tamper):
    first = prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    directory = Path(first["directory"])
    expected = first["index_digest"]
    manifest = directory / "manifest.json"
    payload = json.loads(manifest.read_bytes())
    if tamper == "profile":
        payload["profile"]["dimensions"] = 3072
        manifest.write_text(json.dumps(payload))
    elif tamper == "manifest_entry":
        payload["entries"][0]["rendered_input_digest"] = "0" * 64
        manifest.write_text(json.dumps(payload))
    elif tamper == "vector_file":
        data = next((directory / "vectors.lance" / "data").iterdir())
        raw = bytearray(data.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        data.write_bytes(bytes(raw))
    else:
        expected = "0" * 64
    root = variant(env.root, build_id="synthetic-build-2")
    spec = make_spec(root, env.spec.database_sha256, "synthetic-incremental-02")
    before = tree_digest(env.parent)
    with pytest.raises(ValueError, match="^dense_reuse_"):
        prepare(spec, env.rendered, env.parent, prior=(directory, expected))
    assert tree_digest(env.parent) == before
    if tamper == "profile":
        with pytest.raises(ValueError, match="dense_reuse_profile_incompatible"):
            incremental.load_prior_vectors(directory, expected_index_digest=expected)


def test_provider_failure_keeps_prior_and_spends_the_operation(env):
    first = prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    ids = sorted(env.rendered)
    rendered = dict(env.rendered)
    rendered[ids[0]] += " Revised."
    root = variant(env.root, build_id="synthetic-build-2")
    spec = make_spec(root, env.spec.database_sha256, "synthetic-incremental-02")
    before = tree_digest(env.parent / first["index_digest"]), sorted((env.parent / "dense-bindings").iterdir())
    prior = (Path(first["directory"]), first["index_digest"])
    with pytest.raises(Exception):
        prepare(spec, rendered, env.parent, embedder=Embedder(fail_on_call=1), prior=prior)
    assert (tree_digest(env.parent / first["index_digest"]),
            sorted((env.parent / "dense-bindings").iterdir())) == before
    (work,) = [p for p in env.parent.iterdir() if p.name.startswith(incremental.WORK_PREFIX)]
    assert (work / "failure.json").exists() and list(work.glob("call-*.intent.json"))
    with pytest.raises(ValueError, match="dense_operation_spent"):
        prepare(spec, rendered, env.parent, embedder=Embedder(), prior=prior)
    retried = prepare(spec.model_copy(update={"operation_id": "synthetic-incremental-03"}), rendered,
                      env.parent, embedder=Embedder(), prior=prior, minute=1)
    assert retried["embedded_vectors"] == 1


def test_zero_call_publication_fault_leaves_nothing_behind(env, monkeypatch):
    first = prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    root = variant(env.root, build_id="synthetic-build-2")
    spec = make_spec(root, env.spec.database_sha256, "synthetic-incremental-02")
    before = tree_digest(env.parent)

    def fail(*_args, **_kwargs):
        raise OSError("synthetic publication fault")
    monkeypatch.setattr(incremental, "publish_lancedb_manifest", fail)
    with pytest.raises(OSError):
        prepare(spec, env.rendered, env.parent, prior=(Path(first["directory"]), first["index_digest"]))
    assert tree_digest(env.parent) == before


def test_crash_between_rename_and_binding_recovers_by_verified_binding(env, monkeypatch):
    original = incremental._bind
    def crash(*_args, **_kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(incremental, "_bind", crash)
    with pytest.raises(KeyboardInterrupt):
        prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    (published,) = index_directories(env.parent)
    assert not (env.parent / "dense-bindings").exists()
    monkeypatch.setattr(incremental, "_bind", original)
    recovered = prepare(env.spec, env.rendered, env.parent, minute=30)
    assert recovered["status"] == "reused" and recovered["index_digest"] == published
    prepared_at = json.loads((env.parent / published / "result.json").read_text())["prepared_at"]
    assert recovered["binding"]["published_at"] == prepared_at == "2026-11-04T00:00:00.000000Z"
    assert index_directories(env.parent) == [published]
    assert incremental.bound_index(env.spec, env.rendered, env.parent).index_digest == published


def test_concurrent_equivalent_preparations_publish_one_index(env):
    results, errors = [], []
    def run(operation_id):
        try:
            spec = env.spec.model_copy(update={"operation_id": operation_id})
            results.append(prepare(spec, env.rendered, env.parent, embedder=Embedder()))
        except BaseException as error:  # pragma: no cover - surfaced below
            errors.append(error)
    threads = [threading.Thread(target=run, args=(f"synthetic-incremental-0{i}",)) for i in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert sorted(r["status"] for r in results) == ["created", "reused"]
    assert len({r["index_digest"] for r in results}) == 1
    assert len(index_directories(env.parent)) == 1


def test_fresh_process_loads_the_published_index(env):
    first = prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    script = """
import json, sys
from pathlib import Path
from stock_mates.retrieval.dense_incremental import IncrementalDenseSpecV1, bound_index
from stock_mates.retrieval.lancedb_index import load_lancedb_index
from stock_mates.retrieval.dense_materialization import rendered_digests
spec = IncrementalDenseSpecV1.model_validate_json(Path(sys.argv[1]).read_bytes())
rendered = json.loads(Path(sys.argv[2]).read_text())
binding = bound_index(spec, rendered, Path(sys.argv[3]))
assert binding.index_digest == sys.argv[4]
load_lancedb_index(Path(sys.argv[3]) / sys.argv[4] / "index", expected_digest=sys.argv[4],
                   inventory=spec.inventory, rendered_digests=rendered_digests(rendered))
"""
    spec_path, rendered_path = env.tmp / "spec.json", env.tmp / "rendered.json"
    spec_path.write_text(env.spec.model_dump_json())
    rendered_path.write_text(json.dumps(env.rendered))
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    completed = subprocess.run(
        [sys.executable, "-B", "-s", "-c", script, str(spec_path), str(rendered_path), str(env.parent),
         first["index_digest"]],
        cwd=Path(__file__).resolve().parents[1], env=environment, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize("v3", ["bindings", "receipt"])
def test_parent_shared_with_v3_builds_is_refused(env, v3):
    from stock_mates.sec_lexical_v3_materialization import RECEIPT_NAME
    if v3 == "bindings":
        (env.parent / "bindings").mkdir()
    else:
        (env.parent / ("e" * 64)).mkdir()
        (env.parent / ("e" * 64) / RECEIPT_NAME).write_text("{}")
    with pytest.raises(ValueError, match="dense_parent_invalid"):
        prepare(env.spec, env.rendered, env.parent, embedder=Embedder())


def test_retention_never_touches_unbound_or_work_directories(env):
    from stock_mates.retrieval.dense_contracts import LOCAL_PRICINGS, input_token_ceiling
    from tests.model_selection import OPENAI_PROFILE
    from tests.model_selection import QWEN3_PROFILE, VOYAGE_PROFILE
    first, second = two_indexes(env)
    # #1121: each local model's index lives beside the OpenAI ones, never reuses another
    # profile's vectors, verifies at its own dimensions and is kept as the latest of its own
    # scope. Three chunks keep the 2,048- and 2,560-dimension builds cheap.
    keep = {c.chunk_id for c in env.root.candidates[:3]}
    rendered = {k: v for k, v in env.rendered.items() if k in keep}
    specs = {p: env.spec.model_copy(update={"pricing": LOCAL_PRICINGS[p.model], "inventory": variant(env.root, keep=keep),
                                            "operation_id": f"synthetic-local-{n}"})
             for n, p in enumerate((VOYAGE_PROFILE, QWEN3_PROFILE))}
    assert [s.profile for s in specs.values()] == [VOYAGE_PROFILE, QWEN3_PROFILE]
    with pytest.raises(ValueError, match="dense_reuse_profile_incompatible"):
        prepare(specs[VOYAGE_PROFILE], rendered, env.parent, embedder=LocalEmbedder(VOYAGE_PROFILE),
                prior=(Path(second["directory"]), second["index_digest"]))
    embedder = LocalEmbedder(VOYAGE_PROFILE)
    local = prepare(specs[VOYAGE_PROFILE], rendered, env.parent, embedder=embedder, minute=2)
    assert local["embedded_vectors"] == 3 == len(embedder.inputs)
    assert embedder.inputs == [rendered[k] for k in sorted(rendered)]  # the adapter, not dispatch, adds prefixes
    # The recorded ceiling covers what the server may add per input (prefix, NFC, special tokens).
    (intent,) = [json.loads(p.read_text()) for p in (env.parent / local["index_digest"]).glob("call-*.intent.json")]
    assert intent["input_token_ceiling"] == sum(len(v.encode()) + len(VOYAGE_DOCUMENT) for v in rendered.values())
    assert intent["input_token_ceiling"] == sum(input_token_ceiling(VOYAGE_PROFILE, v) for v in rendered.values())
    assert local["profile_digest"] == VOYAGE_PROFILE.profile_digest != second["profile_digest"]
    assert local["binding"]["scope_key"] == incremental.scope_key(env.root, VOYAGE_PROFILE) != (
        second["binding"]["scope_key"])  # the subset keeps the subject, so the scope is per profile
    with pytest.raises(ValueError, match="dense_reuse_profile_incompatible"):
        prepare(specs[QWEN3_PROFILE], rendered, env.parent, embedder=LocalEmbedder(QWEN3_PROFILE),
                prior=(Path(local["directory"]), local["index_digest"]))
    for profile in (OPENAI_PROFILE, QWEN3_PROFILE):
        with pytest.raises(ValueError, match="dense_reuse_profile_incompatible"):
            incremental.load_prior_vectors(Path(local["directory"]), expected_index_digest=local["index_digest"],
                                           profile=profile)
    assert incremental.scope_key(env.root, QWEN3_PROFILE) != incremental.scope_key(env.root, VOYAGE_PROFILE)
    unbound, work = env.parent / ("d" * 64), env.parent / f"{incremental.WORK_PREFIX}synthetic"
    for directory in (unbound, work):
        directory.mkdir()
        (directory / "result.json").write_text("{}")
    settings = _settings(env.tmp)
    plan = retention.plan_dense_retention(env.parent, settings=settings, repository_root=env.tmp)
    assert plan.unbound_directories == ("d" * 64,)
    assert {i.index_digest for i in plan.indexes if i.keep_reasons} == {second["index_digest"], local["index_digest"]}
    retention.apply_dense_retention(env.parent, plan, settings=settings, repository_root=env.tmp)
    assert unbound.exists() and work.exists() and (env.parent / local["index_digest"]).exists()
    assert not (env.parent / first["index_digest"]).exists() and (env.parent / second["index_digest"]).exists()


def two_indexes(env, settings=None):
    first = prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    root = variant(env.root, build_id="synthetic-build-2")
    second = prepare(make_spec(root, env.spec.database_sha256, "synthetic-incremental-02"), env.rendered,
                     env.parent, prior=(Path(first["directory"]), first["index_digest"]), minute=1,
                     retention_settings=settings, repository_root=env.tmp)
    return first, second


def test_retention_after_publish_removes_superseded_index_and_reports_disk_use(env):
    settings = _settings(env.tmp)
    first, second = two_indexes(env, settings)
    applied = second["retention"]
    assert applied["status"] == "applied"
    assert [item["index_digest"] for item in applied["removed"]] == [first["index_digest"]]
    assert applied["bytes_after"] < applied["bytes_before"]
    assert second["storage"]["parent_bytes_after"] == tree_bytes(env.parent)
    assert index_directories(env.parent) == [second["index_digest"]]
    (line,) = (env.parent / LOG_NAME).read_text().splitlines()
    logged = json.loads(line)
    assert logged["index_digest"] == first["index_digest"] and logged["bytes"] > 0
    assert [json.loads(p.read_text())["index_digest"] for p in (env.parent / "dense-bindings").iterdir()] == [
        second["index_digest"]]


def test_retention_keeps_selected_and_latest_indexes_not_saved_references(env, monkeypatch):
    first, second = two_indexes(env)
    settings = _settings(env.tmp)
    # A saved receipt naming an index keeps nothing: reports replay without indexes (#1013).
    (env.tmp / "receipts" / "saved.json").write_bytes(
        canonical_json_bytes_v1({"dense": {"index_digest": first["index_digest"]}}))
    plan = retention.plan_dense_retention(env.parent, settings=settings, repository_root=env.tmp)
    assert {item.index_digest: item.keep_reasons for item in plan.indexes} == {
        first["index_digest"]: (), second["index_digest"]: ("latest_for_scope",)}

    from stock_mates.report_preparation_store import PreparationSelectionV1, ensure_layout, publish_selection
    root = env.tmp / "artifacts"
    root.mkdir()
    ensure_layout(root)
    publish_selection(root, PreparationSelectionV1(
        preparation_id="0" * 32, symbol="TEST", cik="0000000042", cutoff="2026-07-15T12:00:00.000000Z",
        preflight_digest="0" * 64, plan_relative_path="plan.json", plan_digest="0" * 64,
        admission_manifest_digest="0" * 64, v3_receipt_digest="0" * 64, build_id="0" * 64,
        database_sha256="0" * 64, dense_index_digest=first["index_digest"], limitations=(),
        published_at="2026-07-15T12:00:00Z"))
    selected = _settings(env.tmp, external_artifacts_root=root)
    plan = retention.plan_dense_retention(env.parent, settings=selected, repository_root=env.tmp)
    assert dict((i.index_digest, i.keep_reasons) for i in plan.indexes)[first["index_digest"]] == ("selected",)

    plan = retention.plan_dense_retention(env.parent, settings=settings, repository_root=env.tmp)
    assert [item.index_digest for item in plan.removable] == [first["index_digest"]]
    result = retention.apply_dense_retention(env.parent, plan, settings=settings, repository_root=env.tmp)
    assert [item.index_digest for item in result.removed] == [first["index_digest"]]


@pytest.mark.parametrize("fault", ["selection", "binding", "index"])
def test_retention_fails_closed_and_removes_nothing(env, monkeypatch, fault):
    first, _second = two_indexes(env)
    settings = _settings(env.tmp)
    if fault == "selection":
        root = env.tmp / "artifacts"
        (root / "report-preparation" / "selections").mkdir(parents=True)
        (root / "report-preparation" / "selections" / "CIK0000000042.json").write_text("{broken")
        settings = _settings(env.tmp, external_artifacts_root=root)
    elif fault == "binding":
        (env.parent / "dense-bindings" / ("f" * 64 + ".json")).write_text("{}")
    else:
        (Path(first["directory"]) / "manifest.json").write_text("{}")
    before = tree_digest(env.parent)
    with pytest.raises(RetentionError):
        retention.plan_dense_retention(env.parent, settings=settings, repository_root=env.tmp)
    assert tree_digest(env.parent) == before


def test_retention_failure_after_publish_is_reported_not_raised(env, monkeypatch):
    settings = _settings(env.tmp)

    def unreadable(*_args, **_kwargs):
        raise RetentionError("retention_binding_invalid", "A dense index binding is invalid.")
    monkeypatch.setattr(retention, "plan_dense_retention", unreadable)
    first, second = two_indexes(env, settings)
    assert second["retention"] == {"status": "skipped", "code": "retention_binding_invalid"}
    assert sorted(index_directories(env.parent)) == sorted([first["index_digest"], second["index_digest"]])


def test_cli_prepare_reuse_and_cleanup(env, monkeypatch, capsys):
    external = env.tmp
    spec_path = external / "incremental-spec.json"
    spec_path.write_bytes(json_bytes(env.spec.model_dump(mode="json")))
    settings = _settings(env.tmp)
    object.__setattr__(settings, "external_artifacts_root", str(external))
    object.__setattr__(settings, "openai_api_key", SecretStr("synthetic-key"))
    from stock_mates import config
    monkeypatch.setattr(config, "load_settings", lambda: settings)
    monkeypatch.setattr(command, "candidate_identity", lambda *_: None)
    monkeypatch.setattr(command, "available_memory_bytes", lambda: 2**40)
    embedder = Embedder()
    from stock_mates.llm import embeddings
    monkeypatch.setattr(embeddings, "OpenAIEmbeddingAdapter", lambda *a, **kw: embedder())
    args = ["--spec", spec_path.name, "--expected-spec-sha256", hashlib.sha256(spec_path.read_bytes()).hexdigest(),
            "--database", env.database.name, "--destination-parent", env.parent.name]
    assert command.main(["prepare", *args]) == 0
    ready = json.loads(capsys.readouterr().out)
    assert ready["call_ceiling"] == 2 and embedder.requests == [] and index_directories(env.parent) == []
    assert command.main(["prepare", *args, "--live"]) == 2
    assert capsys.readouterr().err == '{"code":"dense_operator_failed"}\n'
    assert command.main(["prepare", *args, "--live", "--expected-preflight-digest", ready["preflight_digest"]]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "created" and len(embedder.requests) == 2
    assert "directory" not in created and str(external) not in json.dumps(created)
    assert command.main(["prepare", *args]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "bound", "index_digest": created["index_digest"]}
    assert command.main(["cleanup", "--destination-parent", env.parent.name]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["status"] == "preview" and preview["removable_bytes"] == 0
    assert command.main(["cleanup", "--destination-parent", env.parent.name, "--remove"]) == 2
    assert capsys.readouterr().err == '{"code":"dense_operator_failed"}\n'
    assert command.main(["cleanup", "--destination-parent", env.parent.name, "--remove",
                         "--expected-plan-digest", "0" * 64]) == 2
    capsys.readouterr()
    assert command.main(["cleanup", "--destination-parent", env.parent.name, "--remove",
                         "--expected-plan-digest", preview["plan_digest"]]) == 0
    assert json.loads(capsys.readouterr().out)["removed"] == []


VOYAGE_DOCUMENT = "Represent the document for retrieval: "


class LocalEmbedder:
    """A fake local adapter on one approved local profile (#1121), counting tokens as a server would."""

    def __init__(self, profile):
        from stock_mates.retrieval.dense_contracts import LOCAL_PRICINGS
        self.profile, self.pricing, self.inputs = profile, LOCAL_PRICINGS[profile.model], []

    def __call__(self):
        return self

    def close(self):
        pass

    def embed(self, inputs, *, operation_id, input_digests, accounting_sink):
        from stock_mates.retrieval.dense_contracts import EmbeddingCallAccountingV1, normalized_vector, wire_document
        self.inputs.extend(inputs)
        dimensions = self.profile.dimensions
        accounting_sink(EmbeddingCallAccountingV1(
            operation_id=operation_id, query_digests=input_digests, profile_digest=self.profile.profile_digest,
            # Each input's wire bytes (prefix included) plus the special tokens the server adds.
            provider_attempt_count=1, outcome="succeeded", code="ok", pricing=self.pricing,
            input_tokens=sum(len(wire_document(self.profile, t).encode()) + self.profile.special_tokens
                             for t in inputs)))
        return tuple(normalized_vector([float(i == k % dimensions) for i in range(dimensions)], dimensions)
                     for k in range(len(inputs)))


def test_cli_prepare_builds_with_the_specs_local_model_and_no_openai_key(env, monkeypatch, capsys):
    """#1205: prepare takes the embedding model from the spec, like the product path; no OpenAI key is needed."""
    from stock_mates import config
    from stock_mates.llm import embeddings
    from stock_mates.retrieval.dense_contracts import LOCAL_PRICINGS
    from tests.model_selection import VOYAGE_PROFILE
    spec = env.spec.model_copy(update={"pricing": LOCAL_PRICINGS[VOYAGE_PROFILE.model],
                                       "operation_id": "synthetic-local-cli"})
    spec_path = env.tmp / "local-spec.json"
    spec_path.write_bytes(json_bytes(spec.model_dump(mode="json")))
    settings = _settings(env.tmp)
    object.__setattr__(settings, "external_artifacts_root", str(env.tmp))
    object.__setattr__(settings, "openai_api_key", None)
    monkeypatch.setattr(config, "load_settings", lambda: settings)
    monkeypatch.setattr(command, "candidate_identity", lambda *_: None)
    monkeypatch.setattr(command, "available_memory_bytes", lambda: 2**40)
    embedder = LocalEmbedder(VOYAGE_PROFILE)
    monkeypatch.setattr(embeddings, "LocalEmbeddingAdapter", lambda *a, **kw: embedder)
    monkeypatch.setattr(embeddings, "OpenAIEmbeddingAdapter", lambda *a, **kw: pytest.fail("OpenAI adapter built"))
    args = ["--spec", spec_path.name, "--expected-spec-sha256", hashlib.sha256(spec_path.read_bytes()).hexdigest(),
            "--database", env.database.name, "--destination-parent", env.parent.name]
    assert command.main(["prepare", *args]) == 0
    ready = json.loads(capsys.readouterr().out)
    assert command.main(["prepare", *args, "--live", "--expected-preflight-digest", ready["preflight_digest"]]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "created" and created["profile_digest"] == VOYAGE_PROFILE.profile_digest
    assert len(embedder.inputs) == len(env.rendered)


def test_the_legacy_create_only_dense_commands_are_retired():
    """#1205: only prepare and cleanup remain; the OpenAI-pinned materializer is gone."""
    from stock_mates.retrieval import dense_materialization
    assert command._parser().parse_args(["cleanup", "--destination-parent", "x"]).command == "cleanup"
    for name in ("preflight", "materialize", "verify"):
        with pytest.raises(SystemExit):
            command._parser().parse_args([name, "--spec", "a", "--expected-spec-sha256", "b", "--database", "c",
                                          "--destination", "d"])
    for name in ("materialize", "verify_operation", "preflight", "MaterializationSpecV1"):
        assert not hasattr(dense_materialization, name), name
    assert not hasattr(command, "materialize")


def test_source_mismatch_and_sidecars_fail_closed(env):
    with pytest.raises(ValueError, match="dense_source_identity_mismatch"):
        load_source(env.database, env.spec.model_copy(update={"database_sha256": "0" * 64}))
    Path(str(env.database) + "-wal").write_bytes(b"synthetic")
    with pytest.raises(ValueError, match="dense_source_sidecars_present"):
        load_source(env.database, env.spec)


def test_tokens_pacing_and_deadline_stop_before_intent(env):
    from stock_mates.retrieval.dense_materialization import Dispatch
    directory = env.tmp / "dispatch"
    directory.mkdir()
    limits = env.spec.limits.model_copy(update={"tokens_per_minute": 10, "requests_per_minute": 100})
    spec = env.spec.model_copy(update={"limits": limits})
    clock, embedder = Clock(), Embedder()
    adapter = embedder()
    try:
        dispatch = Dispatch(spec, directory, adapter, clock.monotonic, clock.sleep, 0)
        dispatch.call("chunks", ("123456",), ("a" * 64,))
        dispatch.call("chunks", ("123456",), ("b" * 64,))
        assert clock.waits == [60]
        clock.now = limits.max_elapsed_seconds - 59
        with pytest.raises(ValueError, match="dense_elapsed_limit_exceeded"):
            dispatch.call("chunks", ("123456",), ("c" * 64,))
        assert not (directory / "call-000003.intent.json").exists()
    finally:
        adapter.close()


def test_preparation_keeps_dispatch_records_and_accounting(env):
    from stock_mates.retrieval.artifact_publication import read_record
    from stock_mates.retrieval.dense_materialization import operation_accounting
    embedder = Embedder()
    result = prepare(env.spec, env.rendered, env.parent, embedder=embedder)
    published = env.parent / result["index_digest"]
    intent = read_record(published / "call-000001.intent.json")
    receipt = read_record(published / "call-000001.receipt.json")
    assert (intent["schema_version"], intent["phase"]) == ("dense-dispatch-intent.v1", "chunks")
    assert receipt["schema_version"] == "dense-dispatch-receipt.v1"
    assert published.joinpath("result.json").exists()
    assert operation_accounting(published) == result["accounting"]


class WrongAccountingAdapter:
    """Reports a receipt for another operation, as a faulty adapter would."""

    def embed(self, inputs, *, operation_id, input_digests, accounting_sink):
        from stock_mates.retrieval.dense_contracts import EmbeddingCallAccountingV1
        from tests.model_selection import OPENAI_PROFILE
        from tests.support_dense_contracts import OPENAI_PRICING
        accounting_sink(EmbeddingCallAccountingV1(
            operation_id="0" * 64, query_digests=input_digests, profile_digest=OPENAI_PROFILE.profile_digest,
            provider_attempt_count=1, outcome="succeeded", code="ok", pricing=OPENAI_PRICING, input_tokens=1))
        return ()


def test_dispatch_rejects_a_receipt_for_another_call_and_keeps_an_interrupted_call_unknown(env):
    from stock_mates.retrieval.dense_materialization import Dispatch, operation_accounting
    directory = env.tmp / "dispatch"
    directory.mkdir()
    clock = Clock()
    dispatch = Dispatch(env.spec, directory, WrongAccountingAdapter(), clock.monotonic, clock.sleep, 0)
    with pytest.raises(ValueError, match="dense_call_accounting_invalid"):
        dispatch.call("chunks", ("123456",), ("a" * 64,))
    (directory / "call-000001.receipt.json").unlink()
    # An intent without a receipt is an unknown call: its cost is never counted as zero.
    unknown = operation_accounting(directory)
    assert len(unknown["unknown_operations"]) == 1 and unknown["receipts"] == 0
    assert unknown["observed"]["calls"] is None and unknown["observed"]["input_tokens"] is None


def test_publish_rename_refusal_keeps_its_code_and_binds_nothing(env, monkeypatch):
    """#1361: a Windows sharing refusal on the index directory rename surfaces its code."""
    from stock_mates.retrieval.artifact_publication import PublishRefused

    def refuse(*_args):
        raise PublishRefused("publish_target_in_use")
    monkeypatch.setattr(incremental, "rename_directory", refuse)
    with pytest.raises(PublishRefused, match="publish_target_in_use"):
        prepare(env.spec, env.rendered, env.parent, embedder=Embedder())
    assert index_directories(env.parent) == []
    assert not (env.parent / "dense-bindings").exists()
