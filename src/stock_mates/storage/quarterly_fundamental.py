from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.data.schemas import QuarterlyFundamentalMetric
from stock_mates.retrieval.contracts import (
    PolicyDecision,
    PolicyReviewStatus,
    SourcePolicy,
)
from stock_mates.storage.models import QuarterlyFundamentalObservationRow


_SCHEMA_VERSION = "quarterly_fundamental_observation.v1"
_ALLOWED_TAGS = {
    "revenues": {
        "Revenues",
        "RevenuesNetOfInterestExpense",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    },
    "net_income": {"NetIncomeLoss"},
    "non_contract_revenue": {
        "RevenueNotFromContractWithCustomer",
        "RevenueNotFromContractWithCustomerExcludingInterestIncome",
    },
}


class QuarterlyFundamentalRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def save(
        self,
        metric: QuarterlyFundamentalMetric,
        *,
        source_policy: SourcePolicy,
    ) -> QuarterlyFundamentalObservationRow:
        metric = QuarterlyFundamentalMetric.model_validate(metric)
        _validate_policy(source_policy)
        _validate_metric(metric)
        observation_json = _observation_json(metric)
        source_policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        source_policy_digest = _digest(source_policy_json)
        identity_json = _identity_json(observation_json, source_policy_json)
        observation_id = _digest(identity_json)
        existing = self._session.get(
            QuarterlyFundamentalObservationRow, observation_id
        )
        if existing is not None:
            _verify_row(existing)
            return existing
        _reject_equal_rank_conflict(self._session, metric)
        row = QuarterlyFundamentalObservationRow(
            observation_id=observation_id,
            schema_version=_SCHEMA_VERSION,
            symbol=metric.symbol,
            cik=metric.cik,
            metric=metric.metric,
            taxonomy=metric.taxonomy,
            tag=metric.tag,
            unit=metric.unit,
            observation_kind=metric.observation_kind,
            fiscal_year=metric.fiscal_year,
            fiscal_period=metric.fiscal_period,
            inclusive_duration_days=metric.inclusive_duration_days,
            period_start=metric.start_date,
            period_end=metric.end_date,
            filed_date=metric.filed_date,
            accession_number=metric.accession_number,
            form_type=metric.form_type,
            observation_digest=_digest(observation_json),
            observation_json=observation_json,
            source_policy_id=source_policy.policy_id,
            source_policy_review_version=source_policy.policy_review_version,
            source_policy_digest=source_policy_digest,
            source_policy_json=source_policy_json,
            first_fetched_at=metric.metadata.fetched_at,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def list_for_symbol(self, symbol: str) -> list[QuarterlyFundamentalObservationRow]:
        rows = list(
            self._session.scalars(
                select(QuarterlyFundamentalObservationRow)
                .where(
                    QuarterlyFundamentalObservationRow.symbol
                    == symbol.strip().upper()
                )
                .order_by(
                    QuarterlyFundamentalObservationRow.period_end.desc(),
                    QuarterlyFundamentalObservationRow.filed_date.desc(),
                    QuarterlyFundamentalObservationRow.observation_id,
                )
            ).all()
        )
        for row in rows:
            _verify_row(row)
        return rows

    def list_for_symbol_and_policy(
        self,
        symbol: str,
        *,
        source_policy: SourcePolicy,
    ) -> list[QuarterlyFundamentalObservationRow]:
        _validate_policy(source_policy)
        policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        policy_digest = _digest(policy_json)
        rows = list(
            self._session.scalars(
                select(QuarterlyFundamentalObservationRow)
                .where(
                    QuarterlyFundamentalObservationRow.symbol
                    == symbol.strip().upper(),
                    QuarterlyFundamentalObservationRow.source_policy_digest
                    == policy_digest,
                )
                .order_by(
                    QuarterlyFundamentalObservationRow.period_end.desc(),
                    QuarterlyFundamentalObservationRow.filed_date.desc(),
                    QuarterlyFundamentalObservationRow.observation_id,
                )
            ).all()
        )
        for row in rows:
            _verify_row(row)
        return rows

    def load_exact(
        self,
        observation_ids: tuple[str, ...],
    ) -> list[QuarterlyFundamentalObservationRow]:
        if len(set(observation_ids)) != len(observation_ids):
            raise ValueError("Quarterly fundamental observation integrity failed.")
        rows: list[QuarterlyFundamentalObservationRow] = []
        for observation_id in observation_ids:
            row = self._session.get(
                QuarterlyFundamentalObservationRow, observation_id
            )
            if row is None:
                raise ValueError("Quarterly fundamental observation integrity failed.")
            _verify_row(row)
            rows.append(row)
        return rows


def _validate_policy(source_policy: SourcePolicy) -> None:
    if (
        source_policy.policy_id != "sec-edgar.public-data"
        or source_policy.policy_review_status is not PolicyReviewStatus.REVIEWED
        or source_policy.storage is not PolicyDecision.ALLOWED
    ):
        raise ValueError("Quarterly fundamental observation storage is not permitted.")


def _validate_metric(metric: QuarterlyFundamentalMetric) -> None:
    expected_url = (
        "https://data.sec.gov/api/xbrl/companyfacts/"
        f"CIK{metric.cik}.json"
    )
    complete = (
        metric.metric in _ALLOWED_TAGS
        and metric.tag in _ALLOWED_TAGS[metric.metric]
        and metric.taxonomy == "us-gaap"
        and metric.unit == "USD"
        and metric.form_type in {"10-Q", "10-Q/A"}
        and metric.fiscal_year is not None
        and metric.fiscal_period in {"Q1", "Q2", "Q3"}
        and metric.observation_kind in {"direct_quarter", "q3_ytd"}
        and metric.start_date is not None
        and metric.end_date is not None
        and metric.filed_date is not None
        and metric.accession_number is not None
        and metric.value.is_finite()
        and metric.metadata.provider == "sec_edgar"
        and metric.metadata.source == "SEC companyfacts"
        and metric.metadata.source_url == expected_url
    )
    if not complete:
        raise ValueError("Quarterly fundamental observation is invalid.")
    inclusive_days = (metric.end_date - metric.start_date).days + 1
    if inclusive_days != metric.inclusive_duration_days:
        raise ValueError("Quarterly fundamental observation is invalid.")
    if metric.observation_kind == "direct_quarter":
        if not 70 <= inclusive_days <= 110:
            raise ValueError("Quarterly fundamental observation is invalid.")
    elif metric.fiscal_period != "Q3" or not 250 <= inclusive_days <= 310:
        raise ValueError("Quarterly fundamental observation is invalid.")


def _observation_json(metric: QuarterlyFundamentalMetric) -> str:
    payload = metric.model_dump(mode="json")
    metadata = dict(payload["metadata"])
    metadata.pop("fetched_at", None)
    payload["metadata"] = metadata
    payload["value"] = format(metric.value, "f")
    return _canonical_json(payload)


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _identity_json(observation_json: str, source_policy_json: str) -> str:
    observation = json.loads(observation_json)
    observation.pop("frame", None)
    return _canonical_json(
        {
            "schema_version": _SCHEMA_VERSION,
            "observation": observation,
            "source_policy": json.loads(source_policy_json),
        }
    )


def _reject_equal_rank_conflict(
    session: Session,
    metric: QuarterlyFundamentalMetric,
) -> None:
    candidates = session.scalars(
        select(QuarterlyFundamentalObservationRow).where(
            QuarterlyFundamentalObservationRow.symbol == metric.symbol,
            QuarterlyFundamentalObservationRow.cik == metric.cik,
            QuarterlyFundamentalObservationRow.metric == metric.metric,
            QuarterlyFundamentalObservationRow.taxonomy == metric.taxonomy,
            QuarterlyFundamentalObservationRow.tag == metric.tag,
            QuarterlyFundamentalObservationRow.unit == metric.unit,
            QuarterlyFundamentalObservationRow.period_start == metric.start_date,
            QuarterlyFundamentalObservationRow.period_end == metric.end_date,
            QuarterlyFundamentalObservationRow.filed_date == metric.filed_date,
            QuarterlyFundamentalObservationRow.form_type == metric.form_type,
        )
    ).all()
    for row in candidates:
        try:
            persisted = QuarterlyFundamentalMetric.model_validate_json(
                row.observation_json
            )
        except Exception:
            raise ValueError(
                "Quarterly fundamental observation integrity failed."
            ) from None
        if (
            persisted.fiscal_year != metric.fiscal_year
            or persisted.fiscal_period != metric.fiscal_period
            or persisted.observation_kind != metric.observation_kind
            or persisted.inclusive_duration_days != metric.inclusive_duration_days
            or persisted.value != metric.value
        ):
            raise ValueError("Quarterly fundamental observation conflict.")


def _verify_row(row: QuarterlyFundamentalObservationRow) -> None:
    try:
        if row.schema_version != _SCHEMA_VERSION:
            raise ValueError
        metric = QuarterlyFundamentalMetric.model_validate_json(row.observation_json)
        source_policy = SourcePolicy.model_validate_json(row.source_policy_json)
        _validate_metric(metric)
        _validate_policy(source_policy)
        observation_json = _observation_json(metric)
        source_policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        identity_json = _identity_json(observation_json, source_policy_json)
        if (
            row.observation_json != observation_json
            or row.source_policy_json != source_policy_json
            or _digest(observation_json) != row.observation_digest
            or _digest(source_policy_json) != row.source_policy_digest
            or _digest(identity_json) != row.observation_id
            or metric.symbol != row.symbol
            or metric.cik != row.cik
            or metric.metric != row.metric
            or metric.taxonomy != row.taxonomy
            or metric.tag != row.tag
            or metric.unit != row.unit
            or metric.observation_kind != row.observation_kind
            or metric.fiscal_year != row.fiscal_year
            or metric.fiscal_period != row.fiscal_period
            or metric.inclusive_duration_days != row.inclusive_duration_days
            or metric.start_date != row.period_start
            or metric.end_date != row.period_end
            or metric.filed_date != row.filed_date
            or metric.accession_number != row.accession_number
            or metric.form_type != row.form_type
            or source_policy.policy_id != row.source_policy_id
            or source_policy.policy_review_version != row.source_policy_review_version
        ):
            raise ValueError
    except Exception:
        raise ValueError("Quarterly fundamental observation integrity failed.") from None
