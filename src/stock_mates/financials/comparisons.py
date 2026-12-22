from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from stock_mates.storage.models import AnnualFundamentalObservationRow


CALCULATION_VERSION = "annual-financial-comparison.v1"


@dataclass(frozen=True)
class AnnualFinancialObservation:
    observation_id: str
    metric: str
    value: str
    unit: str


@dataclass(frozen=True)
class AnnualFinancialComparison:
    comparison_id: str
    current_observation_id: str
    prior_observation_id: str
    absolute_change: str
    percentage_change: str | None


@dataclass(frozen=True)
class AnnualFinancialSeries:
    calculation_version: str
    observations: tuple[AnnualFinancialObservation, ...]
    comparisons: tuple[AnnualFinancialComparison, ...]
    warnings: tuple[str, ...]


def build_annual_financial_series(
    rows: list[AnnualFundamentalObservationRow],
) -> AnnualFinancialSeries:
    observations = tuple(
        AnnualFinancialObservation(
            observation_id=row.observation_id,
            metric=row.metric,
            value=_canonical_decimal(_row_value(row)),
            unit=row.unit,
        )
        for row in rows
    )
    comparisons: list[AnnualFinancialComparison] = []
    warnings: list[str] = []
    for current, prior in zip(rows, rows[1:]):
        current_value = _row_value(current)
        prior_value = _row_value(prior)
        absolute_change = _canonical_decimal(current_value - prior_value)
        percentage_change = None
        if current_value > 0 and prior_value > 0:
            percentage_change = format(
                ((current_value - prior_value) / prior_value * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                ".2f",
            )
        else:
            warnings.append("percentage_change_not_meaningful")
        identity = {
            "calculation_version": CALCULATION_VERSION,
            "current_observation_id": current.observation_id,
            "prior_observation_id": prior.observation_id,
            "absolute_change": absolute_change,
            "percentage_change": percentage_change,
        }
        comparisons.append(
            AnnualFinancialComparison(
                comparison_id=hashlib.sha256(
                    json.dumps(identity, sort_keys=True, separators=(",", ":")).encode(
                        "utf-8"
                    )
                ).hexdigest(),
                current_observation_id=current.observation_id,
                prior_observation_id=prior.observation_id,
                absolute_change=absolute_change,
                percentage_change=percentage_change,
            )
        )
    return AnnualFinancialSeries(
        calculation_version=CALCULATION_VERSION,
        observations=observations,
        comparisons=tuple(comparisons),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def _row_value(row: AnnualFundamentalObservationRow) -> Decimal:
    return Decimal(json.loads(row.observation_json)["value"])


def _canonical_decimal(value: Decimal) -> str:
    return format(value, "f")
