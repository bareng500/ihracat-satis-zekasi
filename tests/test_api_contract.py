"""Gerçek Anthropic SDK'sı ile sözleşme testleri.

Yalnızca ağ katmanı sahtedir (``MockTransport``): istek gövdesini SDK serileştirir, yanıt akışını SDK ayrıştırır.
Böylece SDK sürüm yükseltmelerinde bozulan bir parametre adı veya değişen bir yanıt biçimi testlerde görülür.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

import anthropic
import httpx2
import pytest
from conftest import FakeMCP, report_json

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.config import LLMSettings, Settings
from export_intel.llm import SERVER_SIDE_FALLBACK_BETA, ClaudeClient, LLMCredentialsError
from export_intel.schemas import AGENT_REPORT_SCHEMA, AgentResult, AnalysisParams

MODEL = "claude-opus-5-5"


class ContractAgent(BaseAgent):
    spec = AgentSpec(
        name="contract",
        display_name="Sözleşme Ajanı",
        role="Test",
        description="Test",
        mcp_servers=("erp",),
        instructions="Talimat",
        default_task="Görev",
    )


def text_block(text: str) -> dict[str, Any]:
    return {"start": {"type": "text", "text": ""}, "deltas": [{"type": "text_delta", "text": text}]}


def thinking_block(signature: str) -> dict[str, Any]:
    return {
        "start": {"type": "thinking", "thinking": "", "signature": ""},
        "deltas": [{"type": "signature_delta", "signature": signature}],
    }


def tool_block(tool_id: str, name: str, *parts: str) -> dict[str, Any]:
    return {
        "start": {"type": "tool_use", "id": tool_id, "name": name, "input": {}},
        "deltas": [{"type": "input_json_delta", "partial_json": part} for part in parts],
    }


def sse(*events: dict[str, Any]) -> str:
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)


def message_start() -> dict[str, Any]:
    return {
        "type": "message_start",
        "message": {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 1,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 500,
            },
        },
    }


def reply(stop_reason: str, *blocks: dict[str, Any]) -> str:
    events = [message_start()]
    for index, block in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index, "content_block": block["start"]})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in block["deltas"]]
        events.append({"type": "content_block_stop", "index": index})
    events.append(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 200},
        }
    )
    events.append({"type": "message_stop"})
    return sse(*events)


class Api:
    """Sıradaki yanıtı döndüren ve istekleri kaydeden sahte Claude API."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        item = self.replies.pop(0)
        if isinstance(item, httpx2.Response):
            return item
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=item)

    def body(self, index: int) -> dict[str, Any]:
        return json.loads(self.requests[index].content)


def run_agent(api: Api) -> tuple[AgentResult, FakeMCP]:
    mcp = FakeMCP()

    async def main() -> AgentResult:
        sdk = anthropic.AsyncAnthropic(
            api_key="test", max_retries=0, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(api))
        )
        client = ClaudeClient(LLMSettings(), client=sdk)
        client.retry_delay_seconds = 0
        try:
            agent = ContractAgent(llm=client, mcp=mcp, settings=Settings())  # type: ignore[arg-type]
            params = AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 6, 30))
            return await agent.run(AgentRequest(params=params))
        finally:
            await client.close()

    return asyncio.run(main()), mcp


def test_full_tool_loop_over_the_wire() -> None:
    api = Api(
        reply(
            "tool_use",
            thinking_block("imza-1"),
            text_block("Satışlara bakıyorum."),
            tool_block("toolu_1", "erp__get_sales_summary", '{"start_date": "2026', '-01-01", "limit": 5}'),
        ),
        reply("end_turn", thinking_block("imza-2"), text_block(report_json("Sözleşme raporu"))),
    )
    result, mcp = run_agent(api)

    assert result.status == "completed", result.error
    assert result.report is not None and result.report.title == "Sözleşme raporu"
    assert mcp.calls == [("erp__get_sales_summary", {"start_date": "2026-01-01", "limit": 5})]
    assert result.usage.requests == 2 and result.usage.output_tokens == 400
    assert result.usage.cost_usd == pytest.approx(2 * (1000 * 4 + 500 * 0.20 + 200 * 20) / 1_000_000)

    first = api.body(0)
    assert api.requests[0].method == "POST" and api.requests[0].url.path == "/v1/messages"
    assert SERVER_SIDE_FALLBACK_BETA in api.requests[0].headers["anthropic-beta"]
    assert first["model"] == MODEL and first["stream"] is True and first["max_tokens"] == 64000
    assert first["fallbacks"] == "default"
    assert first["cache_control"] == {"type": "ephemeral"}
    assert first["output_config"] == {
        "effort": "medium", "format": {"type": "json_schema", "schema": AGENT_REPORT_SCHEMA},
    }
    assert "betas" not in first and "tool_choice" not in first
    assert [tool["name"] for tool in first["tools"]] == ["erp__get_sales_summary"]
    assert first["tools"][0]["eager_input_streaming"] is True

    # İkinci istek, ilk yanıtı düşünme imzasıyla birlikte olduğu gibi geri gönderir; SDK'nın yanıta eklediği
    # yardımcı alanlar (ör. parsed_output) isteğe sızmaz.
    second = api.body(1)
    assert {key: value for key, value in second.items() if key != "messages"} == {
        key: value for key, value in first.items() if key != "messages"
    }
    assert second["messages"][0] == first["messages"][0]
    thinking, text, tool = second["messages"][1]["content"]
    assert second["messages"][1]["role"] == "assistant"
    assert thinking == {"type": "thinking", "thinking": "", "signature": "imza-1"}
    assert text["type"] == "text" and text["text"] == "Satışlara bakıyorum."
    assert "parsed_output" not in text
    assert (tool["type"], tool["id"], tool["name"]) == ("tool_use", "toolu_1", "erp__get_sales_summary")
    assert tool["input"] == {"start_date": "2026-01-01", "limit": 5}
    (tool_result,) = second["messages"][2]["content"]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "toolu_1"


def test_overload_in_the_middle_of_a_stream_is_retried() -> None:
    broken = sse(message_start(), {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
    api = Api(broken, reply("end_turn", text_block(report_json("İkinci deneme"))))
    result, _ = run_agent(api)
    assert result.status == "completed", result.error
    assert len(api.requests) == 2 and api.body(0) == api.body(1)


def test_discarded_response_is_requested_again() -> None:
    api = Api(
        reply("schema_enforcement_failed", tool_block("toolu_1", "erp__get_sales_summary", '{"limit":')),
        reply("end_turn", text_block(report_json("Tamam"))),
    )
    result, mcp = run_agent(api)
    assert result.status == "completed", result.error
    assert mcp.calls == []
    assert api.body(0) == api.body(1)


def test_invalid_key_stops_with_a_clear_error() -> None:
    error = {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
    api = Api(httpx2.Response(401, json=error))
    with pytest.raises(LLMCredentialsError, match="geçersiz"):
        run_agent(api)


def test_error_body_reaches_the_agent_result() -> None:
    error = {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long"}}
    api = Api(httpx2.Response(400, json=error))
    result, _ = run_agent(api)
    assert result.status == "failed"
    assert "prompt is too long" in (result.error or "")
