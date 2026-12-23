"""Ajan araç kullanım döngüsü testleri (sahte Claude ve sahte MCP ile)."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from types import SimpleNamespace

import pytest
from conftest import FakeMCP, ScriptedLLM, report_json, text_message, tool_message, usage

from export_intel.agents.base import FINALIZE_MESSAGE, AgentRequest, AgentSpec, BaseAgent, validate_arguments
from export_intel.config import AgentOverride, LLMSettings, Settings
from export_intel.llm import MAX_DISCARDED_RESPONSES, MAX_OUTPUT_TOKENS, LLMSetupError
from export_intel.pricing import RunBudget
from export_intel.schemas import AGENT_REPORT_SCHEMA, AnalysisParams

PARAMS = AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 6, 30))


class DemoAgent(BaseAgent):
    spec = AgentSpec(
        name="demo",
        display_name="Demo Ajanı",
        role="Test rolü",
        description="Test",
        mcp_servers=("erp", "finance"),
        instructions="Talimat",
        default_task="Varsayılan görev",
        max_tool_iterations=3,
    )


def make_agent(responses, *, mcp: FakeMCP | None = None, settings: Settings | None = None):
    llm = ScriptedLLM(responses)
    mcp = mcp or FakeMCP()
    agent = DemoAgent(llm=llm, mcp=mcp, settings=settings or Settings())
    return agent, llm, mcp


def run(agent: BaseAgent, **request):
    return asyncio.run(agent.run(AgentRequest(params=PARAMS, **request)))


def message(stop_reason: str, *blocks, **extra) -> SimpleNamespace:
    return SimpleNamespace(stop_reason=stop_reason, content=list(blocks), usage=usage(), **extra)


def text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def test_tool_loop_completes_with_structured_report() -> None:
    agent, llm, mcp = make_agent(
        [
            tool_message(("erp__get_sales_summary", {"start_date": "2026-01-01"}), ("finance__get_product_margins", {})),
            text_message(report_json("Demo raporu")),
        ]
    )
    result = run(agent, task="Özel görev")

    assert result.status == "completed"
    assert result.report.title == "Demo raporu"
    assert result.task == "Özel görev"
    assert result.iterations == 2
    assert result.usage.requests == 2 and result.usage.input_tokens == 200
    assert [call.tool for call in result.tool_calls] == ["get_sales_summary", "get_product_margins"]
    assert all(not call.is_error for call in result.tool_calls)
    assert mcp.calls == [("erp__get_sales_summary", {"start_date": "2026-01-01"}), ("finance__get_product_margins", {})]
    assert result.started_at <= result.finished_at

    first = llm.calls[0]
    assert first["model"] == "claude-opus-5-5"
    assert first["effort"] == "medium"
    assert first["output_schema"] is AGENT_REPORT_SCHEMA
    assert first["tool_choice"] is None
    assert [tool["name"] for tool in first["tools"]] == ["erp__get_sales_summary", "finance__get_product_margins"]
    assert "Özel görev" in first["messages"][0]["content"]

    second = llm.calls[1]["messages"]
    assert [item["role"] for item in second] == ["user", "assistant", "user"]
    tool_results = second[2]["content"]
    assert [item["tool_use_id"] for item in tool_results] == ["tu_0", "tu_1"]
    assert all(item["type"] == "tool_result" and not item["is_error"] for item in tool_results)


def test_invalid_tool_input_is_returned_to_model() -> None:
    agent, llm, mcp = make_agent(
        [tool_message(("erp__get_sales_summary", {"limit": "çok", "renk": 1})), text_message(report_json())]
    )
    result = run(agent)
    assert result.status == "completed"
    assert mcp.calls == []
    assert result.tool_calls[0].is_error
    tool_result = llm.calls[1]["messages"][2]["content"][0]
    assert tool_result["is_error"] is True
    payload = json.loads(tool_result["content"])
    assert "limit" in payload["INVALID_INPUT"]
    assert "(kök)" in payload["INVALID_INPUT"]  # additionalProperties ihlali kök düzeyinde
    assert payload["received"] == {"limit": "çok", "renk": 1}


def test_tools_of_other_servers_are_rejected() -> None:
    agent, llm, mcp = make_agent(
        [tool_message(("trade__get_tariff_rates", {}), ("yok__arac", {})), text_message(report_json())]
    )
    result = run(agent)
    assert mcp.calls == []
    assert [(call.server, call.is_error) for call in result.tool_calls] == [("trade", True), ("?", True)]
    contents = [item["content"] for item in llm.calls[1]["messages"][2]["content"]]
    assert all("bu ajan için tanımlı bir araç değil" in text for text in contents)


def test_tool_exception_is_reported_as_error() -> None:
    class BrokenMCP(FakeMCP):
        async def call_tool(self, name, arguments):
            raise RuntimeError("sunucu çöktü")

    agent, llm, _ = make_agent(
        [tool_message(("finance__get_product_margins", {})), text_message(report_json())], mcp=BrokenMCP()
    )
    result = run(agent)
    assert result.status == "completed"
    tool_result = llm.calls[1]["messages"][2]["content"][0]
    assert tool_result["is_error"] is True
    assert "RuntimeError: sunucu çöktü" in tool_result["content"]


def test_tool_budget_forces_final_answer() -> None:
    calls = [tool_message(("finance__get_product_margins", {})) for _ in range(3)]
    agent, llm, _ = make_agent([*calls, text_message(report_json("Bütçe sonu"))])
    result = run(agent)
    assert result.status == "max_iterations"
    assert result.report.title == "Bütçe sonu"
    assert result.iterations == 4
    assert len(result.tool_calls) == 3
    final_call = llm.calls[3]
    assert final_call["tool_choice"] == {"type": "none"}
    assert final_call["messages"][-1] == {"role": "user", "content": FINALIZE_MESSAGE}
    assert all(call["tool_choice"] is None for call in llm.calls[:3])


def test_hard_iteration_limit() -> None:
    calls = [tool_message(("finance__get_product_margins", {})) for _ in range(3)]
    pauses = [message("pause_turn", text_block("devam")) for _ in range(3)]
    agent, _, _ = make_agent([*calls, *pauses])
    result = run(agent)
    assert result.status == "failed"
    assert result.error == "Yineleme sınırı aşıldı."
    assert result.iterations == 6


def test_max_tokens_doubles_and_retries() -> None:
    settings = Settings(llm=LLMSettings(max_tokens=1024))
    truncated = message("max_tokens", SimpleNamespace(type="tool_use", id="x", name="erp__get_sales_summary", input={}))
    agent, llm, mcp = make_agent([truncated, text_message(report_json())], settings=settings)
    result = run(agent)
    assert result.status == "completed"
    assert [call["max_tokens"] for call in llm.calls] == [1024, 2048]
    assert len(llm.calls[1]["messages"]) == 1  # kesilmiş yanıt geçmişe eklenmez
    assert mcp.calls == []


def test_max_tokens_at_ceiling_fails() -> None:
    settings = Settings(llm=LLMSettings(max_tokens=MAX_OUTPUT_TOKENS))
    agent, _, _ = make_agent([message("max_tokens", text_block("yarım"))], settings=settings)
    result = run(agent)
    assert result.status == "failed"
    assert "azami çıktı" in result.error


@pytest.mark.parametrize("reason", ["schema_enforcement_failed", "server_timeout"])
def test_unusable_response_is_discarded_and_resent(reason: str) -> None:
    broken = message(reason, SimpleNamespace(type="tool_use", id="x", name="erp__get_sales_summary", input={}))
    agent, llm, mcp = make_agent([broken, text_message(report_json())])
    result = run(agent)
    assert result.status == "completed"
    assert mcp.calls == []  # eksik olabilecek araç çağrısı çalıştırılmaz
    assert llm.calls[0]["messages"] == llm.calls[1]["messages"]

    agent, llm, _ = make_agent([broken] * (MAX_DISCARDED_RESPONSES + 1))
    result = run(agent)
    assert result.status == "failed"
    assert reason in result.error
    assert len(llm.calls) == MAX_DISCARDED_RESPONSES + 1


def test_tools_run_only_when_the_turn_ends_with_a_tool_call() -> None:
    call = SimpleNamespace(type="tool_use", id="x", name="erp__get_sales_summary", input={})
    agent, _, mcp = make_agent([message("end_turn", call, text_block(report_json("Bitti")))])
    result = run(agent)
    assert mcp.calls == []
    assert result.status == "completed" and result.report.title == "Bitti"


def test_full_context_window_explains_what_to_do() -> None:
    agent, _, _ = make_agent([message("model_context_window_exceeded", text_block("yarım"))])
    result = run(agent)
    assert result.status == "failed" and result.report is None
    assert "max_tool_result_chars" in result.error


def test_report_after_a_progress_note_is_parsed() -> None:
    agent, _, _ = make_agent([message("end_turn", text_block("Özetliyorum."), text_block(report_json("Rapor")))])
    result = run(agent)
    assert result.status == "completed" and result.report.title == "Rapor"


def test_setup_error_is_not_swallowed() -> None:
    agent, _, _ = make_agent([LLMSetupError("bakiye yetersiz")])
    with pytest.raises(LLMSetupError, match="bakiye"):
        run(agent)


def test_budget_makes_the_agent_finish_with_the_data_it_has() -> None:
    # Her sahte istek 100 girdi + 20 çıktı token: Opus 5.5 fiyatıyla 0.0008 USD.
    budget = RunBudget(0.0005)
    agent, llm, _ = make_agent(
        [tool_message(("finance__get_product_margins", {})), text_message(report_json("Eldeki veriyle"))]
    )
    result = run(agent, budget=budget)
    assert result.status == "budget_exceeded"
    assert result.report.title == "Eldeki veriyle"
    assert llm.calls[1]["tool_choice"] == {"type": "none"}
    assert llm.calls[1]["messages"][-1] == {"role": "user", "content": FINALIZE_MESSAGE}
    assert budget.spent_usd == pytest.approx(0.0016) == result.usage.cost_usd


def test_agent_does_not_start_after_the_budget_is_spent() -> None:
    agent, llm, _ = make_agent([])
    result = run(agent, budget=RunBudget(1, spent_usd=1))
    assert result.status == "budget_exceeded" and result.report is None
    assert "ajan çalıştırılmadı" in result.error
    assert llm.calls == []

    # Sentez ajanı, tamamlanan raporlar boşa gitmesin diye araçsız tek istekle yine çalışır.
    agent, llm, _ = make_agent([text_message(report_json("Sentez"))])
    result = run(agent, budget=RunBudget(1, spent_usd=1), essential=True)
    assert result.status == "budget_exceeded" and result.report.title == "Sentez"
    assert llm.calls[0]["tool_choice"] == {"type": "none"}


def test_refusal() -> None:
    refusal = message("refusal", stop_details=SimpleNamespace(category="cyber", explanation="Açıklama"))
    agent, _, _ = make_agent([refusal])
    result = run(agent)
    assert result.status == "refused"
    assert "cyber" in result.error
    assert result.report is None


@pytest.mark.parametrize(
    ("text", "summary"),
    [
        ("Düz metin yanıt", "Düz metin yanıt"),
        ('{"title": 1}', '{"title": 1}'),
        ("", "Model boş yanıt döndürdü."),
    ],
)
def test_unstructured_answer_is_wrapped(text: str, summary: str) -> None:
    agent, _, _ = make_agent([text_message(text)])
    result = run(agent)
    assert result.status == "unstructured"
    assert result.report.title == "Demo Ajanı"
    assert result.report.executive_summary == summary
    assert result.report.confidence == "low"
    assert result.report.data_gaps


def test_exception_marks_agent_failed() -> None:
    agent, _, _ = make_agent([RuntimeError("bağlantı koptu")])
    result = run(agent)
    assert result.status == "failed"
    assert result.error == "RuntimeError: bağlantı koptu"
    assert result.finished_at is not None


def test_pause_turn_continues_conversation() -> None:
    agent, llm, _ = make_agent([message("pause_turn", text_block("ara")), text_message(report_json())])
    result = run(agent)
    assert result.status == "completed"
    assert [item["role"] for item in llm.calls[1]["messages"]] == ["user", "assistant"]


def test_no_tools_when_no_server_connected() -> None:
    agent, llm, _ = make_agent([text_message(report_json())], mcp=FakeMCP(bindings=[], connected=[]))
    result = run(agent)
    assert result.status == "completed"
    assert llm.calls[0]["tools"] is None
    content = llm.calls[0]["messages"][0]["content"]
    assert "Şu MCP sunucularına bağlanılamadı: erp, finance" in content


def test_runtime_overrides() -> None:
    agent, _, _ = make_agent([])
    assert agent._resolve_runtime() == ("claude-opus-5-5", "medium", 3)
    settings = Settings(agents={"demo": AgentOverride(model="claude-sonnet-5-5", effort="low", max_tool_iterations=7)})
    agent, _, _ = make_agent([], settings=settings)
    assert agent._resolve_runtime() == ("claude-sonnet-5-5", "low", 7)


def test_user_message_sections() -> None:
    agent, _, _ = make_agent([], mcp=FakeMCP(connected=["erp"]))
    text = agent.build_user_message(AgentRequest(params=PARAMS, question="Soru?"))
    assert text.index("## Kullanıcının sorusu") < text.index("## Görev") < text.index("## Analiz parametreleri")
    assert "Varsayılan görev" in text
    assert "Şu MCP sunucularına bağlanılamadı: finance." in text
    assert "## Diğer ajanların bulguları" not in text
    assert "Bugünün tarihi:" in text


def test_validate_arguments() -> None:
    assert validate_arguments([], {"type": "object"}) == "Araç girdisi bir JSON nesnesi olmalıdır."
    assert validate_arguments({}, None) is None
    schema = {"type": "object", "properties": {"a": {"type": "object", "properties": {"b": {"type": "integer"}}}}}
    assert validate_arguments({"a": {"b": 1}}, schema) is None
    assert validate_arguments({"a": {"b": "x"}}, schema) == "a/b: 'x' is not of type 'integer'"
