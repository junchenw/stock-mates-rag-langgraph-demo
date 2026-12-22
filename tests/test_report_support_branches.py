"""Direct checks for report-path branches that only the retired Q&A engine tests used to reach (#1185)."""
from types import SimpleNamespace

import pytest

from stock_mates.research.dense_retrieval import (
    DenseProductConfiguration, DenseProductSelection, resolve_product_dense_selection,
)
from stock_mates.research.product_engine import _ready_policy_decision
from stock_mates.research.query_plan import build_query_variants
from stock_mates.research.ranked_corpus import load_ranked_corpus
from tests.test_dense_retrieval import adapter, product_fixture


def test_single_term_question_keeps_its_term_as_the_first_variant():
    assert build_query_variants("Revenue", symbol="AAPL")[0] == "revenue"


def test_prepared_evidence_binds_its_dense_index_to_the_company(tmp_path):
    from stock_mates.research.report_preparation import PreparedEvidence
    selection = SimpleNamespace(cik="0000999001", dense_index_digest="a" * 64)
    prepared = PreparedEvidence(selection, tmp_path / "v3.sqlite3", tmp_path / "dense", tmp_path / "run.json", {})
    configuration = prepared.dense_configuration(adapter())
    assert configuration.index_by_subject == {"0000999001": (tmp_path / "dense", "a" * 64)}


def test_explicit_dense_selection_wins_unchanged():
    chosen = object()
    assert resolve_product_dense_selection(
        dense_selection=chosen, dense_product_configuration=None, subject_id="x", root=None, chunks=()) is chosen


def test_native_index_that_cannot_load_is_recorded_unavailable(tmp_path):
    session, _, request, root, *_ = product_fixture(tmp_path)
    try:
        chunks = load_ranked_corpus(
            session=session, build_id=root.build_id, cik="0000999001",
            cutoff_at=request.requested_at, decision=_ready_policy_decision())[1]
        configuration = DenseProductConfiguration(
            embedding_adapter=adapter(),
            index_by_subject={"0000999001": (tmp_path / "missing", "0" * 64)})
        selection = resolve_product_dense_selection(
            dense_selection=None, dense_product_configuration=configuration,
            subject_id="0000999001", root=root, chunks=chunks)
        assert selection.index is None
        assert selection.unavailable_code == "dense_index_unavailable"
        assert selection.execution is not None
    finally:
        session.close()


@pytest.mark.parametrize("kwargs,message", [
    (dict(accounting_sink=None), "accounting collector"),
])
def test_dense_selection_rejects_malformed_collaborators(kwargs, message):
    with pytest.raises(ValueError, match=message):
        DenseProductSelection(None, adapter(), **kwargs)


def test_an_index_cannot_carry_a_different_execution_than_the_selection_declares():
    from stock_mates.retrieval.lancedb_contracts import NATIVE_EXECUTION
    other = SimpleNamespace(execution=NATIVE_EXECUTION)
    with pytest.raises(ValueError, match="dense_execution_mismatch"):
        DenseProductSelection(other, adapter(), execution=object())
    with pytest.raises(ValueError, match="dense_execution_mismatch"):
        DenseProductSelection(SimpleNamespace(), adapter(), execution=NATIVE_EXECUTION)


def test_an_index_that_declares_native_execution_is_adopted_by_the_selection():
    from stock_mates.retrieval.lancedb_contracts import NATIVE_EXECUTION
    selection = DenseProductSelection(SimpleNamespace(execution=NATIVE_EXECUTION), adapter())
    assert selection.execution == NATIVE_EXECUTION
