"""Bounded, create-only dense index operations. No provider construction on import."""
from __future__ import annotations

import hashlib
import math
import sqlite3
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from pydantic import Field

from stock_mates.retrieval.dense_contracts import (
    EmbeddingCallAccountingV1, FrozenDenseModel, digest, embedding_totals, input_token_ceiling,
    normalized_vector, profile_for_pricing, render_document,
)
from stock_mates.retrieval.artifact_publication import (
    json_bytes, publish_file, read_record, write_bytes,
)


class MaterializationLimitsV1(FrozenDenseModel):
    max_calls: int = Field(gt=0, strict=True)
    max_input_tokens: int = Field(gt=0, strict=True)
    max_cost_micro_usd: int = Field(gt=0, strict=True)
    max_elapsed_seconds: int = Field(gt=0, strict=True)
    max_memory_bytes: int = Field(gt=0, strict=True)
    max_storage_bytes: int = Field(gt=0, strict=True)
    requests_per_minute: int = Field(gt=0, strict=True)
    tokens_per_minute: int = Field(gt=0, strict=True)
    minimum_dispatch_interval_seconds: int = Field(gt=0, strict=True)


def sha256_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_state(database):
    database = Path(database)
    if any(Path(str(database) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("dense_source_sidecars_present")
    return sha256_file(database)


def load_source(database, spec):
    """Verify an exact immutable database and reconstruct the product binding."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import NullPool
    from stock_mates.research.ranked_corpus import load_ranked_corpus

    if source_state(database) != spec.database_sha256:
        raise ValueError("dense_source_identity_mismatch")

    def connect():
        connection = sqlite3.connect(Path(database).as_uri() + "?mode=ro&immutable=1", uri=True)
        connection.execute("PRAGMA query_only=ON")
        if connection.execute("PRAGMA query_only").fetchone() != (1,):
            connection.close()
            raise ValueError("dense_source_not_read_only")
        return connection

    engine = create_engine("sqlite://", creator=connect, poolclass=NullPool)
    try:
        with Session(engine) as session:
            root = spec.inventory
            actual, chunks, _, _, _ = load_ranked_corpus(
                session=session, build_id=root.build_id, cik=root.subject_id,
                cutoff_at=root.cutoff_at, decision=root.approved_scope.policy_decision,
            )
            if actual != root:
                raise ValueError("dense_source_binding_mismatch")
            approved = {item.chunk_id for item in root.candidates}
            rendered = {c.chunk_id: render_document(c.context, c.body)
                        for c in chunks if c.chunk_id in approved}
    finally:
        engine.dispose()
    if source_state(database) != spec.database_sha256:
        raise ValueError("dense_source_changed")
    return rendered


def rendered_digests(rendered):
    return {key: digest("dense-document-input.v1", text) for key, text in sorted(rendered.items())}


def write_record(path, payload):
    """Preserve the materialization seam while sharing atomic publication."""
    write_bytes(path, json_bytes(payload), publisher=publish_file)


@dataclass
class Dispatch:
    spec: object
    destination: Path
    adapter: object
    clock: object
    sleep: object
    started: float

    def __post_init__(self):
        self.history = []
        self.reserved_tokens = 0
        self.count = 0
        # The spec's approved pricing names its profile (#1121); an OpenAI spec names its OpenAI profile the same way.
        self.profile = profile_for_pricing(self.spec.pricing)

    def check_time(self, reserve=0):
        if self.clock() - self.started + reserve > self.spec.limits.max_elapsed_seconds:
            raise ValueError("dense_elapsed_limit_exceeded")
        if sum(p.stat().st_size for p in self.destination.iterdir() if p.is_file()) > self.spec.limits.max_storage_bytes:
            raise ValueError("dense_storage_limit_exceeded")

    def call(self, phase, inputs, identities):
        # A local server also counts the profile's prefix, NFC growth and added tokens (#1121);
        # the intent's ceiling records them. OpenAI's ceiling is the bytes, so its intents are unchanged.
        tokens = sum(input_token_ceiling(self.profile, text) for text in inputs)
        limits = self.spec.limits
        cost = Fraction((self.reserved_tokens + tokens) * self.spec.pricing.micro_usd_per_million_tokens, 1_000_000)
        if (self.count + 1 > limits.max_calls or self.reserved_tokens + tokens > limits.max_input_tokens
            or cost > limits.max_cost_micro_usd or tokens > limits.tokens_per_minute):
            raise ValueError("dense_dispatch_budget_exceeded")
        while True:
            now = self.clock()
            recent = [(t, n) for t, n in self.history if now - t < 60]
            delay = max(0, self.history[-1][0] + limits.minimum_dispatch_interval_seconds - now) if self.history else 0
            if len(recent) >= limits.requests_per_minute or sum(n for _, n in recent) + tokens > limits.tokens_per_minute:
                delay = max(delay, recent[0][0] + 60 - now)
            self.check_time(delay + 60)
            if delay <= 0:
                break
            self.sleep(min(delay, 60))
        self.count += 1
        self.reserved_tokens += tokens
        call_id = digest("dense-materialization-call.v1", (self.spec.spec_digest, self.count, phase, identities))
        intent = {
            "schema_version": "dense-dispatch-intent.v1", "ordinal": self.count,
            "operation_id": call_id, "phase": phase, "input_digests": identities,
            "spec_digest": self.spec.spec_digest, "profile_digest": self.profile.profile_digest,
            "input_token_ceiling": tokens,
            "cost_ceiling_micro_usd": math.ceil(Fraction(tokens * self.spec.pricing.micro_usd_per_million_tokens, 1_000_000)),
        }
        stem = f"call-{self.count:06d}"
        write_record(self.destination / (stem + ".intent.json"), intent)
        # Intent is durable before the adapter can dispatch. An interrupted call
        # lacking a durable receipt remains unknown even if no bytes were sent.
        dispatched = self.clock()
        self.history.append((dispatched, tokens))
        records = []
        def receipt(record):
            if records:
                raise ValueError("dense_duplicate_call_receipt")
            records.append(record)
            write_record(self.destination / (stem + ".receipt.json"), {
                "schema_version": "dense-dispatch-receipt.v1",
                "intent_digest": digest("dense-dispatch-intent.v1", intent),
                "elapsed_seconds": self.clock() - dispatched,
                "accounting": record.model_dump(mode="json"),
            })
        vectors = self.adapter.embed(tuple(inputs), operation_id=call_id,
                                     input_digests=tuple(identities), accounting_sink=receipt)
        if len(records) != 1:
            raise ValueError("dense_call_accounting_unknown")
        r = records[0]
        if (r.operation_id != call_id or r.query_digests != tuple(identities)
            or r.profile_digest != self.profile.profile_digest or r.pricing != self.spec.pricing
            or r.outcome != "succeeded" or r.provider_attempt_count != 1
            or r.input_tokens is None or r.input_tokens > tokens):
            raise ValueError("dense_call_accounting_invalid")
        if len(vectors) != len(inputs):
            raise ValueError("dense_vector_count_mismatch")
        for vector in vectors:
            normalized_vector(vector, self.profile.dimensions)
        self.check_time()
        return vectors


def operation_accounting(directory):
    """Read-only interruption diagnosis. Absence of a receipt never means zero."""
    records, unknown, ledger = [], [], []
    intents = sorted(directory.glob("call-*.intent.json"))
    expected_receipts = {p.name.replace(".intent.json", ".receipt.json") for p in intents}
    if any(p.name not in expected_receipts for p in directory.glob("call-*.receipt.json")):
        raise ValueError("dense_orphan_call_receipt")
    for path in intents:
        intent = read_record(path)
        receipt_path = path.with_name(path.name.replace(".intent.json", ".receipt.json"))
        if not receipt_path.exists():
            unknown.append(intent["operation_id"])
            ledger.append((intent, None))
            continue
        receipt = read_record(receipt_path)
        ledger.append((intent, receipt))
        if receipt["intent_digest"] != digest("dense-dispatch-intent.v1", intent):
            raise ValueError("dense_receipt_identity_mismatch")
        record = EmbeddingCallAccountingV1.model_validate(receipt["accounting"])
        if (record.operation_id != intent["operation_id"]
            or record.query_digests != tuple(intent["input_digests"])
            or record.profile_digest != intent["profile_digest"]):
            raise ValueError("dense_receipt_identity_mismatch")
        records.append(record)
    totals = embedding_totals(tuple(records))
    if unknown:
        totals.update(calls=None, attempts=None, input_tokens=None, cost_numerator=None, cost_denominator=None)
    return {"intents": len(intents), "receipts": len(records), "unknown_operations": unknown,
            "ledger_digest": digest("dense-dispatch-ledger.v1", ledger), "observed": totals}
