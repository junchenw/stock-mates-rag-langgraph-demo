"""Frozen contracts for the generic evaluation lifecycle."""

from __future__ import annotations

from typing import Literal, TypeAlias

from pydantic import field_validator

from stock_mates.evaluation.canonical import FrozenEvaluationModel


class RationalMeasurementV1(FrozenEvaluationModel):
    numerator: int
    denominator: int

    @field_validator("denominator")
    @classmethod
    def _positive_denominator(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("measurement denominator must be positive")
        return value


class AvailableMeasurementV1(FrozenEvaluationModel):
    availability: Literal["available"]
    value: RationalMeasurementV1
    unit: str


class UnavailableMeasurementV1(FrozenEvaluationModel):
    availability: Literal["unavailable"]
    unit: str
    reason_code: str


EvaluationMeasurementV1: TypeAlias = AvailableMeasurementV1 | UnavailableMeasurementV1
