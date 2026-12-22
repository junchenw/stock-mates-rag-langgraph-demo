from __future__ import annotations

import re


REDACTED = "[REDACTED]"

_SECRET_QUERY_KEYS = {
    "apikey",
    "api_key",
    "apiKey".lower(),
    "authorization",
    "bot_token",
    "client_secret",
    "key",
    "password",
    "refresh_token",
    "secret",
    "smtp_password",
    "token",
    "x-api-key",
}

_SECRET_FIELD_PATTERN = re.compile(
    r"(?P<prefix>(?:\"|')?(?:api[_-]?key|apikey|apiKey|access_token|refresh_token|"
    r"client_secret|bot_token|smtp_password|x-api-key|authorization|password|"
    r"secret|token)(?:\"|')?\s*[:=]\s*)(?P<quote>['\"]?)(?P<value>[^'\"\s,;}\]\[]+)",
    re.IGNORECASE,
)
_AUTH_HEADER_PATTERN = re.compile(
    r"(?P<prefix>\bAuthorization\s*[:=]\s*)(?P<value>[^\r\n,;]+)",
    re.IGNORECASE,
)
_BEARER_PATTERN = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_TELEGRAM_BOT_URL_PATTERN = re.compile(
    r"(https?://api\.telegram\.org/bot)[^/\s]+(/sendMessage)",
    re.IGNORECASE,
)


def redact_text(value: object) -> str:
    text = str(value)
    text = _TELEGRAM_BOT_URL_PATTERN.sub(rf"\1{REDACTED}\2", text)
    text = _redact_query_strings(text)
    text = _AUTH_HEADER_PATTERN.sub(lambda match: f"{match.group('prefix')}{REDACTED}", text)
    text = _BEARER_PATTERN.sub(f"Bearer {REDACTED}", text)
    text = _SECRET_FIELD_PATTERN.sub(
        lambda match: f"{match.group('prefix')}{match.group('quote')}{REDACTED}{match.group('quote')}",
        text,
    )
    return text


def _redact_query_strings(text: str) -> str:
    for key in _SECRET_QUERY_KEYS:
        pattern = re.compile(rf"(?P<prefix>[?&]{re.escape(key)}=)(?P<value>[^&#\s]+)", re.IGNORECASE)
        text = pattern.sub(lambda match: f"{match.group('prefix')}{REDACTED}", text)
    return text
