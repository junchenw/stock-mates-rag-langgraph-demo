from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from stock_mates.data.schemas import FundamentalMetric
from stock_mates.retrieval.contracts import (
    PolicyDecision,
    PolicyReviewStatus,
    SourcePolicy,
)
from stock_mates.storage.models import AnnualFundamentalObservationRow


_SCHEMA_VERSION = "annual_fundamental_observation.v1"
_TAG_PRIORITY = {
    "revenues": ("Revenues", "RevenuesNetOfInterestExpense", "SalesRevenueNet"),
    "net_income": ("NetIncomeLoss",),
}
_LEGACY_REVENUE_TAGS = ("Revenues", "RevenuesNetOfInterestExpense", "SalesRevenueNet")
_TOPIC_606_REVENUE_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
)
_NON_CONTRACT_REVENUE_TAGS = (
    "RevenueNotFromContractWithCustomer",
    "RevenueNotFromContractWithCustomerExcludingInterestIncome",
)


@dataclass(frozen=True)
class AnnualFundamentalSelection:
    rows: list[AnnualFundamentalObservationRow]
    warning: str | None = None


class AnnualFundamentalRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def save(
        self,
        metric: FundamentalMetric,
        *,
        source_policy: SourcePolicy,
    ) -> AnnualFundamentalObservationRow:
        _validate_policy(source_policy)
        _validate_metric(metric)
        observation_json = _observation_json(metric)
        source_policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        source_policy_digest = _digest(source_policy_json)
        identity_json = _canonical_json(
            {
                "schema_version": _SCHEMA_VERSION,
                "observation": json.loads(observation_json),
                "source_policy": json.loads(source_policy_json),
            }
        )
        observation_id = _digest(identity_json)
        existing = self._session.get(AnnualFundamentalObservationRow, observation_id)
        if existing is not None:
            return existing
        if (
            metric.start_date is None
            or metric.end_date is None
            or metric.filed_date is None
            or metric.accession_number is None
            or metric.form_type is None
        ):
            raise ValueError("Annual fundamental observation is incomplete.")
        row = AnnualFundamentalObservationRow(
            observation_id=observation_id,
            schema_version=_SCHEMA_VERSION,
            symbol=metric.symbol,
            cik=metric.cik,
            metric=metric.metric,
            taxonomy=metric.taxonomy,
            tag=metric.tag,
            unit=metric.unit,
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

    def list_for_symbol(self, symbol: str) -> list[AnnualFundamentalObservationRow]:
        rows = list(
            self._session.scalars(
                select(AnnualFundamentalObservationRow)
                .where(
                    AnnualFundamentalObservationRow.symbol
                    == symbol.strip().upper()
                )
                .order_by(
                    AnnualFundamentalObservationRow.period_end.desc(),
                    AnnualFundamentalObservationRow.filed_date.desc(),
                    AnnualFundamentalObservationRow.observation_id,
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
    ) -> list[AnnualFundamentalObservationRow]:
        _validate_policy(source_policy)
        policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        policy_digest = _digest(policy_json)
        rows = list(
            self._session.scalars(
                select(AnnualFundamentalObservationRow)
                .where(
                    AnnualFundamentalObservationRow.symbol
                    == symbol.strip().upper(),
                    AnnualFundamentalObservationRow.source_policy_digest
                    == policy_digest,
                )
                .order_by(
                    AnnualFundamentalObservationRow.period_end.desc(),
                    AnnualFundamentalObservationRow.filed_date.desc(),
                    AnnualFundamentalObservationRow.observation_id,
                )
            ).all()
        )
        for row in rows:
            _verify_row(row)
        return rows

    def load_exact(
        self,
        observation_ids: tuple[str, ...],
    ) -> list[AnnualFundamentalObservationRow]:
        if len(set(observation_ids)) != len(observation_ids):
            raise ValueError("Annual fundamental observation integrity failed.")
        rows: list[AnnualFundamentalObservationRow] = []
        for observation_id in observation_ids:
            row = self._session.get(AnnualFundamentalObservationRow, observation_id)
            if row is None:
                raise ValueError("Annual fundamental observation integrity failed.")
            _verify_row(row)
            rows.append(row)
        return rows

    def selected_for_symbol(
        self,
        symbol: str,
        *,
        metric: str,
        source_policy: SourcePolicy,
        limit: int = 3,
    ) -> list[AnnualFundamentalObservationRow]:
        return self.select_for_symbol(
            symbol,
            metric=metric,
            source_policy=source_policy,
            limit=limit,
        ).rows

    def select_for_symbol(
        self,
        symbol: str,
        *,
        metric: str,
        source_policy: SourcePolicy,
        limit: int = 3,
    ) -> AnnualFundamentalSelection:
        if metric not in _TAG_PRIORITY or limit < 1:
            raise ValueError("Annual fundamental history selection is invalid.")
        policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        policy_digest = _digest(policy_json)
        rows = list(
            self._session.scalars(
                select(AnnualFundamentalObservationRow).where(
                    AnnualFundamentalObservationRow.symbol
                    == symbol.strip().upper(),
                    AnnualFundamentalObservationRow.metric.in_(
                        (metric, "non_contract_revenue")
                        if metric == "revenues"
                        else (metric,)
                    ),
                    AnnualFundamentalObservationRow.source_policy_digest
                    == policy_digest,
                )
            ).all()
        )
        if not rows:
            return AnnualFundamentalSelection(rows=[])
        for row in rows:
            _verify_row(row)
        if metric == "revenues":
            return _select_revenue(rows, limit=limit)
        selected, conflict = _collapse_observations(rows)
        if conflict:
            return AnnualFundamentalSelection(rows=[])
        newest_period = max(row.period_end for row in rows)
        priorities = {
            tag: index for index, tag in enumerate(_TAG_PRIORITY[metric])
        }
        by_tag = {
            tag: [row for row in rows if row.tag == tag]
            for tag in priorities
        }
        candidates = {
            tag: values
            for tag, values in by_tag.items()
            if any(row.period_end == newest_period for row in values)
        }
        if not candidates:
            return AnnualFundamentalSelection(rows=[])
        selected_tag = max(
            candidates,
            key=lambda tag: (
                len({row.period_end for row in candidates[tag]}),
                -priorities[tag],
            ),
        )
        selected_by_period: dict[object, AnnualFundamentalObservationRow] = {}
        for row in candidates[selected_tag]:
            existing = selected_by_period.get(row.period_end)
            if existing is None or _period_selection_key(row) > _period_selection_key(
                existing
            ):
                selected_by_period[row.period_end] = row
        return AnnualFundamentalSelection(rows=sorted(
            selected_by_period.values(),
            key=lambda row: row.period_end,
            reverse=True,
        )[:limit])


def _select_revenue(
    rows: list[AnnualFundamentalObservationRow],
    *,
    limit: int,
) -> AnnualFundamentalSelection:
    revenue_rows = [row for row in rows if row.metric == "revenues"]
    collapsed, conflict = _collapse_observations(revenue_rows)
    if conflict or not collapsed:
        return AnnualFundamentalSelection(
            rows=[],
            warning="annual_revenue_tag_conflict" if conflict else None,
        )
    newest_period = max(row.period_end for row in collapsed)
    legacy_candidates = _candidate_tags(
        collapsed, _LEGACY_REVENUE_TAGS, newest_period
    )
    if legacy_candidates:
        if _has_unequal_overlap(legacy_candidates):
            return AnnualFundamentalSelection(
                rows=[], warning="annual_revenue_tag_conflict"
            )
        selected_tag = _select_tag(legacy_candidates, _LEGACY_REVENUE_TAGS)
        warning = None
    else:
        topic_candidates = _candidate_tags(
            collapsed, _TOPIC_606_REVENUE_TAGS, newest_period
        )
        if not topic_candidates:
            return AnnualFundamentalSelection(rows=[])
        all_topic = {
            tag: [row for row in collapsed if row.tag == tag]
            for tag in _TOPIC_606_REVENUE_TAGS
            if any(row.tag == tag for row in collapsed)
        }
        legacy_history = {
            tag: [row for row in collapsed if row.tag == tag]
            for tag in _LEGACY_REVENUE_TAGS
            if any(row.tag == tag for row in collapsed)
        }
        veto_rows, veto_conflict = _collapse_observations(
            [row for row in rows if row.metric == "non_contract_revenue"]
        )
        if (
            veto_conflict
            or _has_unequal_overlap(all_topic)
            or _cross_family_conflict(topic_candidates, legacy_history)
            or _has_non_contract_veto(topic_candidates, veto_rows)
        ):
            return AnnualFundamentalSelection(
                rows=[], warning="annual_revenue_tag_conflict"
            )
        selected_tag = _select_tag(
            topic_candidates, _TOPIC_606_REVENUE_TAGS
        )
        warning = "annual_revenue_topic606_fallback"
    selected = sorted(
        (
            row
            for row in collapsed
            if row.tag == selected_tag
        ),
        key=lambda row: row.period_end,
        reverse=True,
    )[:limit]
    return AnnualFundamentalSelection(rows=selected, warning=warning)


def _collapse_observations(
    rows: list[AnnualFundamentalObservationRow],
) -> tuple[list[AnnualFundamentalObservationRow], bool]:
    grouped: dict[
        tuple[str, object, object, str],
        list[AnnualFundamentalObservationRow],
    ] = {}
    for row in rows:
        grouped.setdefault(
            (row.tag, row.period_start, row.period_end, row.unit), []
        ).append(row)
    collapsed: list[AnnualFundamentalObservationRow] = []
    for candidates in grouped.values():
        best_rank = max(_amendment_selection_key(row) for row in candidates)
        finalists = [
            row
            for row in candidates
            if _amendment_selection_key(row) == best_rank
        ]
        if len({_row_value(row) for row in finalists}) != 1:
            return [], True
        collapsed.append(min(finalists, key=lambda row: row.observation_id))
    return collapsed, False


def _candidate_tags(rows, tags, newest_period):
    return {
        tag: [row for row in rows if row.tag == tag]
        for tag in tags
        if any(row.tag == tag and row.period_end == newest_period for row in rows)
    }


def _select_tag(candidates, priority):
    priorities = {tag: index for index, tag in enumerate(priority)}
    return max(
        candidates,
        key=lambda tag: (
            len({_period_identity(row) for row in candidates[tag]}),
            -priorities[tag],
        ),
    )


def _has_unequal_overlap(candidates) -> bool:
    tags = list(candidates)
    for index, left_tag in enumerate(tags):
        left = {_period_identity(row): _row_value(row) for row in candidates[left_tag]}
        for right_tag in tags[index + 1:]:
            right = {
                _period_identity(row): _row_value(row)
                for row in candidates[right_tag]
            }
            if any(left[key] != right[key] for key in left.keys() & right.keys()):
                return True
    return False


def _cross_family_conflict(topic_candidates, legacy_history) -> bool:
    return _has_unequal_overlap({**topic_candidates, **legacy_history}) if legacy_history else False


def _has_non_contract_veto(topic_candidates, veto_rows) -> bool:
    topic_periods = {
        _period_identity(row)
        for rows in topic_candidates.values()
        for row in rows
    }
    return any(
        _period_identity(row) in topic_periods and _row_value(row) != 0
        for row in veto_rows
    )


def _period_identity(row):
    return row.period_start, row.period_end, row.unit


def _row_value(row) -> Decimal:
    return Decimal(json.loads(row.observation_json)["value"])


def _amendment_selection_key(row):
    return (
        row.filed_date,
        1 if row.form_type == "10-K/A" else 0,
        row.accession_number,
    )


def _validate_policy(source_policy: SourcePolicy) -> None:
    if (
        source_policy.policy_id != "sec-edgar.public-data"
        or source_policy.policy_review_status is not PolicyReviewStatus.REVIEWED
        or source_policy.storage is not PolicyDecision.ALLOWED
    ):
        raise ValueError("Annual fundamental observation storage is not permitted.")


def _validate_metric(metric: FundamentalMetric) -> None:
    allowed_tags = {
        "revenues": set(_LEGACY_REVENUE_TAGS + _TOPIC_606_REVENUE_TAGS),
        "net_income": {"NetIncomeLoss"},
        "non_contract_revenue": set(_NON_CONTRACT_REVENUE_TAGS),
    }
    expected_url = (
        "https://data.sec.gov/api/xbrl/companyfacts/"
        f"CIK{metric.cik}.json"
    )
    complete = (
        metric.metric in allowed_tags
        and metric.tag in allowed_tags.get(metric.metric, set())
        and metric.taxonomy == "us-gaap"
        and metric.unit == "USD"
        and metric.fiscal_period == "FY"
        and metric.form_type in {"10-K", "10-K/A"}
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
        raise ValueError("Annual fundamental observation is invalid.")
    inclusive_days = (metric.end_date - metric.start_date).days + 1
    if not 330 <= inclusive_days <= 400:
        raise ValueError("Annual fundamental observation is invalid.")


def _observation_json(metric: FundamentalMetric) -> str:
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


def _period_selection_key(
    row: AnnualFundamentalObservationRow,
) -> tuple[object, ...]:
    return (
        row.filed_date,
        1 if row.form_type == "10-K/A" else 0,
        row.accession_number,
        row.observation_id,
    )


def _verify_row(row: AnnualFundamentalObservationRow) -> None:
    try:
        if row.schema_version != _SCHEMA_VERSION:
            raise ValueError
        metric = FundamentalMetric.model_validate_json(row.observation_json)
        source_policy = SourcePolicy.model_validate_json(row.source_policy_json)
        _validate_metric(metric)
        _validate_policy(source_policy)
        observation_json = _observation_json(metric)
        source_policy_json = _canonical_json(source_policy.model_dump(mode="json"))
        observation = json.loads(observation_json)
        policy = json.loads(source_policy_json)
        identity_json = _canonical_json(
            {
                "schema_version": row.schema_version,
                "observation": observation,
                "source_policy": policy,
            }
        )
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
        raise ValueError("Annual fundamental observation integrity failed.") from None
