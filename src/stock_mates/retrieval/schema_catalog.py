from __future__ import annotations

from enum import StrEnum


class NormalizedSchemaId(StrEnum):
    CURRENT_QUOTE_V1 = "current_quote.v1"
    DAILY_PRICE_V1 = "daily_price.v1"
    NEWS_ITEM_V1 = "news_item.v1"
    COMPANY_IDENTITY_V1 = "company_identity.v1"
    SEC_FILING_V1 = "sec_filing.v1"
    FUNDAMENTAL_METRIC_V1 = "fundamental_metric.v1"
    TECHNICAL_SNAPSHOT_V1 = "technical_snapshot.v1"
    MACRO_INDICATOR_V1 = "macro_indicator.v1"
    MACRO_INDICATOR_V2 = "macro_indicator.v2"
