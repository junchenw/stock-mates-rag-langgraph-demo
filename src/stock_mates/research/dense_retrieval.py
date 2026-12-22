"""Controlled application composition of embeddings and bound ranked retrieval."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, TYPE_CHECKING

from stock_mates.retrieval.lancedb_contracts import (
    NATIVE_EXECUTION, NativeDenseExecutionV1,
)
from stock_mates.retrieval.dense_contracts import (
    DenseUnavailable, EmbeddingCallAccountingV1, digest, render_document,
)

if TYPE_CHECKING:
    from stock_mates.llm.embeddings import OpenAIEmbeddingAdapter
    from stock_mates.retrieval.lancedb_index import VerifiedLanceDBIndex


class EmbeddingAccountingCollector:
    """Caller-owned records survive terminal failures that produce no artifact."""
    def __init__(self):
        self._records = []

    def __call__(self, record):
        self._records.append(record)

    @property
    def records(self):
        return tuple(self._records)


@dataclass(frozen=True)
class DenseProductSelection:
    index: VerifiedLanceDBIndex | None
    embedding_adapter: OpenAIEmbeddingAdapter
    accounting_sink: Callable[[EmbeddingCallAccountingV1], None] = field(default_factory=EmbeddingAccountingCollector)
    unavailable_code: str = "dense_index_unavailable"
    execution: NativeDenseExecutionV1 | None = None

    def __post_init__(self):
        actual_execution = getattr(self.index, "execution", None)
        if actual_execution is not None:
            if self.execution is not None and self.execution != actual_execution:
                raise ValueError("dense_execution_mismatch")
            object.__setattr__(self, "execution", actual_execution)
        elif self.index is not None and self.execution is not None:
            raise ValueError("dense_execution_mismatch")
        if self.execution is not None:
            NativeDenseExecutionV1.model_validate(self.execution.model_dump(mode="python"))
        if not callable(self.accounting_sink):
            raise ValueError("dense accounting collector required")


@dataclass(frozen=True)
class DenseProductConfiguration:
    """Product dense activation config. Verification uses the request corpus only."""

    embedding_adapter: OpenAIEmbeddingAdapter
    index_by_subject: Mapping[str, tuple[Path, str]]

    def __post_init__(self):
        if not isinstance(self.index_by_subject, Mapping):
            raise ValueError("dense_product_index_catalog_invalid")
        for subject_id, binding in self.index_by_subject.items():
            if type(subject_id) is not str or not subject_id:
                raise ValueError("dense_product_index_catalog_invalid")
            if (
                not isinstance(binding, tuple)
                or len(binding) != 2
                or not isinstance(binding[0], Path)
                or type(binding[1]) is not str
                or len(binding[1]) != 64
            ):
                raise ValueError("dense_product_index_catalog_invalid")


def build_product_dense_selection(index, embedding_adapter, **kwargs) -> DenseProductSelection:
    """Activated local product dense selection: native LanceDB execution."""
    return DenseProductSelection(index, embedding_adapter, execution=NATIVE_EXECUTION, **kwargs)


def resolve_product_dense_selection(
    *,
    dense_selection,
    dense_product_configuration,
    subject_id: str,
    root,
    chunks,
) -> DenseProductSelection | None:
    """Resolve product dense selection at the ranked-composition seam.

    Explicit ``dense_selection`` (evaluation/tests) wins unchanged. Absent
    configuration yields ordinary lexical omission. Present configuration always
    supplies a selection so missing/stale/incompatible indexes remain recorded
    dense-unavailable with lexical fallback rather than silent omission.
    """
    if dense_selection is not None:
        return dense_selection
    if dense_product_configuration is None:
        return None
    if type(dense_product_configuration) is not DenseProductConfiguration:
        raise ValueError("dense_product_configuration_invalid")
    adapter = dense_product_configuration.embedding_adapter
    binding = dense_product_configuration.index_by_subject.get(subject_id)
    if binding is None:
        return build_product_dense_selection(
            None, adapter, unavailable_code="dense_index_unavailable",
        )
    directory, expected_digest = binding
    chunk_map = {chunk.chunk_id: chunk for chunk in chunks}
    try:
        rendered = {
            candidate.chunk_id: digest(
                "dense-document-input.v1",
                render_document(
                    chunk_map[candidate.chunk_id].context,
                    chunk_map[candidate.chunk_id].body,
                ),
            )
            for candidate in root.candidates
        }
        from stock_mates.retrieval.lancedb_index import load_lancedb_index

        index = load_lancedb_index(
            directory,
            expected_digest=expected_digest,
            inventory=root,
            rendered_digests=rendered,
        )
        return build_product_dense_selection(index, adapter)
    except DenseUnavailable as error:
        return build_product_dense_selection(
            None, adapter, unavailable_code=error.code,
        )
    except (KeyError, ValueError, TypeError, OSError):
        return build_product_dense_selection(
            None, adapter, unavailable_code="dense_index_unavailable",
        )
