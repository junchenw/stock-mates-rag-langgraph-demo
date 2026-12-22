from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from stock_mates.research.canonical import (
    canonical_json_bytes_v1,
    canonical_json_digest_v1,
    format_canonical_utc_timestamp_v1,
    load_canonical_json_v1,
    parse_canonical_utc_timestamp_v1,
)


def test_canonical_json_bytes_are_compact_sorted_utf8_and_preserve_nulls() -> None:
    assert canonical_json_bytes_v1(
        {"z": None, "label": "café", "items": [True, 2, "e\u0301"]}
    ) == b'{"items":[true,2,"e\xcc\x81"],"label":"caf\xc3\xa9","z":null}'


def test_canonical_json_bytes_rejects_python_tuple_as_a_non_json_array() -> None:
    with pytest.raises(ValueError, match="unsupported canonical JSON value: tuple"):
        canonical_json_bytes_v1({"items": (1, 2)})  # type: ignore[dict-item]


@pytest.mark.parametrize(
    "value",
    [
        1.5,
        float("nan"),
        float("inf"),
        -float("inf"),
        Decimal("1"),
        Path("artifact.json"),
        date(2026, 8, 26),
        object(),
        {1: "not-a-string-key"},
    ],
)
def test_canonical_json_bytes_reject_unsupported_values(value: object) -> None:
    with pytest.raises(ValueError, match="unsupported canonical JSON|keys must be strings"):
        canonical_json_bytes_v1({"value": value})


@pytest.mark.parametrize(
    "raw, message",
    [
        (b'{"a":1,"a":2}', "duplicate JSON object key"),
        (b'{"b":2,"a":1}', "not canonical JSON"),
        (b'{"a":1 }', "not canonical JSON"),
        (b'{"value":1.0}', "unsupported canonical JSON number"),
        (b'{"value":NaN}', "unsupported canonical JSON number"),
        (b'{"value":Infinity}', "unsupported canonical JSON number"),
        (b'{"value":1} trailing', "canonical JSON is invalid"),
        (b'\xef\xbb\xbf{"value":1}', "must not contain a BOM"),
        (b'{"value":"\xff"}', "must be UTF-8"),
        (b'{"label":"caf\\u00e9"}', "not canonical JSON"),
    ],
)
def test_canonical_json_load_rejects_corruption_and_noncanonical_bytes(
    raw: bytes, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        load_canonical_json_v1(raw)


def test_canonical_json_load_requires_bytes_and_round_trips_exactly() -> None:
    raw = canonical_json_bytes_v1(
        {"items": [None, False, 3], "nested": {"label": "東京"}}
    )

    assert canonical_json_bytes_v1(load_canonical_json_v1(raw)) == raw

    with pytest.raises(TypeError, match="must be bytes"):
        load_canonical_json_v1(raw.decode("utf-8"))  # type: ignore[arg-type]


def test_canonical_utc_timestamp_formats_aware_values_at_microsecond_precision() -> None:
    offset = timezone(timedelta(hours=10))

    assert format_canonical_utc_timestamp_v1(
        datetime(2026, 8, 26, 12, 34, 56, 7, tzinfo=offset)
    ) == "2026-08-26T02:34:56.000007Z"


def test_canonical_utc_timestamp_rejects_naive_and_noncanonical_values() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        format_canonical_utc_timestamp_v1(datetime(2026, 8, 26, 2, 34, 56))

    invalid = (
        "2026-08-26T02:34:56Z",
        "2026-08-26T02:34:56.000007+00:00",
        "2026-08-26T12:34:56.000007+10:00",
        "2026-08-26 02:34:56.000007Z",
        "2026-08-26T02:34:56.000007z",
    )
    for value in invalid:
        with pytest.raises(ValueError, match="canonical UTC timestamp"):
            parse_canonical_utc_timestamp_v1(value)


def test_canonical_utc_timestamp_parse_round_trips_exactly() -> None:
    value = "2026-08-26T02:34:56.000007Z"

    parsed = parse_canonical_utc_timestamp_v1(value)

    assert parsed == datetime(2026, 8, 26, 2, 34, 56, 7, tzinfo=UTC)
    assert format_canonical_utc_timestamp_v1(parsed) == value


def test_canonical_digest_uses_ascii_domain_nul_and_canonical_bytes() -> None:
    value = {"label": "café", "missing": None}

    assert canonical_json_digest_v1("narrative-plan.v1", value) == hashlib.sha256(
        b"narrative-plan.v1\0{\"label\":\"caf\xc3\xa9\",\"missing\":null}"
    ).hexdigest()

    for domain in ("", " padded", "padded ", "contains\x00nul", "café"):
        with pytest.raises(ValueError, match="digest domain"):
            canonical_json_digest_v1(domain, value)


def test_research_codec_does_not_depend_on_evaluation_or_permissive_stringification() -> None:
    source = Path("src/stock_mates/research/canonical.py").read_text(encoding="utf-8")

    assert "stock_mates.evaluation" not in source
    assert "default=str" not in source
