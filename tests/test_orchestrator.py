"""Orkestratör uçtan uca testleri: sahte Claude istemcisi ve sahte MCP bağlantı yöneticisiyle."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import CONFIG_DIR, FakeMCP, report_json, text_message, usage

from export_intel.config import AgentOverride, load_config
from export_intel.orchestrator import Orchestrator, PlanningError
from export_intel.orchestrator import orchestrator as orchestrator_module
from export_intel.schemas import AnalysisParams

DISPLAY_NAME = re.compile(r'görevli "(.+?)" ajanısın')


class FakeManager(FakeMCP):
    """``MCPConnectionManager`` yerine geçen, alt süreç başlatmayan sahte yönetici."""

    instances: list[FakeManager] = []
    unreachable: set[str] = set()

    def __init__(
        self, servers: dict, *, data_dir=None, reports_dir=None, max_result_chars: int = 60000, privacy_args=()
    ) -> None:
        super().__init__(bindings=[], connected=[])
        self.configs = servers
        self.data_dir = data_dir
        self.reports_dir = reports_dir
        self.privacy_args = list(privacy_args)
        self.requested: list[str] = []
        FakeManager.instances.append(self)

    async def __aenter__(self) -> FakeManager:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def connect(self, names) -> None:
        self.requested = list(names)
        self.connected_servers = sorted(name for name in self.requested if name not in self.unreachable)
        self.failed_servers = {name: "bağlantı reddedildi" for name in self.requested if name in self.unreachable}


class RecordingLLM:
    """Planlayıcı isteğine plan, ajan isteklerine ajanın görünen adıyla rapor döndürür."""

    def __init__(self, *, plan: Any = None, failing: set[str] | None = None) -> None:
        self.plan = plan
        self.failing = failing or set()
        self.calls: list[dict[str, Any]] = []
        self.active = 0
        self.max_active = 0

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        schema = kwargs.get("output_schema") or {}
        if "steps" in schema.get("properties", {}):
            if isinstance(self.plan, str):
                return text_message(self.plan)
            if isinstance(self.plan, dict):
                return text_message(json.dumps(self.plan, ensure_ascii=False))
            return self.plan  # hazır yanıt nesnesi (ör. reddetme)

        display_name = DISPLAY_NAME.search(kwargs["system"]).group(1)
        if display_name in self.failing:
            raise RuntimeError(f"{display_name} çöktü")
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.005)
        self.active -= 1
        return text_message(report_json(display_name))

    async def close(self) -> None:
        return None

    def agent_calls(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if DISPLAY_NAME.search(call["system"])]

    def message_for(self, display_name: str) -> str:
        for call in self.agent_calls():
            if f'"{display_name}" ajanısın' in call["system"]:
                return call["messages"][0]["content"]
        raise AssertionError(f"{display_name} çağrılmadı")

    def order(self) -> list[str]:
        return [DISPLAY_NAME.search(call["system"]).group(1) for call in self.agent_calls()]


PARAMS = AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 6, 30))


@pytest.fixture(autouse=True)
def fake_manager(monkeypatch: pytest.MonkeyPatch):
    FakeManager.instances = []
    FakeManager.unreachable = set()
    monkeypatch.setattr(orchestrator_module, "MCPConnectionManager", FakeManager)
    return FakeManager


@pytest.fixture
def config(tmp_path: Path):
    return load_config(CONFIG_DIR, data_dir=tmp_path / "data", reports_dir=tmp_path / "reports")


def make_orchestrator(config, **llm_options: Any) -> tuple[Orchestrator, RecordingLLM]:
    llm = RecordingLLM(**llm_options)
    return Orchestrator(config, llm=llm), llm


def display(orchestrator: Orchestrator, name: str) -> str:
    return orchestrator.registry.spec(name).display_name


def test_workflow_runs_agents_in_dependency_order_and_writes_reports(config) -> None:
    orchestrator, llm = make_orchestrator(config)
    outcome = asyncio.run(orchestrator.run_workflow("quarterly_forecast", PARAMS))

    agents = ["demand_seasonality", "sales_forecast", "inventory_supply", "currency_risk", "scenario_simulation"]
    assert outcome.kind == "workflow" and outcome.workflow == "quarterly_forecast"
    assert outcome.title == "Çeyreklik Tahmin ve Planlama"
    assert list(outcome.results) == ["demand_seasonality", "currency_risk", "sales_forecast", "inventory_supply",
                                     "scenario_simulation"]
    assert all(result.status == "completed" for result in outcome.results.values())
    assert outcome.synthesis is not None and outcome.synthesis.agent == "executive_summary"
    assert outcome.synthesis.status == "completed"
    assert outcome.final_result() is outcome.synthesis

    order = llm.order()
    position = {name: order.index(display(orchestrator, name)) for name in agents}
    assert position["demand_seasonality"] < position["sales_forecast"] < position["inventory_supply"]
    assert position["sales_forecast"] < position["scenario_simulation"]
    assert position["currency_risk"] < position["scenario_simulation"]
    assert order[-1] == display(orchestrator, "executive_summary")

    # Bağımlı ajan yalnızca bu çalıştırmadaki bağımlılıklarının bulgularını alır.
    scenario = llm.message_for(display(orchestrator, "scenario_simulation"))
    assert "(`sales_forecast`)" in scenario and "(`currency_risk`)" in scenario
    assert "(`product_profitability`)" not in scenario
    assert "(`demand_seasonality`)" not in scenario

    synthesis = llm.message_for(display(orchestrator, "executive_summary"))
    assert all(f"(`{name}`)" in synthesis for name in agents)
    assert outcome.run_id in synthesis

    manager = FakeManager.instances[-1]
    assert manager.requested == orchestrator.required_servers([*agents, "executive_summary"])
    assert "reports" in manager.requested
    assert manager.data_dir == config.settings.data_dir
    # Gizlilik modu varsayılan olarak iletişim bilgilerini maskeler; bayrak sunuculara iletilir.
    assert manager.privacy_args == ["--redact-contact-details"]
    assert outcome.connected_servers == manager.requested
    assert outcome.failed_servers == {}

    run_dir = Path(outcome.output_dir)
    assert run_dir == config.settings.reports_dir / outcome.run_id
    assert (run_dir / "summary.md").is_file()
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert manifest["synthesizer"] == "executive_summary"
    assert set(manifest["agents"]) == {*agents, "executive_summary"}
    assert manifest["usage"]["requests"] == 6
    for name in [*agents, "executive_summary"]:
        assert (run_dir / "agents" / f"{name}.json").is_file()
        assert (run_dir / "agents" / f"{name}.md").is_file()


def test_unreachable_servers_are_reported(config) -> None:
    FakeManager.unreachable = {"market"}
    orchestrator, llm = make_orchestrator(config)
    outcome = asyncio.run(orchestrator.run_workflow("quarterly_forecast", PARAMS))
    assert outcome.failed_servers == {"market": "bağlantı reddedildi"}
    assert "market" not in outcome.connected_servers
    message = llm.message_for(display(orchestrator, "sales_forecast"))
    assert "Şu MCP sunucularına bağlanılamadı: market." in message
    summary = (Path(outcome.output_dir) / "summary.md").read_text(encoding="utf-8")
    assert "Erişilemeyen MCP sunucuları" in summary


def test_run_single_agent(config) -> None:
    orchestrator, llm = make_orchestrator(config)
    outcome = asyncio.run(orchestrator.run_agent("product_profitability", PARAMS, task="Özel görev", question="Neden?"))
    assert outcome.kind == "agent"
    assert outcome.synthesis is None
    assert list(outcome.results) == ["product_profitability"]
    assert outcome.final_result() is outcome.results["product_profitability"]
    assert FakeManager.instances[-1].requested == ["erp", "finance", "fx", "logistics"]
    message = llm.message_for(display(orchestrator, "product_profitability"))
    assert "Özel görev" in message and "Neden?" in message


def test_default_params_use_lookback(config) -> None:
    orchestrator, _ = make_orchestrator(config)
    params = orchestrator.default_params(countries=["Almanya"])
    assert params.countries == ["Almanya"]
    months = (params.end_date.year - params.start_date.year) * 12 + params.end_date.month - params.start_date.month + 1
    assert months == config.settings.orchestrator.default_lookback_months


def test_unknown_agent_and_workflow(config) -> None:
    orchestrator, _ = make_orchestrator(config)
    with pytest.raises(KeyError, match="Bilinmeyen veya devre dışı ajan"):
        asyncio.run(orchestrator.run_agent("yok", PARAMS))
    with pytest.raises(KeyError, match="Bilinmeyen iş akışı"):
        asyncio.run(orchestrator.run_workflow("yok", PARAMS))
    assert FakeManager.instances == []  # bağlantı kurulmadan hata verilir


def test_disabled_agent_is_skipped_in_workflow(config) -> None:
    config.settings.agents["credit_risk"] = AgentOverride(enabled=False)
    orchestrator, _ = make_orchestrator(config)
    outcome = asyncio.run(orchestrator.run_workflow("monthly_review", PARAMS))
    assert "credit_risk" not in outcome.results
    assert len(outcome.results) == 5


def test_disabled_synthesizer_is_not_run(config) -> None:
    config.settings.agents["executive_summary"] = AgentOverride(enabled=False)
    orchestrator, _ = make_orchestrator(config)
    outcome = asyncio.run(orchestrator.run_workflow("customer_360", PARAMS))
    assert outcome.synthesis is None
    assert len(outcome.results) == 5


def test_failing_agent_does_not_stop_the_run(config) -> None:
    orchestrator, llm = make_orchestrator(config)
    llm.failing = {display(orchestrator, "sales_forecast")}
    outcome = asyncio.run(orchestrator.run_workflow("quarterly_forecast", PARAMS))
    failed = outcome.results["sales_forecast"]
    assert failed.status == "failed"
    assert "çöktü" in failed.error
    others = [result for name, result in outcome.results.items() if name != "sales_forecast"]
    assert all(result.status == "completed" for result in others)
    # Bağımlı ajan, başarısız bağımlılığın durumunu bağlam olarak alır.
    scenario = llm.message_for(display(orchestrator, "scenario_simulation"))
    assert '"status": "failed"' in scenario
    assert outcome.synthesis.status == "completed"


def test_agent_creation_error_becomes_failed_result(config, monkeypatch: pytest.MonkeyPatch) -> None:
    orchestrator, _ = make_orchestrator(config)
    original = orchestrator.registry.create

    def create(name, **kwargs):
        if name == "credit_risk":
            raise RuntimeError("başlatılamadı")
        return original(name, **kwargs)

    monkeypatch.setattr(orchestrator.registry, "create", create)
    outcome = asyncio.run(orchestrator.run_workflow("monthly_review", PARAMS))
    result = outcome.results["credit_risk"]
    assert result.status == "failed"
    assert result.error == "RuntimeError: başlatılamadı"
    assert result.display_name == display(orchestrator, "credit_risk")


@pytest.mark.parametrize("limit", [1, 3])
def test_parallelism_limit(config, limit: int) -> None:
    config.settings.orchestrator.max_parallel_agents = limit
    orchestrator, llm = make_orchestrator(config)
    outcome = asyncio.run(orchestrator.run_workflow("full_analysis", PARAMS))
    assert len(outcome.results) == 19
    assert all(result.status == "completed" for result in outcome.all_results())
    assert 1 <= llm.max_active <= limit
    if limit > 1:
        assert llm.max_active > 1


def test_ask_uses_plan_and_synthesis(config) -> None:
    plan = {
        "reasoning": "Satış ve kredi riski birlikte incelenmeli.",
        "steps": [
            {"agent": "sales_performance", "task": "Almanya satışlarını incele"},
            {"agent": "sales_performance", "task": "Tekrar"},
            {"agent": "yok", "task": "Bilinmeyen"},
            {"agent": "credit_risk", "task": "Almanya alacaklarını incele"},
        ],
        "needs_synthesis": True,
    }
    orchestrator, llm = make_orchestrator(config, plan=plan)
    question = "Almanya'da satışlar neden düştü?"
    outcome = asyncio.run(orchestrator.ask(question, PARAMS))
    assert outcome.kind == "question" and outcome.title == question
    assert [step.agent for step in outcome.plan.steps] == ["sales_performance", "credit_risk"]
    assert list(outcome.results) == ["sales_performance", "credit_risk"]
    assert outcome.synthesis is not None
    assert outcome.planner_usage.requests == 1
    assert outcome.total_usage().requests == 4
    assert "Almanya satışlarını incele" in llm.message_for(display(orchestrator, "sales_performance"))
    assert question in llm.message_for(display(orchestrator, "executive_summary"))


def test_ask_single_agent_without_synthesis(config) -> None:
    plan = {"reasoning": "", "steps": [{"agent": "credit_risk", "task": "t"}], "needs_synthesis": True}
    orchestrator, _ = make_orchestrator(config, plan=plan)
    outcome = asyncio.run(orchestrator.ask("x" * 100, PARAMS))
    assert outcome.synthesis is None
    assert outcome.title == "x" * 77 + "..."


def test_ask_with_empty_plan_uses_synthesizer(config) -> None:
    orchestrator, _ = make_orchestrator(config, plan={"reasoning": "", "steps": [], "needs_synthesis": False})
    outcome = asyncio.run(orchestrator.ask("Önceki raporlara göre durum ne?", PARAMS))
    assert list(outcome.results) == ["executive_summary"]
    assert outcome.synthesis is None


def test_ask_with_unparsable_plan_falls_back(config) -> None:
    orchestrator, _ = make_orchestrator(config, plan="bu bir JSON değil")
    outcome = asyncio.run(orchestrator.ask("Genel durum?", PARAMS))
    assert list(outcome.results) == ["sales_performance", "product_profitability", "sales_forecast"]
    assert all(step.task == "Genel durum?" for step in outcome.plan.steps)
    assert outcome.synthesis is not None


def test_ask_planner_refusal_raises(config) -> None:
    refusal = SimpleNamespace(stop_reason="refusal", content=[], usage=usage())
    orchestrator, _ = make_orchestrator(config, plan=refusal)
    with pytest.raises(PlanningError, match="reddetti"):
        asyncio.run(orchestrator.ask("Soru", PARAMS))


def test_planner_request(config) -> None:
    orchestrator, llm = make_orchestrator(config, plan={"reasoning": "", "steps": [], "needs_synthesis": False})
    plan, planner_usage = asyncio.run(orchestrator.planner.plan("Soru", PARAMS))
    assert plan.steps == []
    assert planner_usage.input_tokens == usage().input_tokens
    request = llm.calls[0]
    assert request["model"] == config.settings.orchestrator_model
    assert request["effort"] == "high"
    assert request["max_tokens"] == 16000
    names = request["output_schema"]["properties"]["steps"]["items"]["properties"]["agent"]["enum"]
    assert len(names) == 19 and "executive_summary" not in names
    system = request["system"]
    assert "`sales_forecast`" in system and "(bağımlılıklar: demand_seasonality)" in system
    assert "`executive_summary`" not in system
    assert "## Kullanıcının sorusu\nSoru" in request["messages"][0]["content"]
