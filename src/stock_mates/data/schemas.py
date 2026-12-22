from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ProviderState = Literal["success", "partial", "failed", "skipped"]


class ProviderMetadata(BaseModel):
    provider: str
    source: str | None = None
    source_url: str | None = None
    fetched_at: datetime = Field(default_factory=datetime.utcnow)


class ProviderStatus(BaseModel):
    provider: str
    state: ProviderState
    message: str | None = None
    error_type: str | None = None
    retryable: bool = False


class DailyPriceRecord(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, allow_inf_nan=False)

    symbol: str
    trade_date: date
    close_price: Decimal = Field(ge=0)
    open_price: Decimal | None = Field(default=None, ge=0)
    high_price: Decimal | None = Field(default=None, ge=0)
    low_price: Decimal | None = Field(default=None, ge=0)
    adjusted_close: Decimal | None = Field(default=None, ge=0)
    volume: int | None = Field(default=None, ge=0)
    metadata: ProviderMetadata

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def _validate_ohlcv_relationships(self) -> DailyPriceRecord:
        if self.high_price is not None and self.low_price is not None and self.high_price < self.low_price:
            raise ValueError("high_price must be greater than or equal to low_price")
        for value in (self.open_price, self.close_price):
            if value is None:
                continue
            if self.low_price is not None and value < self.low_price:
                raise ValueError("open_price and close_price must not be below low_price")
            if self.high_price is not None and value > self.high_price:
                raise ValueError("open_price and close_price must not exceed high_price")
        return self


class CurrentQuoteRecord(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    symbol: str
    current_price: Decimal
    high_price: Decimal | None = None
    low_price: Decimal | None = None
    open_price: Decimal | None = None
    previous_close: Decimal | None = None
    quoted_at: datetime | None = None
    metadata: ProviderMetadata

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()


class NewsItem(BaseModel):
    symbol: str
    headline: str
    source: str
    published_at: datetime | None = None
    summary: str | None = None
    url: str | None = None
    metadata: ProviderMetadata

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()


def _normalize_cik(value: str | int) -> str:
    normalized = str(value).strip()
    if not normalized.isdigit() or len(normalized) > 10:
        raise ValueError("CIK must be numeric and at most 10 digits.")
    return normalized.zfill(10)


class CompanyIdentity(BaseModel):
    symbol: str
    cik: str
    company_name: str
    tickers: list[str] = Field(default_factory=list)
    exchanges: list[str] = Field(default_factory=list)
    sic: str | None = None
    sic_description: str | None = None
    entity_type: str | None = None
    fiscal_year_end: str | None = None
    metadata: ProviderMetadata

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("cik", mode="before")
    @classmethod
    def _normalize_cik(cls, value: str | int) -> str:
        return _normalize_cik(value)


class SecFiling(BaseModel):
    symbol: str
    cik: str
    form_type: str
    accession_number: str
    filing_date: date
    report_date: date | None = None
    acceptance_datetime: datetime | None = None
    primary_document: str | None = None
    primary_doc_description: str | None = None
    metadata: ProviderMetadata

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("cik", mode="before")
    @classmethod
    def _normalize_cik(cls, value: str | int) -> str:
        return _normalize_cik(value)

    @field_validator("form_type")
    @classmethod
    def _normalize_form_type(cls, value: str) -> str:
        return value.strip().upper()


class FundamentalMetric(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    symbol: str
    cik: str
    metric: str
    taxonomy: str
    tag: str
    label: str | None = None
    value: Decimal
    unit: str
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    form_type: str | None = None
    filed_date: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    accession_number: str | None = None
    frame: str | None = None
    metadata: ProviderMetadata

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("cik", mode="before")
    @classmethod
    def _normalize_cik(cls, value: str | int) -> str:
        return _normalize_cik(value)

    @field_validator("form_type")
    @classmethod
    def _normalize_form_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip().upper()


class QuarterlyFundamentalMetric(FundamentalMetric):
    """A classified SEC Companyfacts interim observation.

    The same filing may contain both a discrete Q3 fact and a nine-month Q3
    year-to-date fact.  Keep that distinction in the typed contract so it is
    retained in persistence identity rather than inferred later from dates or
    SEC's optional calendar-oriented frame.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    observation_kind: Literal["direct_quarter", "q3_ytd"]
    fiscal_year: int
    fiscal_period: Literal["Q1", "Q2", "Q3"]
    inclusive_duration_days: int = Field(ge=1)

    @model_validator(mode="after")
    def _validate_classification(self) -> QuarterlyFundamentalMetric:
        if self.metric not in {
            "revenues",
            "net_income",
            "non_contract_revenue",
        }:
            raise ValueError("quarterly fundamental metric is unsupported")
        if (
            self.taxonomy != "us-gaap"
            or self.unit != "USD"
            or self.form_type not in {"10-Q", "10-Q/A"}
            or self.filed_date is None
            or self.start_date is None
            or self.end_date is None
            or self.accession_number is None
            or not self.value.is_finite()
        ):
            raise ValueError("quarterly fundamental observation is incomplete")
        inclusive_days = (self.end_date - self.start_date).days + 1
        if inclusive_days != self.inclusive_duration_days:
            raise ValueError("quarterly fundamental duration is inconsistent")
        if self.observation_kind == "direct_quarter":
            if not 70 <= inclusive_days <= 110:
                raise ValueError("direct quarterly duration is invalid")
        elif self.fiscal_period != "Q3" or not 250 <= inclusive_days <= 310:
            raise ValueError("Q3 year-to-date duration is invalid")
        return self


class MacroIndicatorObservation(BaseModel):
    """Legacy normalized macro or interest-rate observation."""

    model_config = ConfigDict(arbitrary_types_allowed=True, allow_inf_nan=False)

    series_id: str
    observation_date: date
    value: Decimal
    title: str | None = None
    units: str | None = None
    frequency: str | None = None
    metadata: ProviderMetadata

    @field_validator("series_id")
    @classmethod
    def _normalize_series_id(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("series_id must not be blank")
        return normalized


class QuarterlyKeyMetric(FundamentalMetric):
    """As-filed fiscal YTD or instant SEC fact; signs are judged at report selection.

    A 10-Q carries Q1-Q3 facts; a 10-K carries fiscal-year (FY) facts, whose YTD is the
    full fiscal year (#1096).
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    observation_kind: Literal["ytd", "instant"]
    fiscal_year: int
    fiscal_period: Literal["Q1", "Q2", "Q3", "FY"]
    end_date: date
    filed_date: date
    accession_number: str

    @model_validator(mode="after")
    def _validate_shape(self) -> QuarterlyKeyMetric:
        if (self.taxonomy != "us-gaap" or self.unit != "USD"
                or self.form_type not in ({"10-K", "10-K/A"} if self.fiscal_period == "FY"
                                          else {"10-Q", "10-Q/A"})
                or not self.value.is_finite()):
            raise ValueError("quarterly key metric is incomplete")
        if self.observation_kind == "instant":
            if self.start_date is not None:
                raise ValueError("instant key metric has a start")
        else:
            if self.start_date is None:
                raise ValueError("YTD key metric requires a start")
            days = (self.end_date - self.start_date).days + 1
            low, high = {"Q1": (70, 110), "Q2": (160, 200), "Q3": (250, 310),
                         "FY": (330, 400)}[self.fiscal_period]
            if not low <= days <= high:
                raise ValueError("YTD key metric duration is invalid")
        return self


class ProviderResult(BaseModel):
    provider: str
    status: ProviderStatus
    current_quotes: list[CurrentQuoteRecord] = Field(default_factory=list)
    daily_prices: list[DailyPriceRecord] = Field(default_factory=list)
    news_items: list[NewsItem] = Field(default_factory=list)
    company_identities: list[CompanyIdentity] = Field(default_factory=list)
    sec_filings: list[SecFiling] = Field(default_factory=list)
    fundamental_metrics: list[FundamentalMetric] = Field(default_factory=list)
    annual_fundamental_metrics: list[FundamentalMetric] = Field(default_factory=list)
    quarterly_fundamental_metrics: list[QuarterlyFundamentalMetric] = Field(
        default_factory=list
    )
    quarterly_key_metrics: list[QuarterlyKeyMetric] = Field(default_factory=list)
    macro_indicators: list[MacroIndicatorObservation] = Field(default_factory=list)
