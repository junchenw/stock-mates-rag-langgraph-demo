from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict


_PROFILE_V4_DOMAIN = b"stock-mates:whole-filing-summary-execution-profile:v4\0"


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WholeFilingSummaryExecutionProfileV4(_FrozenModel):
    """Structural bounds only: byte, fan-in, token-cap and call-cap limits.

    No model, route, price or USD cost is part of the coverage identity (#1205).
    """

    schema_version: Literal["whole-filing-summary-execution-profile.v4"] = (
        "whole-filing-summary-execution-profile.v4"
    )
    request_utf8_byte_ceiling: Literal[262_144] = 262_144
    reduction_fan_in: Literal[2] = 2
    intermediate_output_utf8_byte_ceiling: Literal[8_192] = 8_192
    final_output_utf8_byte_ceiling: Literal[16_384] = 16_384
    map_prompt_identity: Literal["whole-filing-summary-map.v5"] = (
        "whole-filing-summary-map.v5"
    )
    reduction_prompt_identity: Literal["whole-filing-summary-reduction.v5"] = (
        "whole-filing-summary-reduction.v5"
    )
    repair_prompt_identity: Literal["whole-filing-summary-repair.v6"] = (
        "whole-filing-summary-repair.v6"
    )
    provider_retry_cap: Literal[0] = 0
    intermediate_completion_token_cap: Literal[4_096] = 4_096
    final_completion_token_cap: Literal[8_192] = 8_192
    repair_call_cap: Literal[1] = 1


def default_whole_filing_summary_execution_profile_v4(
) -> WholeFilingSummaryExecutionProfileV4:
    return WholeFilingSummaryExecutionProfileV4()


def whole_filing_summary_execution_profile_digest_v4() -> str:
    profile = default_whole_filing_summary_execution_profile_v4()
    return _digest(_PROFILE_V4_DOMAIN, profile.model_dump(mode="json"))


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


def _digest(domain: bytes, value: object) -> str:
    return hashlib.sha256(domain + _canonical_json(value)).hexdigest()
