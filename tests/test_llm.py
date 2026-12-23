"""Claude istemcisi (istek oluşturma, akış, yeniden deneme) ve yanıt yardımcıları testleri."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from conftest import text_message

from export_intel.config import LLMSettings
from export_intel.llm import (
    SERVER_SIDE_FALLBACK_BETA,
    ClaudeClient,
    LLMCredentialsError,
    LLMError,
    LLMSetupError,
    echo_content,
    refusal_details,
    structured_text,
    text_of,
    tool_uses,
)

TOOLS = [{"name": "erp__get_sales_summary", "description": "d", "input_schema": {"type": "object"}}]
MESSAGES = [{"role": "user", "content": "Merhaba"}]


REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(status: int, error_type: str, message: str = "ayrıntı") -> anthropic.APIStatusError:
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return anthropic.APIStatusError(message, response=httpx2.Response(status, request=REQUEST), body=body)


class Unopened:
    """Akış hiç başlamadan (istek gönderilirken) oluşan hata."""

    def __init__(self, error: Exception) -> None:
        self.error = error


class FakeStream:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome

    async def __aenter__(self) -> FakeStream:
        if isinstance(self.outcome, Unopened):
            raise self.outcome.error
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
    client = ClaudeClient(LLMSettings(**settings), client=fake)
    client.retry_delay_seconds = 0
    return client, fake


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


@pytest.mark.parametrize(
    "error",
    [
        anthropic.APIConnectionError(message="koptu", request=REQUEST),
        status_error(200, "overloaded_error"),  # akış ortasındaki hata olayı: HTTP durumu 200 kalır
        status_error(200, "api_error"),
    ],
)
def test_create_retries_streams_broken_midway(error: Exception) -> None:
    message = text_message("tamam")
    client, fake = _client([error, message])
    assert asyncio.run(client.create(model="m", system="S", messages=MESSAGES)) is message
    assert len(fake.requests) == 2

    client, fake = _client([error] * 3)
    with pytest.raises(type(error)):
        asyncio.run(client.create(model="m", system="S", messages=MESSAGES))
    assert len(fake.requests) == 3


def test_create_leaves_request_errors_to_the_sdk_retry_policy() -> None:
    """Akış başlamadan oluşan hatalar SDK'da max_retries kadar denenmiştir; ikinci kez katlanmaz."""
    client, fake = _client([Unopened(anthropic.APIConnectionError(request=REQUEST)), text_message("x")])
    with pytest.raises(anthropic.APIConnectionError):
        asyncio.run(client.create(model="m", system="S", messages=MESSAGES))
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    ("error", "kind", "text"),
    [
        (status_error(401, "authentication_error"), LLMCredentialsError, "geçersiz"),
        (status_error(402, "billing_error"), LLMSetupError, "bakiye"),
        (status_error(403, "permission_error"), LLMSetupError, "yetkisi yok"),
        (status_error(404, "not_found_error"), LLMSetupError, "'claude-x' modeli bulunamadı"),
        (status_error(400, "invalid_request_error", "Your credit balance is too low"), LLMSetupError, "bakiye"),
        (anthropic.CredentialsError("dosya bozuk"), LLMCredentialsError, "okunamadı"),
        (TypeError('"Could not resolve authentication method. Expected one of ..."'), LLMCredentialsError, "bulunamadı"),
    ],
)
def test_setup_problems_have_clear_messages(error: Exception, kind: type[Exception], text: str) -> None:
    client, fake = _client([Unopened(error)])
    with pytest.raises(LLMSetupError, match=text) as caught:
        asyncio.run(client.create(model="claude-x", system="S", messages=MESSAGES))
    assert type(caught.value) is kind
    assert caught.value.__cause__ is error
    assert len(fake.requests) == 1


def test_other_errors_are_not_setup_problems() -> None:
    for error in (status_error(400, "invalid_request_error"), TypeError("beklenmeyen argüman")):
        client, _ = _client([Unopened(error)])
        with pytest.raises(type(error)) as caught:
            asyncio.run(client.create(model="m", system="S", messages=MESSAGES))
        assert caught.value is error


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


def test_structured_text_finds_the_json() -> None:
    answer = json.dumps({"title": "T"})
    assert structured_text([_block("text", text=answer)]) == answer
    # JSON'dan önce kısa bir açıklama bloğu gelebilir.
    assert structured_text([_block("text", text="Raporu hazırlıyorum."), _block("text", text=answer)]) == answer
    # Yanıtın ortasında yedek modele geçildi: JSON ikiye bölünmüş.
    split = [_block("text", text=answer[:6]), _block("fallback"), _block("text", text=answer[6:])]
    assert structured_text(split) == answer
    # Yedek model baştan başladı.
    restarted = [_block("text", text='{"yarım'), _block("fallback"), _block("text", text=answer[:4]),
                 _block("text", text=answer[4:])]
    assert structured_text(restarted) == answer
    assert structured_text([_block("text", text="düz "), _block("text", text="metin")]) == "düz metin"
    assert structured_text([]) == ""


def test_refusal_details() -> None:
    assert refusal_details(SimpleNamespace()) == "Model isteği reddetti."
    detailed = SimpleNamespace(stop_details=SimpleNamespace(category="cyber", explanation="Açıklama"))
    assert refusal_details(detailed) == "Model isteği reddetti (kategori: cyber). Açıklama"
    bare = SimpleNamespace(stop_details=SimpleNamespace(category=None, explanation=None))
    assert refusal_details(bare) == "Model isteği reddetti (kategori: belirtilmedi)."
