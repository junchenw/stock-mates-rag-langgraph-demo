"""Narrow OpenAI and local llama.cpp embedding execution; transport is injected only for offline tests."""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path
from typing import Callable

import httpx

from stock_mates.retrieval.dense_contracts import (
    OPENAI_PROFILES, LOCAL_PRICINGS, LOCAL_PROFILES, end_of_text_piece, max_batch_inputs,
    BoundQueryVectorV1, DenseQueryV1, EmbeddingCallAccountingV1, EmbeddingPricingV1, DenseUnavailable,
    context_tokens, digest, normalized_vector, profile_for_pricing, render_query, settings_embedding, validate_input,
    vector_bytes,
    model_file, wire_document,
)
from stock_mates.retrieval.local_fingerprints import (
    CHUNK_PROBE_MIN_TOKENS, CHUNK_PROBE_TEXT, FINGERPRINT_COMPONENTS, FINGERPRINT_MIN_COSINE, FINGERPRINT_PROBE,
    cosine, reference_pin,
)


logger = logging.getLogger(__name__)


class OpenAIEmbeddingAdapter:
    def __init__(self, settings, *, transport: httpx.BaseTransport | None = None,
                 pricing: EmbeddingPricingV1):
        from openai import OpenAI

        try:
            profile = profile_for_pricing(pricing)
        except ValueError:
            profile = None
        if not settings.openai_api_key or profile not in OPENAI_PROFILES or pricing.model != profile.model:
            raise ValueError("embedding_configuration_invalid")
        self.profile = profile
        # Attempts are counted per thread: a call, its transport attempts and its accounting
        # all run on the calling thread, so concurrent report runs never count each other's (#1028).
        self._counts = threading.local()
        self._operations = 0
        self._operations_lock = threading.Lock()
        self.pricing = pricing
        owner = self
        delegate = transport or httpx.HTTPTransport(retries=0)

        class CountingTransport(httpx.BaseTransport):
            def handle_request(self, request):
                owner._counts.attempts = owner._thread_attempts() + 1
                return delegate.handle_request(request)

            def close(self):
                delegate.close()

        self._client = OpenAI(
            api_key=settings.openai_api_key.get_secret_value(), max_retries=0,
            timeout=60.0,
            http_client=httpx.Client(transport=CountingTransport(), timeout=60.0,
                                    follow_redirects=False, trust_env=False),
        )

    def _thread_attempts(self):
        return getattr(self._counts, 'attempts', 0)

    def close(self):
        self._client.close()

    def embed(self, inputs: tuple[str, ...], *, operation_id: str,
              input_digests: tuple[str, ...],
              accounting_sink: Callable[[EmbeddingCallAccountingV1], None]):
        """One bounded query/document batch. Caller owns rendering and authority."""
        if not inputs or len(inputs) > max_batch_inputs(self.profile) or len(inputs) != len(input_digests):
            raise ValueError("embedding_batch_invalid")
        for text in inputs:
            validate_input(text)
        start = self._thread_attempts()
        tokens = None
        outcome, code = "failed", "embedding_transport_failed"
        try:
            response = self._client.embeddings.create(
                model=self.profile.model, dimensions=self.profile.dimensions,
                encoding_format="float", input=list(inputs),
            )
            usage = getattr(response, "usage", None)
            reported = getattr(usage, "prompt_tokens", None)
            if type(reported) is int and reported >= 0:
                tokens = reported
            code = "embedding_response_invalid"
            if response.model != self.profile.model or len(response.data) != len(inputs):
                raise ValueError(code)
            rows = {}
            for item in response.data:
                if type(item.index) is not int or item.index not in range(len(inputs)) or item.index in rows:
                    raise ValueError(code)
                rows[item.index] = normalized_vector(item.embedding, self.profile.dimensions, normalize=True)
            vectors = tuple(rows[i] for i in range(len(inputs)))
            outcome, code = "succeeded", "ok"
            return vectors
        except Exception:
            raise DenseUnavailable(code) from None
        finally:
            accounting_sink(EmbeddingCallAccountingV1(
                operation_id=operation_id, query_digests=input_digests,
                profile_digest=self.profile.profile_digest,
                provider_attempt_count=self._thread_attempts() - start, input_tokens=tokens,
                outcome=outcome, code=code, pricing=self.pricing,
            ))

    def embed_queries(self, queries: tuple[DenseQueryV1, ...], *, accounting_sink):
        # Preflight every batch before the first dispatch. No partial vectors escape.
        for query in queries:
            if query.profile != self.profile:
                raise ValueError("embedding_profile_unsupported")
            validate_input(query.objective)
        output = []
        size = max_batch_inputs(self.profile)
        for offset in range(0, len(queries), size):
            batch = queries[offset:offset + size]
            identities = tuple(q.query_digest for q in batch)
            with self._operations_lock:
                self._operations += 1
                operation = self._operations
            vectors = self.embed(
                tuple(q.objective for q in batch), input_digests=identities,
                operation_id=digest("embedding-operation.v1", (identities, operation)),
                accounting_sink=accounting_sink,
            )
            for query, vector in zip(batch, vectors, strict=True):
                output.append(BoundQueryVectorV1(
                    query_digest=query.query_digest, profile_digest=query.profile.profile_digest,
                    values=vector, vector_digest=hashlib.sha256(vector_bytes(vector)).hexdigest(),
                ))
        return tuple(output)


LOCAL_TIMEOUT_SECONDS = 300.0
_LOOPBACK = {"127.0.0.1", "::1"}
_SHA256_MEMO: dict = {}
_SHA256_LOCK = threading.Lock()


def _file_sha256(path: Path) -> str:
    """SHA-256 of a model file, computed once per process for an unchanged file."""
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ino)
    with _SHA256_LOCK:
        if key not in _SHA256_MEMO:
            value = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1 << 24), b""):
                    value.update(block)
            _SHA256_MEMO[key] = value.hexdigest()
        return _SHA256_MEMO[key]


def local_model_path(settings, profile) -> Path:
    """The configured GGUF file, else the profile's default; absolute or relative to the external root."""
    configured = getattr(settings, "local_embedding_model_path", None) or model_file(profile)
    if configured is None:
        raise ValueError("dense_local_configuration_invalid")
    path = Path(configured)
    if not path.is_absolute():
        root = getattr(settings, "external_artifacts_root", None)
        if root is None or ".." in path.parts:
            raise ValueError("dense_local_configuration_invalid")
        path = Path(root) / path
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("dense_local_configuration_invalid") from None
    if not path.is_file():
        raise ValueError("dense_local_configuration_invalid")
    return path


class LocalEmbeddingAdapter:
    """Embeddings from an owner-run llama-server on loopback (#1121), one approved local profile.

    Same interface as the OpenAI adapter. Construction runs the preflight (server model
    path, weights sha256, context size, added tokens, and a fingerprint probe that also
    gives the dimensions) before any embedding, so a wrong or stopped server refuses
    before a preparation dispatches or a run pays. The adapter applies the profile's
    prefixes and normalization; callers pass base chunks and objectives.
    """

    def __init__(self, settings, *, transport: httpx.BaseTransport | None = None,
                 profile=None, pricing: EmbeddingPricingV1 | None = None, check_pin: bool = True):
        # check_pin=False is only for stock-mates-embedding-repin, which applies its own guards.
        if profile is None:
            profile, selected = settings_embedding(settings)
            pricing = pricing or selected
        if profile not in LOCAL_PROFILES or pricing != LOCAL_PRICINGS[profile.model]:
            raise ValueError("embedding_configuration_invalid")
        try:
            url = httpx.URL(getattr(settings, "local_embedding_url", None) or "")
        except (httpx.InvalidURL, TypeError):
            raise ValueError("dense_local_configuration_invalid") from None
        if (url.scheme != "http" or url.host not in _LOOPBACK or url.userinfo or url.query
                or url.path not in ("", "/") or url.port is None):
            raise ValueError("dense_local_configuration_invalid")
        model_path = local_model_path(settings, profile)
        self._external_root = getattr(settings, "external_artifacts_root", None)
        self._check_pin = check_pin
        self.profile = profile
        self.pricing = pricing
        self._counts = threading.local()
        self._operations = 0
        self._operations_lock = threading.Lock()
        owner = self
        delegate = transport or httpx.HTTPTransport(retries=0)

        class CountingTransport(httpx.BaseTransport):
            def handle_request(self, request):
                owner._counts.attempts = owner._thread_attempts() + 1
                return delegate.handle_request(request)

            def close(self):
                delegate.close()

        self._client = httpx.Client(base_url=str(url).rstrip("/"), transport=CountingTransport(),
                                    timeout=LOCAL_TIMEOUT_SECONDS, follow_redirects=False, trust_env=False)
        try:
            self.runtime_build = self._preflight(model_path)
        except BaseException:
            self._client.close()
            raise

    def _thread_attempts(self):
        return getattr(self._counts, "attempts", 0)

    def close(self):
        self._client.close()

    def _get(self, path, code, payload=None):
        try:
            response = (self._client.get(path) if payload is None else self._client.post(path, json=payload))
            if response.status_code != 200:
                raise ValueError
            body = response.json()
        except Exception:
            raise ValueError(code) from None
        if type(body) is not dict:
            raise ValueError(code)
        return body

    def _preflight(self, model_path: Path) -> str:
        props = self._get("/props", "dense_local_server_unavailable")
        reported = props.get("model_path")
        try:
            same = type(reported) is str and Path(reported).resolve() == model_path
        except (OSError, RuntimeError, ValueError):
            same = False
        if not same:
            raise ValueError("dense_local_model_mismatch")
        settings = props.get("default_generation_settings")
        context = settings.get("n_ctx") if type(settings) is dict else None
        if type(context) is not int or context < context_tokens(self.profile):
            raise ValueError("dense_local_context_too_small")
        if _file_sha256(model_path) != self.profile.weights_sha256:
            raise ValueError("dense_local_model_mismatch")
        # The tokens the server adds to every input are the profile's: none for Voyage,
        # one end-of-text for Qwen3's last-token pooling.
        pieces = {}
        for special in (False, True):
            tokens = self._get("/tokenize", "dense_local_tokenizer_mismatch",
                               {"content": "Stock Mates tokenizer probe", "add_special": special,
                                "parse_special": True, "with_pieces": True}).get("tokens")
            listed = [t.get("piece") for t in tokens if type(t) is dict] if type(tokens) is list else []
            if not tokens or len(listed) != len(tokens):
                raise ValueError("dense_local_tokenizer_mismatch")
            pieces[special] = listed
        piece = end_of_text_piece(self.profile)
        if len(pieces[True]) - len(pieces[False]) != self.profile.special_tokens or (
                piece is not None and (pieces[True][-1] != piece or pieces[True].count(piece) != 1)):
            raise ValueError("dense_local_tokenizer_mismatch")
        build = props.get("build_info")
        build = build[:128] if type(build) is str and build else "unknown"
        self.probe = self._fingerprint(build)
        self._chunk_probe()
        return build

    def _chunk_probe(self):
        """A full-size chunk must embed: llama-server reports neither its batch sizes nor its ubatch, and a too-small
        --ubatch-size fails long chunks during preparation. Like the fingerprint probe it is neither counted nor
        recorded; no receipt, index or accounting sees it."""
        text = wire_document(self.profile, CHUNK_PROBE_TEXT)
        tokens = self._get("/tokenize", "dense_local_tokenizer_mismatch",
                           {"content": text, "add_special": True, "parse_special": True}).get("tokens")
        if type(tokens) is not list or len(tokens) < CHUNK_PROBE_MIN_TOKENS:
            raise ValueError("dense_local_tokenizer_mismatch")
        try:
            response = self._client.post("/v1/embeddings", json={
                "input": [text], "model": self.profile.model, "encoding_format": "float"})
        except httpx.HTTPError:
            raise ValueError("dense_local_server_unavailable") from None
        if response.status_code in (429, 502, 503, 504):  # busy or stopping, not too small
            raise ValueError("dense_local_server_unavailable")
        if response.status_code != 200:
            raise ValueError("dense_local_batch_too_small")

    def _fingerprint(self, build):
        """Dimensions come from a real embedding, not model metadata; the vector pins pooling.

        The reference is the per-machine pin for exactly these weights and this build, else
        the shipped pin (#1121); which one is recorded with the run.
        """
        try:
            response = self._client.post("/v1/embeddings", json={
                "input": [wire_document(self.profile, FINGERPRINT_PROBE)], "model": self.profile.model,
                "encoding_format": "float"})
            values = response.json()["data"][0]["embedding"] if response.status_code == 200 else None
        except Exception:
            raise ValueError("dense_local_server_unavailable") from None
        if type(values) is not list or len(values) != self.profile.dimensions:
            raise ValueError("dense_local_dimensions_mismatch")
        try:
            vector = normalized_vector(values, self.profile.dimensions, normalize=True)
        except ValueError:
            logger.warning("dense_local_pooling_mismatch reason=vector_invalid")
            raise ValueError("dense_local_pooling_mismatch") from None
        head = vector[:FINGERPRINT_COMPONENTS]
        if not self._check_pin:
            self.pin = None
            return head
        reference, self.pin = reference_pin(self._external_root, self.profile, build)
        similarity = cosine(head, reference)
        if similarity < FINGERPRINT_MIN_COSINE:
            logger.warning("dense_local_pooling_mismatch reason=below_pin cosine=%.4f minimum=%s", similarity,
                           FINGERPRINT_MIN_COSINE)
            raise ValueError("dense_local_pooling_mismatch")
        return head

    def embed(self, inputs: tuple[str, ...], *, operation_id: str,
              input_digests: tuple[str, ...],
              accounting_sink: Callable[[EmbeddingCallAccountingV1], None]):
        """One bounded batch of rendered chunks, one request, zero retries; the profile's prefix applied."""
        return self._send(tuple(wire_document(self.profile, text) for text in self._batch(inputs, input_digests)),
                          operation_id=operation_id, input_digests=input_digests, accounting_sink=accounting_sink)

    def _batch(self, inputs, input_digests):
        if not inputs or len(inputs) > max_batch_inputs(self.profile) or len(inputs) != len(input_digests):
            raise ValueError("embedding_batch_invalid")
        return inputs

    def _send(self, inputs, *, operation_id, input_digests, accounting_sink):
        start = self._thread_attempts()
        tokens = None
        outcome, code = "failed", "embedding_transport_failed"
        try:
            try:
                response = self._client.post("/v1/embeddings", json={
                    "input": list(inputs), "model": self.profile.model,
                    "encoding_format": "float"})
            except httpx.HTTPError:
                raise ValueError(code) from None
            code = "embedding_response_invalid"
            if response.status_code != 200:
                raise ValueError(code)
            body = response.json()
            usage = body.get("usage") if type(body) is dict else None
            reported = usage.get("prompt_tokens") if type(usage) is dict else None
            if type(reported) is int and reported >= 0:
                tokens = reported
            data = body.get("data") if type(body) is dict else None
            if type(data) is not list or len(data) != len(inputs):
                raise ValueError(code)
            rows = {}
            for item in data:
                index = item.get("index") if type(item) is dict else None
                if type(index) is not int or index not in range(len(inputs)) or index in rows:
                    raise ValueError(code)
                values = item.get("embedding")
                if type(values) is not list:
                    raise ValueError(code)
                rows[index] = normalized_vector(values, self.profile.dimensions, normalize=True)
            vectors = tuple(rows[i] for i in range(len(inputs)))
            outcome, code = "succeeded", "ok"
            return vectors
        except Exception:
            raise DenseUnavailable(code) from None
        finally:
            accounting_sink(EmbeddingCallAccountingV1(
                operation_id=operation_id, query_digests=input_digests,
                profile_digest=self.profile.profile_digest,
                provider_attempt_count=self._thread_attempts() - start, input_tokens=tokens,
                outcome=outcome, code=code, pricing=self.pricing,
            ))

    def embed_queries(self, queries, *, accounting_sink):
        # Every query is preflighted before the first dispatch; no partial vectors escape.
        for query in queries:
            if query.profile != self.profile:
                raise ValueError("embedding_profile_unsupported")
            render_query(self.profile, query.objective)
        output = []
        size = max_batch_inputs(self.profile)
        for offset in range(0, len(queries), size):
            batch = queries[offset:offset + size]
            identities = tuple(q.query_digest for q in batch)
            with self._operations_lock:
                self._operations += 1
                operation = self._operations
            vectors = self._send(
                tuple(render_query(self.profile, q.objective) for q in self._batch(batch, identities)),
                input_digests=identities,
                operation_id=digest("embedding-operation.v1", (identities, operation)),
                accounting_sink=accounting_sink,
            )
            for query, vector in zip(batch, vectors, strict=True):
                output.append(BoundQueryVectorV1(
                    query_digest=query.query_digest, profile_digest=self.profile.profile_digest,
                    values=vector, vector_digest=hashlib.sha256(vector_bytes(vector)).hexdigest(),
                ))
        return tuple(output)


def embedding_adapter(settings, pricing: EmbeddingPricingV1):
    """The adapter for the approved profile an approved pricing embeds with; the model is data (#1205)."""
    profile = profile_for_pricing(pricing)
    if profile in LOCAL_PROFILES:
        return LocalEmbeddingAdapter(settings, profile=profile, pricing=pricing)
    return OpenAIEmbeddingAdapter(settings, pricing=pricing)
