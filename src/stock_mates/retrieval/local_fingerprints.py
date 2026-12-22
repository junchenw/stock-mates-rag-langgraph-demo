"""Reference vectors that pin how each approved local profile embeds (#1121).

The weights sha256 cannot see server flags. Preflight embeds FINGERPRINT_PROBE as a
document (the profile's renderer and normalization applied) and compares the first
FINGERPRINT_COMPONENTS of the L2-normalized vector with the pinned values below, so a
server started with the wrong pooling, or a wrong prefix, build or head, refuses.
Values were captured once on llama.cpp b12110-cd959bae9 (Metal) during the #1121 rehearsal;
there a server with the other pooling scored 0.885 (Voyage) and 0.600 (Qwen3).

After a llama.cpp upgrade, `stock-mates-embedding-repin` may add a per-machine pin for
the new build to PIN_FILE under the external artifacts root (outside Git). Preflight uses
it only for the exact weights and build it names, and only while it stays within
REPIN_MIN_COSINE of the shipped pin; a server started with the wrong pooling scores far
below that and also fails the sanity triples.
"""
import json
import math
from pathlib import Path

from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS, FINGERPRINT_COMPONENTS, digest
FINGERPRINT_PROBE = "Stock Mates embedding probe: a few customers account for most revenue."
FINGERPRINT_MIN_COSINE = 0.999
# A rendered chunk at the chunker's bound (2,000 context bytes, a blank line, 2,000 body bytes; checked against
# document_index_v3 by a test), of digits: both approved tokenizers give a digit one token, the densest text there is.
# Preflight embeds it so a server whose --ubatch-size is too small refuses before any preparation (#1160). It is the
# worst case the chunker could produce (about 4,000 tokens), stricter than any real chunk (1,847 at most below): the
# the documented flags (docs/development/configuration.md: --ubatch-size 8704, or 8448) satisfy it, and a smaller ubatch is refused even if real chunks fit.
CHUNK_PROBE_TEXT = ("0123456789" * 401)[:4002]
# Above the most tokens a real chunk has: 1,847, measured with the Voyage tokenizer over all 41,555 unique chunks of
# 71 retained builds (rendered bytes at most 2,629; the 99.9th percentile is 1,322 tokens).
CHUNK_PROBE_MIN_TOKENS = 2048

# The shipped pins are catalog data (llm/embedding_profiles.json, #1181), keyed by the recorded model.
FINGERPRINTS = {entry.profile.model: entry.fingerprint for entry in EMBEDDING_MODELS.values() if entry.provider == "local"}


# Per-machine pins (#1121), relative to the external artifacts root.
PIN_FILE = "models/embedding-pins.json"
PIN_SCHEMA = "embedding-pins.v1"
# Well above the wrong-pooling scores (0.885, 0.600) and below build-to-build drift.
REPIN_MIN_COSINE = 0.98
# Re-pinning also requires every query to rank its own passage first among all 20
# passages, by at least the model's catalog floor: half the smallest margin measured on b12110
# (Voyage 0.090, Qwen3 0.098). The wrong pooling ranked 7/10 (Voyage) and 8/10 (Qwen3) there.
SANITY_MARGIN_FLOORS = {entry.profile.model: entry.sanity_margin_floor
                        for entry in EMBEDDING_MODELS.values() if entry.provider == "local"}
# Generic query, supporting passage and distractor; no real company.
SANITY_TRIPLES = (
    ("What risks does the company face from customer concentration?",
     "A small number of customers accounted for 62% of our net revenue in fiscal 2025, and the loss of any one of them could materially harm our results.",
     "We lease our headquarters of approximately 120,000 square feet under a lease that expires in 2031."),
    ("How is the company funding its capital expenditures and what is its liquidity position?",
     "As of year end we held 4.2 billion in cash and marketable securities and believe this, together with operating cash flow, is sufficient to fund capital expenditures for at least the next twelve months.",
     "The Board of Directors has adopted a Code of Business Conduct and Ethics that applies to all directors, officers and employees."),
    ("What legal proceedings could materially affect the company?",
     "In March, a putative class action was filed alleging violations of Sections 10(b) and 20(a) of the Exchange Act; we intend to defend vigorously and cannot estimate the possible loss.",
     "Revenue from our cloud segment increased 28% year over year driven by higher consumption."),
    ("How exposed is the company to foreign currency and interest rate changes?",
     "A hypothetical 10% adverse change in foreign exchange rates would have reduced our operating income by approximately 310 million; a 100 basis point rise in rates would lower the fair value of our fixed-income portfolio by 85 million.",
     "Our employees are not represented by a labor union and we consider our employee relations to be good."),
    ("What are the company's key supply chain dependencies?",
     "We depend on a single foundry partner to manufacture substantially all of our advanced chips, and any disruption there would delay product shipments.",
     "We recognize revenue from subscriptions ratably over the contract term beginning when the service is made available."),
    ("What drove changes in gross margin?",
     "Gross margin declined 210 basis points to 41.3% primarily due to higher freight costs, product mix shifts toward lower-margin hardware, and inventory write-downs of 64 million.",
     "Item 4. Mine Safety Disclosures. Not applicable."),
    ("Does the company have material debt maturities or covenants?",
     "Our credit agreement requires a maximum net leverage ratio of 3.5x and 1.5 billion of senior notes mature in 2027, which we intend to refinance.",
     "Our common stock trades on a national securities exchange under the symbol shown on the cover page."),
    ("What cybersecurity risks and incidents has the company disclosed?",
     "In the third quarter we identified unauthorized access to a subset of our systems; we engaged forensic experts and notified law enforcement, and have incurred 18 million in response costs.",
     "Depreciation is computed using the straight-line method over estimated useful lives of three to seven years."),
    ("How is the company affected by regulation and antitrust scrutiny?",
     "Regulators opened a formal investigation into our app store practices, and an adverse decision could result in fines of up to 10% of global revenue.",
     "Holders of record of our common stock as of the filing date numbered approximately 1,800."),
    ("What is the company's share repurchase and dividend policy?",
     "During fiscal 2025 we repurchased 41 million shares for 6.1 billion and the Board declared a quarterly dividend of 0.25 per share.",
     "We own and operate three manufacturing facilities located in two states and one other country."),
)


def cosine(a, b) -> float:
    dot = math.fsum(x * y for x, y in zip(a, b, strict=True))
    norms = math.sqrt(math.fsum(x * x for x in a)) * math.sqrt(math.fsum(y * y for y in b))
    return dot / norms if norms else 0.0


def pin_digest(vector) -> str:
    return digest("embedding-pin.v1", [float(v) for v in vector])


def pin_key(profile, runtime_build: str) -> str:
    return f"{profile.weights_sha256}:{runtime_build}"


def read_pins(root) -> dict:
    """The per-machine pin file's entries; none when absent. A malformed file refuses."""
    path = Path(root) / PIN_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_bytes())
        if type(data) is not dict or data.get("schema_version") != PIN_SCHEMA or type(data.get("pins")) is not dict:
            raise ValueError
    except (OSError, ValueError):
        raise ValueError("dense_local_pin_invalid") from None
    return data["pins"]


def reference_pin(root, profile, runtime_build: str):
    """The vector preflight compares with, and its source: the machine pin for exactly this
    weights file and build if one exists, else the shipped pin."""
    shipped = FINGERPRINTS[profile.model]
    entry = read_pins(root).get(pin_key(profile, runtime_build)) if root is not None else None
    if entry is None:
        return shipped, {"source": "shipped", "digest": pin_digest(shipped)}
    vector = entry.get("vector") if type(entry) is dict else None
    if (type(vector) is not list or len(vector) != FINGERPRINT_COMPONENTS
            or any(type(v) is not float or not math.isfinite(v) for v in vector)
            or entry.get("model") != profile.model or entry.get("weights_sha256") != profile.weights_sha256
            or entry.get("runtime_build") != runtime_build
            or cosine(vector, shipped) < REPIN_MIN_COSINE):
        raise ValueError("dense_local_pin_invalid")
    return tuple(vector), {"source": "machine", "digest": pin_digest(vector)}
