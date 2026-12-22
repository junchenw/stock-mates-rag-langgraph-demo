"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from dataclasses import dataclass
from stock_mates.retrieval.dense_contracts import DenseQueryV1
from stock_mates.retrieval.dense_contracts import fuse_dense_rankings


@dataclass(frozen=True)
class BoundRankedDocumentRequest:
    root: ResolvedCorpusBindingV1
    selected_bindings: tuple[ResolvedCorpusBindingV1, ...]
    queries: tuple[DenseQueryV1, ...]

    def validate(self) -> None:
        from stock_mates.research.bindings import verify_resolved_corpus_narrowing_v1
        if not self.queries or len(self.queries) != len(self.selected_bindings):
            raise ValueError("ranked_request_shape_invalid")
        if len({q.need_id for q in self.queries}) != len(self.queries) or len({q.request_digest for q in self.queries}) != 1:
            raise ValueError("ranked_request_identity_invalid")
        for query, selected in zip(self.queries, self.selected_bindings, strict=True):
            verify_resolved_corpus_narrowing_v1(root=self.root, child=selected)
            if query.binding_digest != selected.binding_digest:
                raise ValueError("ranked_query_binding_invalid")


def rank_dense_documents(request, *, index, vectors, rendered_digests):
    request.validate()
    if len(vectors) != len(request.queries):
        raise ValueError("ranked_vector_count_invalid")
    # Recheck all inputs at the public scoring boundary before any scoring.
    for query, vector, selected in zip(request.queries, vectors, request.selected_bindings, strict=True):
        vector.verify(query)
        index.preflight(request.root, selected, rendered_digests)
    rankings = tuple(index.search((query,), (vector,), selected,
                                  root=request.root, rendered_digests=rendered_digests)[0][0]
                     for query, vector, selected in zip(request.queries, vectors, request.selected_bindings, strict=True))
    return rankings, fuse_dense_rankings(rankings)
