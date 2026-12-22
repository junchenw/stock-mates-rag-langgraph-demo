"""Test builders moved out of src (#1205)."""
from __future__ import annotations

from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS

# The shipped OpenAI embedding model's pricing; tests name it explicitly (the product has no default).
OPENAI_PRICING = EMBEDDING_MODELS["openai/text-embedding-3-small"].pricing
