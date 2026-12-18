"""Claude istemcisi (istek oluşturma, akış, yeniden deneme) ve yanıt yardımcıları testleri."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import anthropic
import pytest
from conftest import text_message

from export_intel.config import LLMSettings
from export_intel.llm import (
    SERVER_SIDE_FALLBACK_BETA,
    ClaudeClient,
    LLMError,
    echo_content,
    refusal_details,
    text_of,
    tool_uses,
)

TOOLS = [{"name": "erp__get_sales_summary", "description": "d", "input_schema": {"type": "object"}}]
MESSAGES = [{"role": "user", "content": "Merhaba"}]


class FakeStream:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome

    async def __aenter__(self) -> FakeStream:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def get_final_message(self) -> Any:
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class FakeAnthropic:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[dict[str, Any]] = []
        self.closed = False
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **request: Any) -> FakeStream:
        self.requests.append(request)
        return FakeStream(self.outcomes.pop(0))

    async def close(self) -> None:
        self.closed = True


def _client(outcomes: list[Any] | None = None, **settings: Any) -> tuple[ClaudeClient, FakeAnthropic]:
    fake = FakeAnthropic(outcomes or [])
    return ClaudeClient(LLMSettings(**settings), client=fake), fake


def test_build_request_full() -> None:
    client, _ = _client()
    request = client.build_request(
        model="claude-opus-5-5",
        system="Sistem",
        messages=MESSAGES,
        tools=TOOLS,
        effort="high",
        output_schema={"type": "object"},
        tool_choice={"type": "none"},
    )
    assert request == {
        "model": "claude-opus-5-5",
        "max_tokens": 64000,
        "system": "Sistem",
        "messages": MESSAGES,
        "output_config": {"effort": "high", "format": {"type": "json_schema", "schema": {"type": "object"}}},
        "tools": TOOLS,
        "tool_choice": {"type": "none"},
        "cache_control": {"type": "ephemeral"},
        "betas": [SERVER_SIDE_FALLBACK_BETA],
        "fallbacks": "default",
    }


def test_build_request_minimal() -> None:
    client, _ = _client(prompt_caching=False, refusal_fallback=True)
    request = client.build_request(
        model="claude-haiku-5-5", system="S", messages=MESSAGES, tool_choice={"type": "none"}, max_tokens=2048
    )
    # Araç yoksa tool_choice gönderilmez; yedek model desteği olmayan modelde beta eklenmez.
    assert request == {"model": "claude-haiku-5-5", "max_tokens": 2048, "system": "S", "messages": MESSAGES}


def test_build_request_without_fallback_setting() -> None:
    client, _ = _client(refusal_fallback=False)
    request = client.build_request(model="claude-opus-5-5", system="S", messages=MESSAGES)
    assert "betas" not in request and "fallbacks" not in request


def test_create_streams_final_message() -> None:
    message = text_message("tamam")
    client, fake = _client([message])
    result = asyncio.run(client.create(model="claude-opus-5-5", system="S", messages=MESSAGES, effort="low"))
    assert result is message
    assert fake.requests == [
        client.build_request(model="claude-opus-5-5", system="S", messages=MESSAGES, effort="low")
    ]
    asyncio.run(client.close())
    assert fake.closed


def test_create_retries_malformed_stream() -> None:
    message = text_message("tamam")
    client, fake = _client([ValueError("bozuk JSON"), ValueError("bozuk JSON"), message])
    assert asyncio.run(client.create(model="m", system="S", messages=MESSAGES)) is message
    assert len(fake.requests) == 3


def test_create_gives_up_after_retry_limit() -> None:
    client, fake = _client([ValueError("a"), ValueError("b"), ValueError("c")])
    with pytest.raises(LLMError, match="ayrıştırılamadı: c"):
        asyncio.run(client.create(model="m", system="S", messages=MESSAGES))
    assert len(fake.requests) == 3


def test_create_does_not_retry_api_errors() -> None:
    client, fake = _client([anthropic.AnthropicError("kota"), text_message("x")])
    with pytest.raises(anthropic.AnthropicError):
        asyncio.run(client.create(model="m", system="S", messages=MESSAGES))
    assert len(fake.requests) == 1


def _block(kind: str, **fields: Any) -> SimpleNamespace:
    return SimpleNamespace(type=kind, **fields)


def test_echo_content_without_fallback_keeps_everything() -> None:
    blocks = [_block("thinking", thinking="..."), _block("text", text="a"), _block("tool_use", id="1", name="t", input={})]
    assert echo_content(blocks) == blocks


def test_echo_content_drops_blocks_before_fallback() -> None:
    thinking = _block("thinking", thinking="...")
    early_tool = _block("tool_use", id="1", name="t", input={})
    early_text = _block("text", text="önce")
    fallback = _block("fallback")
    late_text = _block("text", text="sonra")
    late_tool = _block("tool_use", id="2", name="t", input={})
    content = [thinking, early_tool, early_text, fallback, late_text, late_tool]
    assert echo_content(content) == [early_text, fallback, late_text, late_tool]


def test_text_and_tool_helpers() -> None:
    content = [_block("text", text="Mer"), _block("tool_use", id="1", name="t", input={}), _block("text", text="haba")]
    assert text_of(content) == "Merhaba"
    assert [block.id for block in tool_uses(content)] == ["1"]


def test_refusal_details() -> None:
    assert refusal_details(SimpleNamespace()) == "Model isteği reddetti."
    detailed = SimpleNamespace(stop_details=SimpleNamespace(category="cyber", explanation="Açıklama"))
    assert refusal_details(detailed) == "Model isteği reddetti (kategori: cyber). Açıklama"
    bare = SimpleNamespace(stop_details=SimpleNamespace(category=None, explanation=None))
    assert refusal_details(bare) == "Model isteği reddetti (kategori: belirtilmedi)."
