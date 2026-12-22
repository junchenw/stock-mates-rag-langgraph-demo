"""stock-mates-embedding-repin: re-pin a local embedding reference vector after a llama.cpp upgrade (#1121).

Runs the full local preflight except the pin comparison (model path, weights sha256,
context, added tokens, probe dimensions) against the owner's llama-server, then refuses
unless the new probe vector stays within REPIN_MIN_COSINE of the shipped pin and the
sanity triples rank every query's passage first by the model's margin floor. Only then
does it add one entry, keyed by weights sha256 and llama.cpp build, to the per-machine
pin file under the external artifacts root. It never overwrites an entry, makes no paid
call and prints counts only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from stock_mates import file_lock
from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS, dense_query
from stock_mates.retrieval.local_fingerprints import (
    FINGERPRINTS, PIN_FILE, PIN_SCHEMA, REPIN_MIN_COSINE, SANITY_MARGIN_FLOORS, SANITY_TRIPLES, cosine,
    pin_digest, pin_key, read_pins,
)


def _parser():
    parser = argparse.ArgumentParser(prog="stock-mates-embedding-repin", description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True,
                        choices=sorted(i for i, e in EMBEDDING_MODELS.items() if e.provider == "local"))
    parser.add_argument("--model-path", help="GGUF file (default: the model's file under the external root)")
    parser.add_argument("--url", help="llama-server URL (default: STOCK_MATES_LOCAL_EMBEDDING_URL)")
    return parser


def _sanity(adapter, profile):
    """Top-1 count and smallest margin over the fixed triples, all passages competing."""
    queries = tuple(dense_query(profile=profile, request_digest="0" * 64, binding_digest="0" * 64,
                                need_id=f"sanity-{i}", objective=q) for i, (q, _p, _d) in enumerate(SANITY_TRIPLES))
    passages = tuple(t[1] for t in SANITY_TRIPLES) + tuple(t[2] for t in SANITY_TRIPLES)
    q_vectors = [v.values for v in adapter.embed_queries(queries, accounting_sink=lambda record: None)]
    p_vectors = adapter.embed(passages, operation_id="repin-sanity", input_digests=tuple(
        str(i) for i in range(len(passages))), accounting_sink=lambda record: None)
    top1, margins = 0, []
    for i, q in enumerate(q_vectors):
        scores = [cosine(q, p) for p in p_vectors]
        other = max(s for j, s in enumerate(scores) if j != i)
        top1 += scores[i] > other
        margins.append(scores[i] - other)
    return top1, min(margins)


def _write_pin(root: Path, key: str, entry: dict) -> None:
    path = root / PIN_FILE
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if not path.parent.resolve(strict=True).is_relative_to(root):
        raise ValueError("embedding_repin_destination_invalid")  # never write outside the external root
    # One writer at a time: read, merge and replace under an exclusive lock.
    with open(path.parent / ".embedding-pins.lock", "a", encoding="utf-8", newline="\n") as lock:
        file_lock.lock(lock)
        pins = read_pins(root)
        if key in pins:
            raise ValueError("embedding_repin_exists")
        payload = json.dumps({"schema_version": PIN_SCHEMA, "pins": {**pins, key: entry}}, indent=1, sort_keys=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".embedding-pins-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def run(argv, *, settings=None, transport=None) -> dict:
    args = _parser().parse_args(argv)
    if settings is None:
        from stock_mates.config import load_settings
        settings = load_settings()
    from types import SimpleNamespace
    from stock_mates.llm.embeddings import LocalEmbeddingAdapter
    entry = EMBEDDING_MODELS[args.model]
    profile = entry.profile
    configured_path = getattr(settings, "local_embedding_model_path", None)
    if getattr(settings, "embedding_model", None) != args.model:
        configured_path = None  # the configured file belongs to the other model; use this model's default
    view = SimpleNamespace(
        local_embedding_url=args.url or getattr(settings, "local_embedding_url", None),
        local_embedding_model_path=args.model_path or configured_path,
        external_artifacts_root=getattr(settings, "external_artifacts_root", None))
    try:
        if view.external_artifacts_root is None:
            raise ValueError("dense_local_configuration_invalid")
        root = Path(view.external_artifacts_root).resolve(strict=True)
        adapter = LocalEmbeddingAdapter(view, transport=transport, profile=profile,
                                        pricing=entry.pricing, check_pin=False)
        try:
            build = adapter.runtime_build
            if build == "unknown":
                raise ValueError("embedding_repin_build_unknown")
            drift = cosine(adapter.probe, FINGERPRINTS[profile.model])
            if drift < REPIN_MIN_COSINE:
                raise ValueError("embedding_repin_drift_too_large")
            top1, margin = _sanity(adapter, profile)
            if top1 != len(SANITY_TRIPLES) or margin < SANITY_MARGIN_FLOORS[profile.model]:
                raise ValueError("embedding_repin_sanity_failed")
        finally:
            adapter.close()
        vector = [float(v) for v in adapter.probe]
        _write_pin(root, pin_key(profile, build), {
            "model": profile.model, "weights_sha256": profile.weights_sha256, "runtime_build": build,
            "vector": vector, "cosine_to_shipped": round(drift, 6), "sanity_min_margin": round(margin, 6),
            "created_at": datetime.now(timezone.utc).isoformat()})
    except OSError:
        # Counts only: a filesystem failure never prints a path.
        return {"outcome": "refused", "code": "embedding_repin_write_failed"}
    except ValueError as error:  # DenseUnavailable is a ValueError
        code = str(error)
        return {"outcome": "refused", "code": code if code.startswith(("embedding_repin_", "dense_local_"))
                else "embedding_repin_failed"}
    return {"outcome": "pinned", "model": args.model, "runtime_build": build,
            "cosine_to_shipped": round(drift, 6), "sanity_top1": top1, "sanity_min_margin": round(margin, 6),
            "pin_digest": pin_digest(vector), "pin_file": PIN_FILE}


def main(argv=None) -> int:
    outcome = run(sys.argv[1:] if argv is None else argv)
    print(json.dumps(outcome, indent=1))
    return 0 if outcome["outcome"] == "pinned" else 2


if __name__ == "__main__":
    raise SystemExit(main())
