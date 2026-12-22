from __future__ import annotations


from stock_mates.utils.redaction import redact_text


def test_redact_text_sanitizes_headers_bearer_fields_and_telegram_urls() -> None:
    raw = (
        "Authorization: Bearer bearer-secret "
        "password=smtp-secret client_secret=client-secret "
        "access_token=access-secret refresh_token=refresh-secret "
        "bot_token=bot-secret "
        "https://api.telegram.org/bottoken-secret/sendMessage"
    )

    redacted = redact_text(raw)

    for secret in (
        "bearer-secret",
        "smtp-secret",
        "client-secret",
        "access-secret",
        "refresh-secret",
        "bot-secret",
        "token-secret",
    ):
        assert secret not in redacted
    assert "[REDACTED]" in redacted
