from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    import sqlite3

from stock_mates.retrieval.document_index_v3 import (
    DocumentChunkV3,
    DocumentIndexBuildV3,
    verify_document_chunks_v3,
    verify_document_index_build_v3,
)
from stock_mates.retrieval.document_retrieval import (
    DocumentRetrievalQuery,
    fts_match_expression,
)
from stock_mates.retrieval.sec_filing_retrieval_v3 import (
    V3TypedRouteBindingV1,
    verify_v3_typed_route_binding,
)
from stock_mates.retrieval.sec_structural_extraction import SecStructuralDocumentV1


class ApplicationDocumentIndexV3Repository:
    """Append-only application persistence for immutable, replayable V3 builds."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def initialize_schema(self) -> None:
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS application_document_index_build_v3 ("
            "ordinal INTEGER PRIMARY KEY AUTOINCREMENT, build_id TEXT NOT NULL UNIQUE, "
            "build_digest TEXT NOT NULL, build_json TEXT NOT NULL)"
        )
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS application_sec_structural_document_v3 ("
            "build_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, document_json TEXT NOT NULL, "
            "PRIMARY KEY(build_id, snapshot_id), "
            "FOREIGN KEY(build_id) REFERENCES application_document_index_build_v3(build_id))"
        )
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS application_document_chunk_v3 ("
            "build_id TEXT NOT NULL, chunk_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, "
            "chunk_json TEXT NOT NULL, PRIMARY KEY(build_id, chunk_id), "
            "FOREIGN KEY(build_id) REFERENCES application_document_index_build_v3(build_id))"
        )
        self.connection.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS application_document_chunk_v3_fts "
            "USING fts5(build_id UNINDEXED, chunk_id UNINDEXED, context, body)"
        )
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS application_v3_typed_route_binding ("
            "build_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, binding_json TEXT NOT NULL, "
            "PRIMARY KEY(build_id, snapshot_id, binding_json), "
            "FOREIGN KEY(build_id) REFERENCES application_document_index_build_v3(build_id))"
        )

    def publish(
        self,
        *,
        build: DocumentIndexBuildV3,
        structural_documents: tuple[SecStructuralDocumentV1, ...],
        chunks: tuple[DocumentChunkV3, ...],
        route_bindings: tuple[V3TypedRouteBindingV1, ...],
    ) -> None:
        verify_document_index_build_v3(build=build, chunks=chunks)
        documents_by_snapshot = {
            document.snapshot_id: document for document in structural_documents
        }
        chunk_snapshot_ids = {item.snapshot_id for item in chunks}
        if (
            len(documents_by_snapshot) != len(structural_documents)
            or set(documents_by_snapshot) != chunk_snapshot_ids
        ):
            raise ValueError("application V3 structural document integrity failed")
        for snapshot_id, document in documents_by_snapshot.items():
            verify_document_chunks_v3(
                document=document,
                chunks=tuple(item for item in chunks if item.snapshot_id == snapshot_id),
            )
        if any(
            binding.build_id != build.build_id
            or binding.snapshot_id not in {item.snapshot_id for item in chunks}
            for binding in route_bindings
        ):
            raise ValueError("application V3 route binding integrity failed")
        for binding in route_bindings:
            verify_v3_typed_route_binding(binding=binding, chunks=chunks)
        existing = self.connection.execute(
            "SELECT 1 FROM application_document_index_build_v3 WHERE build_id = ?",
            (build.build_id,),
        ).fetchone()
        if existing is not None:
            if (
                self.load(build.build_id) != (build, chunks, route_bindings)
                or self.load_structural_documents(build.build_id)
                != structural_documents
            ):
                raise ValueError("application V3 immutable build conflict")
            return
        self.connection.execute(
            "INSERT INTO application_document_index_build_v3 "
            "(build_id, build_digest, build_json) VALUES (?, ?, ?)",
            (build.build_id, build.build_digest, build.model_dump_json()),
        )
        for document in structural_documents:
            self.connection.execute(
                "INSERT INTO application_sec_structural_document_v3 VALUES (?, ?, ?)",
                (build.build_id, document.snapshot_id, document.model_dump_json()),
            )
        for chunk in chunks:
            self.connection.execute(
                "INSERT INTO application_document_chunk_v3 VALUES (?, ?, ?, ?)",
                (build.build_id, chunk.chunk_id, chunk.snapshot_id, chunk.model_dump_json()),
            )
            self.connection.execute(
                "INSERT INTO application_document_chunk_v3_fts "
                "(build_id, chunk_id, context, body) VALUES (?, ?, ?, ?)",
                (build.build_id, chunk.chunk_id, chunk.context, chunk.body),
            )
        for binding in route_bindings:
            self.connection.execute(
                "INSERT INTO application_v3_typed_route_binding VALUES (?, ?, ?)",
                (build.build_id, binding.snapshot_id, binding.model_dump_json()),
            )

    def load(
        self, build_id: str
    ) -> tuple[
        DocumentIndexBuildV3,
        tuple[DocumentChunkV3, ...],
        tuple[V3TypedRouteBindingV1, ...],
    ]:
        row = self.connection.execute(
            "SELECT build_json FROM application_document_index_build_v3 WHERE build_id = ?",
            (build_id,),
        ).fetchone()
        if row is None:
            raise ValueError("application V3 build not found")
        build = DocumentIndexBuildV3.model_validate_json(row[0])
        chunks = tuple(
            DocumentChunkV3.model_validate_json(item[0])
            for item in self.connection.execute(
                "SELECT chunk_json FROM application_document_chunk_v3 "
                "WHERE build_id = ? ORDER BY snapshot_id, "
                "json_extract(chunk_json, '$.chunk_ordinal'), chunk_id",
                (build_id,),
            ).fetchall()
        )
        bindings = tuple(
            V3TypedRouteBindingV1.model_validate_json(item[0])
            for item in self.connection.execute(
                "SELECT binding_json FROM application_v3_typed_route_binding "
                "WHERE build_id = ? ORDER BY snapshot_id, binding_json",
                (build_id,),
            ).fetchall()
        )
        verify_document_index_build_v3(build=build, chunks=chunks)
        documents = self.load_structural_documents(build_id)
        if {document.snapshot_id for document in documents} != {chunk.snapshot_id for chunk in chunks}:
            raise ValueError("application V3 structural document integrity failed")
        for document in documents:
            verify_document_chunks_v3(
                document=document,
                chunks=tuple(chunk for chunk in chunks if chunk.snapshot_id == document.snapshot_id),
            )
        fts = self.connection.execute(
            "SELECT chunk_id, context, body FROM application_document_chunk_v3_fts "
            "WHERE build_id = ? ORDER BY chunk_id",
            (build_id,),
        ).fetchall()
        expected_fts = sorted((item.chunk_id, item.context, item.body) for item in chunks)
        if fts != expected_fts:
            raise ValueError("application V3 FTS integrity failed")
        return build, chunks, bindings

    def load_structural_documents(
        self, build_id: str
    ) -> tuple[SecStructuralDocumentV1, ...]:
        documents = tuple(
            SecStructuralDocumentV1.model_validate_json(row[0])
            for row in self.connection.execute(
                "SELECT document_json FROM application_sec_structural_document_v3 "
                "WHERE build_id = ? ORDER BY snapshot_id",
                (build_id,),
            ).fetchall()
        )
        if not documents:
            raise ValueError("application V3 structural documents not found")
        return documents

    def retrieve(
        self,
        *,
        build_id: str,
        query: DocumentRetrievalQuery,
        mode: Literal["body_only", "context_and_body"],
        eligible_snapshot_ids: tuple[str, ...] | None = None,
        eligible_chunk_ids: tuple[str, ...] | None = None,
    ) -> tuple[DocumentChunkV3, ...]:
        self.load(build_id)
        return self.retrieve_verified(
            build_id=build_id,
            query=query,
            mode=mode,
            eligible_snapshot_ids=eligible_snapshot_ids,
            eligible_chunk_ids=eligible_chunk_ids,
        )

    def retrieve_verified(
        self,
        *,
        build_id: str,
        query: DocumentRetrievalQuery,
        mode: Literal["body_only", "context_and_body"],
        eligible_snapshot_ids: tuple[str, ...] | None = None,
        eligible_chunk_ids: tuple[str, ...] | None = None,
        match: Literal["all", "any"] = "all",
    ) -> tuple[DocumentChunkV3, ...]:
        """Retrieve after the caller has verified this immutable build once.

        ``match="any"`` ranks passages holding any query term (question retrieval, #1501); reports keep ``"all"``.
        """

        if eligible_snapshot_ids == () or eligible_chunk_ids == ():
            return ()
        expression = fts_match_expression(query, match=match)
        weights = (0.0, 1.0) if mode == "body_only" else (1.0, 1.0)
        if mode == "body_only":
            expression = f"body : ({expression})"
        where = (
            "application_document_chunk_v3_fts MATCH ? "
            "AND application_document_chunk_v3.build_id = ?"
        )
        parameters: list[object] = [expression, build_id]
        if eligible_snapshot_ids is not None:
            placeholders = ",".join("?" for _ in eligible_snapshot_ids)
            where += (
                " AND application_document_chunk_v3.snapshot_id IN "
                f"({placeholders})"
            )
            parameters.extend(eligible_snapshot_ids)
        if eligible_chunk_ids is not None:
            placeholders = ",".join("?" for _ in eligible_chunk_ids)
            where += (
                " AND application_document_chunk_v3.chunk_id IN "
                f"({placeholders})"
            )
            parameters.extend(eligible_chunk_ids)
        parameters.extend((weights[0], weights[1], query.result_limit))
        rows = self.connection.execute(
            "SELECT application_document_chunk_v3.chunk_json "
            "FROM application_document_chunk_v3_fts "
            "JOIN application_document_chunk_v3 USING(build_id, chunk_id) "
            f"WHERE {where} "
            "ORDER BY bm25(application_document_chunk_v3_fts, ?, ?) ASC, "
            "application_document_chunk_v3.chunk_id ASC LIMIT ?",
            parameters,
        ).fetchall()
        return tuple(DocumentChunkV3.model_validate_json(row[0]) for row in rows)

    def list_build_ids(self) -> tuple[str, ...]:
        return tuple(
            row[0]
            for row in self.connection.execute(
                "SELECT build_id FROM application_document_index_build_v3 ORDER BY ordinal"
            ).fetchall()
        )
