"""Real local native storage; all provider boundaries remain synthetic."""
import json
from pathlib import Path

import lancedb
import pytest

from tests.model_selection import OPENAI_PROFILE
from tests.support_dense_contracts import OPENAI_PRICING
from stock_mates.research.bindings import build_child_resolved_corpus_binding_v1
from stock_mates.retrieval.dense_contracts import DenseQueryV1, DenseUnavailable, vector_bytes
from stock_mates.retrieval.lancedb_index import load_lancedb_index, prepare_lancedb_index, publish_lancedb_manifest
from tests.test_dense_retrieval import adapter, product_fixture, vector


def create_lancedb_index(directory, *, inventory, rendered_digests, vectors, profile):
    manifest = prepare_lancedb_index(directory, inventory=inventory, rendered_digests=rendered_digests,
                                     vectors=vectors, profile=profile)
    publish_lancedb_manifest(directory, manifest)
    return manifest


@pytest.fixture
def native(tmp_path):
    content = '<html><body><h1>Item 1. Financial Statements</h1>' + ''.join(
        f'<p>Quarterly filing content section {i}. ' + 'Revenue and operating results. ' * 90 + '</p>'
        for i in range(14)
    ) + '</body></html>'
    session, _, _, root, _, _, rendered = product_fixture(tmp_path, filing_content=content)
    directory = tmp_path / 'native'
    vectors = {c.chunk_id: tuple(vector()) for c in root.candidates}
    manifest = create_lancedb_index(directory, inventory=root, rendered_digests=rendered, vectors=vectors, profile=OPENAI_PROFILE)
    yield directory, manifest, root, rendered, vectors
    session.close()


def load(native):
    directory, manifest, root, rendered, _ = native
    return load_lancedb_index(directory, expected_digest=manifest.index_digest, inventory=root, rendered_digests=rendered)


def test_loaded_index_declares_native_execution(native):
    from stock_mates.retrieval.lancedb_contracts import NATIVE_EXECUTION
    assert load(native).execution == NATIVE_EXECUTION


def fingerprint(directory):
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in directory.rglob('*') if p.is_file()}


@pytest.mark.parametrize('size', [0, 3, 12])
def test_native_complete_scope_cutoff_ties_and_no_write(native, size):
    directory, manifest, root, rendered, vectors = native
    before = fingerprint(directory)
    index = load(native)
    candidates = tuple(sorted(root.candidates, key=lambda c: c.chunk_id))[-size:] if size else ()
    assert len(root.candidates) > 10
    selected = build_child_resolved_corpus_binding_v1(root=root, documents=root.documents, candidates=candidates)
    query = DenseQueryV1(request_digest='1' * 64, binding_digest=selected.binding_digest, need_id='n1', objective='Quarterly filing content', profile=OPENAI_PROFILE)
    client = adapter()
    query_vectors = client.embed_queries((query,), accounting_sink=lambda record: None)
    rankings, top, scores = index.search_with_scores((query,), query_vectors, selected, root=root, rendered_digests=rendered)
    assert rankings == (tuple(sorted(c.chunk_id for c in candidates))[:10],)
    assert top == rankings[0] and scores == (tuple(1.0 for _ in top),)
    assert fingerprint(directory) == before
    for row in index._table.to_arrow().to_pylist():
        assert vector_bytes(tuple(row['vector'])) == vector_bytes(vectors[row['chunk_id']])
    client.close()


def test_pins_published_version_even_after_new_version(native):
    directory, manifest, root, rendered, _ = native
    writable = lancedb.connect(directory).open_table('vectors')
    writable.delete('true')
    assert writable.version > manifest.table_version
    assert load(native)._table.version == manifest.table_version
    assert load(native)._table.count_rows() == len(root.candidates)


@pytest.mark.parametrize('damage', ['missing', 'duplicate', 'candidate', 'rendered', 'snapshot', 'vector'])
def test_full_row_verification_rejects_corrupt_inventory(native, damage):
    directory, manifest, root, rendered, _ = native
    table = lancedb.connect(directory).open_table('vectors')
    data = table.to_arrow().to_pylist()
    if damage == 'missing':
        data.pop()
    elif damage == 'duplicate':
        data.append(data[0])
    elif damage == 'vector':
        data[0]['vector'] = vector(1)
    else:
        key = {'candidate': 'candidate_digest', 'rendered': 'rendered_input_digest', 'snapshot': 'snapshot_id'}[damage]
        data[0][key] = '0' * 64
    import pyarrow as pa
    table = lancedb.connect(directory).create_table('vectors', pa.Table.from_pylist(data, schema=table.schema), mode='overwrite')
    forged = manifest.model_copy(update={'table_version': table.version})
    (directory / 'manifest.json').write_text(forged.model_dump_json(), encoding='utf-8')
    with pytest.raises(DenseUnavailable):
        load_lancedb_index(directory, expected_digest=forged.index_digest, inventory=root, rendered_digests=rendered)


@pytest.mark.parametrize('field,value', [('table_version', 999999), ('profile', {'model': 'other'}), ('execution', {'dependency_version': '0.39.0'})])
def test_manifest_incompatibility(native, field, value):
    directory, manifest, root, rendered, _ = native
    data = manifest.model_dump(mode='json')
    data[field] = value
    (directory / 'manifest.json').write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(DenseUnavailable):
        load(native)


def test_absent_load_and_existing_create_never_write(native, tmp_path):
    directory, _, root, rendered, vectors = native
    before = fingerprint(directory)
    with pytest.raises(FileExistsError):
        create_lancedb_index(directory, inventory=root, rendered_digests=rendered, vectors=vectors, profile=OPENAI_PROFILE)
    missing = tmp_path / 'absent'
    with pytest.raises(DenseUnavailable):
        load_lancedb_index(missing, expected_digest='0' * 64, inventory=root, rendered_digests=rendered)
    assert not missing.exists() and fingerprint(directory) == before


def test_failed_readback_does_not_publish(native, tmp_path, monkeypatch):
    from stock_mates.retrieval import lancedb_index
    _, _, root, rendered, vectors = native
    destination = tmp_path / 'unpublished'
    def fail(*args):
        raise DenseUnavailable('synthetic_readback_failure')
    monkeypatch.setattr(lancedb_index, '_verify_table', fail)
    with pytest.raises(DenseUnavailable):
        create_lancedb_index(destination, inventory=root, rendered_digests=rendered, vectors=vectors, profile=OPENAI_PROFILE)
    assert not (destination / 'manifest.json').exists()


def test_interrupted_atomic_manifest_link_does_not_publish(native, tmp_path, monkeypatch):
    from stock_mates.retrieval import artifact_publication
    _, _, root, rendered, vectors = native
    destination = tmp_path / 'interrupted-publication'
    original = artifact_publication.os.link

    def interrupt_manifest(source, target):
        if Path(target).name == 'manifest.json':
            raise OSError('synthetic interruption')
        return original(source, target)

    monkeypatch.setattr(artifact_publication.os, 'link', interrupt_manifest)
    with pytest.raises(OSError):
        create_lancedb_index(destination, inventory=root, rendered_digests=rendered, vectors=vectors, profile=OPENAI_PROFILE)
    assert not (destination / 'manifest.json').exists()


def test_wrong_issuer_and_rendered_input_fail_preflight(native, tmp_path):
    index = load(native)
    _, _, root, rendered, _ = native
    bad_rendered = {key: '0' * 64 for key in rendered}
    selected = build_child_resolved_corpus_binding_v1(root=root, documents=root.documents, candidates=root.candidates)
    with pytest.raises(DenseUnavailable, match='chunk_incompatible'):
        index.preflight(root, selected, bad_rendered)
    session, _, _, other, _, _, other_rendered = product_fixture(tmp_path / 'issuer-b', symbol='MSFT', cik='0000999002')
    child = build_child_resolved_corpus_binding_v1(root=other, documents=other.documents, candidates=other.candidates)
    with pytest.raises(DenseUnavailable):
        index.preflight(other, child, other_rendered)
    with pytest.raises(ValueError):
        index.preflight(root, child, other_rendered)
    session.close()


@pytest.mark.parametrize('path', ['s3://bucket/index', 'https://example.invalid/index', '//server/share/index'])
def test_remote_paths_rejected_before_sdk(native, monkeypatch, path):
    from stock_mates.retrieval import lancedb_index
    _, _, root, rendered, _ = native
    monkeypatch.setattr(lancedb_index, '_dependency', lambda: pytest.fail('remote input reached SDK'))
    with pytest.raises(DenseUnavailable):
        load_lancedb_index(Path(path), expected_digest='0' * 64, inventory=root, rendered_digests=rendered)


def test_dependency_version_and_physical_corruption_rejected(native, monkeypatch):
    directory, _, _, _, _ = native
    with monkeypatch.context() as patch:
        patch.setattr(lancedb, '__version__', '0.39.0')
        with pytest.raises(DenseUnavailable, match='dependency_incompatible'):
            load(native)
    fragments = tuple((directory / 'vectors.lance' / 'data').glob('*.lance'))
    assert fragments
    fragments[0].write_bytes(b'corrupt synthetic storage')
    with pytest.raises(DenseUnavailable):
        load(native)


@pytest.mark.parametrize('damage', ['zero', 'nan', 'dimension', 'not_float32', 'missing'])
def test_invalid_vectors_rejected_before_creation(native, tmp_path, damage):
    _, _, root, rendered, vectors = native
    changed = dict(vectors)
    key = next(iter(changed))
    changed[key] = {'zero': (0.0,) * 1536, 'nan': (float('nan'),) * 1536,
                    'dimension': (1.0,), 'not_float32': (1.00000001,) + (0.0,) * 1535}.get(damage, ())
    if damage == 'missing':
        changed.pop(key)
    destination = tmp_path / 'invalid'
    with pytest.raises(ValueError):
        create_lancedb_index(destination, inventory=root, rendered_digests=rendered, vectors=changed, profile=OPENAI_PROFILE)
    assert not destination.exists()


def test_multi_need_facade_preserves_disjoint_scopes_and_query_binding(native):
    from tests.support_ranked_documents import BoundRankedDocumentRequest, rank_dense_documents
    _, _, root, rendered, _ = native
    index = load(native)
    ordered = tuple(sorted(root.candidates, key=lambda c: c.chunk_id))
    children = tuple(build_child_resolved_corpus_binding_v1(root=root, documents=root.documents, candidates=candidates)
                     for candidates in (ordered[:3], ordered[-4:]))
    queries = tuple(DenseQueryV1(request_digest='1' * 64, binding_digest=child.binding_digest,
                    need_id=f'n{i}', objective='Quarterly filing content', profile=OPENAI_PROFILE) for i, child in enumerate(children))
    embeddings = adapter()
    vectors = embeddings.embed_queries(queries, accounting_sink=lambda record: None)
    request = BoundRankedDocumentRequest(root, children, queries)
    rankings, top = rank_dense_documents(request, index=index, vectors=vectors, rendered_digests=rendered)
    assert rankings == tuple(tuple(sorted(c.chunk_id for c in child.candidates)) for child in children)
    assert set(top) == {c.chunk_id for child in children for c in child.candidates}
    with pytest.raises(ValueError, match='query_vector_identity_mismatch'):
        rank_dense_documents(request, index=index, vectors=(vectors[0], vectors[0]), rendered_digests=rendered)
    embeddings.close()


def test_prior_vectors_verify_against_own_manifest_without_source(native):
    from types import SimpleNamespace
    from stock_mates.retrieval import dense_incremental
    directory, manifest, root, rendered, vectors = native
    prior = dense_incremental.load_prior_vectors(directory, expected_index_digest=manifest.index_digest)
    assert {k: vector_bytes(v[3]) for k, v in prior.rows.items()} == {
        k: vector_bytes(v) for k, v in vectors.items()}
    lancedb.connect(directory).open_table('vectors').delete('true')
    assert dense_incremental.load_prior_vectors(
        directory, expected_index_digest=manifest.index_digest).rows == prior.rows
    with pytest.raises(ValueError, match='dense_reuse_identity_mismatch'):
        dense_incremental.load_prior_vectors(directory, expected_index_digest='0' * 64)
    # Identical vectors tie on distance; the self-search probe still wins its tie.
    dense_incremental._self_search(SimpleNamespace(inventory=root, profile=OPENAI_PROFILE), load(native), rendered, vectors)
