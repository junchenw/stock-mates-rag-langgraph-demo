from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.data.schemas import QuarterlyKeyMetric
from stock_mates.retrieval.contracts import (
    PolicyDecision,
    PolicyReviewStatus,
    SourcePolicy,
)
from stock_mates.storage.models import QuarterlyKeyMetricObservationRow


_SCHEMA_VERSION = "quarterly_key_metric_observation.v1"
# metric -> (accepted tags, kind). #1098 adds report-key-metrics.v4's facts; two-tag metrics
# store each tag's own rows and selection applies the preference order.
_SPECS = {
    "operating_cash_flow": (("NetCashProvidedByUsedInOperatingActivities",), "ytd"),
    "capital_expenditures": (("PaymentsToAcquirePropertyPlantAndEquipment",), "ytd"),
    "cash_and_equivalents": (("CashAndCashEquivalentsAtCarryingValue",), "instant"),
    "remaining_performance_obligations": (("RevenueRemainingPerformanceObligation",), "instant"),
    "operating_income": (("OperatingIncomeLoss",), "ytd"),
    "research_and_development": (("ResearchAndDevelopmentExpense",), "ytd"),
    "selling_general_and_administrative": (("SellingGeneralAndAdministrativeExpense",), "ytd"),
    "share_repurchases": (("PaymentsForRepurchaseOfCommonStock",), "ytd"),
    "dividends_paid": (("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"), "ytd"),
    "long_term_debt": (("LongTermDebt",), "instant"),
    "long_term_debt_current": (("LongTermDebtCurrent",), "instant"),
    "long_term_debt_noncurrent": (("LongTermDebtNoncurrent",), "instant"),
    "current_marketable_securities": (("MarketableSecuritiesCurrent", "ShortTermInvestments"), "instant"),
    # #1110: gate-only short-term borrowing facts for net cash / net debt (#1196 adds them to it).
    "commercial_paper": (("CommercialPaper",), "instant"),
    "short_term_borrowings": (("ShortTermBorrowings",), "instant"),
    "other_short_term_borrowings": (("OtherShortTermBorrowings",), "instant"),
    "debt_current": (("DebtCurrent",), "instant"),
    # #1217: stand-ins shown only where the standard revenue / net income is absent.
    "regulated_operating_revenue": (("RegulatedAndUnregulatedOperatingRevenue",), "ytd"),
    "profit_loss": (("ProfitLoss",), "ytd"),
    # #1395: an operand of the derived gross margin only.
    "gross_profit": (("GrossProfit",), "ytd"),
}


class QuarterlyKeyMetricRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def save(
        self,
        metric: QuarterlyKeyMetric,
        *,
        source_policy: SourcePolicy,
    ) -> QuarterlyKeyMetricObservationRow:
        metric = QuarterlyKeyMetric.model_validate(metric)
        _validate_policy(source_policy)
        _validate_metric(metric)
        observation_json = _observation_json(metric)
        source_policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        source_policy_digest = _digest(source_policy_json)
        identity_json = _identity_json(observation_json, source_policy_json)
        observation_id = _digest(identity_json)
        existing = self._session.get(
            QuarterlyKeyMetricObservationRow, observation_id
        )
        if existing is not None:
            _verify_row(existing)
            return existing
        row = QuarterlyKeyMetricObservationRow(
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

    def list_for_symbol(self, symbol: str) -> list[QuarterlyKeyMetricObservationRow]:
        rows = list(
            self._session.scalars(
                select(QuarterlyKeyMetricObservationRow)
                .where(
                    QuarterlyKeyMetricObservationRow.symbol
                    == symbol.strip().upper(),
                    # Rows of a retired metric (#1267: diluted_eps) stay stored but are never read.
                    QuarterlyKeyMetricObservationRow.metric.in_(tuple(_SPECS)),
                )
                .order_by(
                    QuarterlyKeyMetricObservationRow.period_end.desc(),
                    QuarterlyKeyMetricObservationRow.filed_date.desc(),
                    QuarterlyKeyMetricObservationRow.observation_id,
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
    ) -> list[QuarterlyKeyMetricObservationRow]:
        _validate_policy(source_policy)
        policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        policy_digest = _digest(policy_json)
        rows = list(
            self._session.scalars(
                select(QuarterlyKeyMetricObservationRow)
                .where(
                    QuarterlyKeyMetricObservationRow.symbol
                    == symbol.strip().upper(),
                    QuarterlyKeyMetricObservationRow.source_policy_digest
                    == policy_digest,
                    QuarterlyKeyMetricObservationRow.metric.in_(tuple(_SPECS)),
                )
                .order_by(
                    QuarterlyKeyMetricObservationRow.period_end.desc(),
                    QuarterlyKeyMetricObservationRow.filed_date.desc(),
                    QuarterlyKeyMetricObservationRow.observation_id,
                )
            ).all()
        )
        for row in rows:
            _verify_row(row)
        return rows

    def load_exact(
        self,
        observation_ids: tuple[str, ...],
    ) -> list[QuarterlyKeyMetricObservationRow]:
        if len(set(observation_ids)) != len(observation_ids):
            raise ValueError("Quarterly key metric observation integrity failed.")
        rows: list[QuarterlyKeyMetricObservationRow] = []
        for observation_id in observation_ids:
            row = self._session.get(
                QuarterlyKeyMetricObservationRow, observation_id
            )
            if row is None:
                raise ValueError("Quarterly key metric observation integrity failed.")
            _verify_row(row)
            rows.append(row)
        return rows


def _validate_policy(source_policy: SourcePolicy) -> None:
    if (
        source_policy.policy_id != "sec-edgar.public-data"
        or source_policy.policy_review_status is not PolicyReviewStatus.REVIEWED
        or source_policy.storage is not PolicyDecision.ALLOWED
    ):
        raise ValueError("Quarterly key metric observation storage is not permitted.")


def _validate_metric(metric: QuarterlyKeyMetric) -> None:
    expected_url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{metric.cik}.json"
    if (metric.metric not in _SPECS
            or metric.tag not in _SPECS[metric.metric][0]
            or metric.observation_kind != _SPECS[metric.metric][1]
            or metric.metadata.provider != "sec_edgar"
            or metric.metadata.source != "SEC companyfacts"
            or metric.metadata.source_url != expected_url):
        raise ValueError("Quarterly key metric observation is invalid.")


def _observation_json(metric: QuarterlyKeyMetric) -> str:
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


def _verify_row(row: QuarterlyKeyMetricObservationRow) -> None:
    try:
        if row.schema_version != _SCHEMA_VERSION:
            raise ValueError
        metric = QuarterlyKeyMetric.model_validate_json(row.observation_json)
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
        raise ValueError("Quarterly key metric observation integrity failed.") from None
