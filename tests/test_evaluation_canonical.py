from __future__ import annotations

import pytest

from stock_mates.evaluation.canonical import canonical_json_bytes_v1


def test_canonical_json_preserves_unicode_null_and_tuple_order() -> None:
    assert canonical_json_bytes_v1(
        {"z": None, "composed": "é", "decomposed": "e\u0301", "items": (2, 1)}
    ) == (
        b'{"composed":"\xc3\xa9","decomposed":"e\xcc\x81",'
        b'"items":[2,1],"z":null}'
    )


@pytest.mark.parametrize("value", [1.5, float("nan"), float("inf"), -float("inf")])
def test_canonical_json_rejects_every_float(value: float) -> None:
    with pytest.raises(ValueError, match="unsupported canonical JSON value"):
        canonical_json_bytes_v1({"value": value})


def test_measurement_denominator_must_be_positive() -> None:
    from stock_mates.evaluation.contracts import RationalMeasurementV1

    assert RationalMeasurementV1(numerator=1, denominator=2).denominator == 2
    with pytest.raises(ValueError, match="denominator must be positive"):
        RationalMeasurementV1(numerator=1, denominator=0)
