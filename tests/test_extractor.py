from collections.abc import Mapping
from typing import cast

from app.extractor import (
    CUSTOM_REQUEST_INSTRUCTIONS,
    ExtractionInput,
    build_messages,
)


def message_content(message: object) -> str:
    content = cast(Mapping[str, object], message)["content"]
    assert isinstance(content, str)
    return content


def test_build_messages_uses_expected_structure() -> None:
    payload = ExtractionInput(
        title="Video Title",
        url="https://www.youtube.com/watch?v=abc123xyz",
        text="first line\nsecond line",
    )

    messages = build_messages(
        payload=payload,
        processed_at="2026-05-17T00:00:00+00:00",
        max_transcript_chars=None,
    )

    system = messages[0]
    assert system["role"] == "system"
    assert "## Open Questions" not in system["content"]
    content = message_content(messages[1])
    assert "Source title: Video Title" in content
    assert "Processed timestamp: 2026-05-17T00:00:00+00:00" in content
    assert "first line\nsecond line" in content
    assert "Additional user request:" not in content


def test_build_messages_uses_custom_prompt_instead_of_default_structure() -> None:
    payload = ExtractionInput(
        title="Video Title",
        url="https://www.youtube.com/watch?v=abc123xyz",
        text="transcript",
        extra_prompt="focus on deployment advice",
    )

    messages = build_messages(
        payload=payload,
        processed_at="2026-05-17T00:00:00+00:00",
        max_transcript_chars=None,
    )

    assert messages[0] == {"role": "system", "content": CUSTOM_REQUEST_INSTRUCTIONS}
    assert "## Summary" not in message_content(messages[0])
    content = message_content(messages[1])
    assert "User request:\nfocus on deployment advice" in content
    assert "Additional user request:" not in content


def test_build_messages_truncates_transcript() -> None:
    payload = ExtractionInput(
        title="Video Title",
        url="https://www.youtube.com/watch?v=abc123xyz",
        text="abcdef",
    )

    messages = build_messages(
        payload=payload,
        processed_at="2026-05-17T00:00:00+00:00",
        max_transcript_chars=3,
    )

    assert message_content(messages[1]).endswith("abc")
