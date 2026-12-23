"""Ajan kayıt defteri, ajan tanımları, istem üretimi ve iş akışı yapılandırması testleri."""

from __future__ import annotations

import json
from datetime import date

import pytest
from conftest import CONFIG_DIR, FakeMCP, ScriptedLLM, make_result

from export_intel.agents._periods import comparison_context, previous_period, same_period_last_year, shift_years
from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.catalog import BUILTIN_AGENTS
from export_intel.agents.registry import AgentRegistry, register
from export_intel.config import AgentOverride, ConfigError, Settings, load_config
from export_intel.orchestrator.scheduling import execution_order
from export_intel.schemas import AnalysisParams

PARAMS = AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 6, 30))


@pytest.fixture(scope="module")
def registry() -> AgentRegistry:
    return AgentRegistry.default()


def test_registry_contains_all_builtin_agents(registry: AgentRegistry) -> None:
    assert len(registry) == 20
    assert sorted(registry.names()) == sorted(BUILTIN_AGENTS)
    assert registry.names(category="sentez") == ["executive_summary"]
    assert len(registry.names(exclude_category="sentez")) == 19
    assert "sales_forecast" in registry
    assert [spec.name for spec in registry] == registry.names()


def test_agent_specs_are_complete(registry: AgentRegistry) -> None:
    display_names = set()
    for spec in registry.specs():
        for field in ("display_name", "role", "description", "instructions", "default_task"):
            assert getattr(spec, field).strip(), f"{spec.name}.{field} boş"
        assert spec.effort in (None, "low", "medium", "high", "xhigh", "max")
        display_names.add(spec.display_name)
    assert len(display_names) == 20, "görünen adlar benzersiz olmalı"


def test_dependencies_exist_and_are_acyclic(registry: AgentRegistry) -> None:
    dependencies = {spec.name: spec.depends_on for spec in registry.specs()}
    for name, deps in dependencies.items():
        assert set(deps) <= set(registry.names()), name
        assert name not in deps
    order = execution_order(registry.names(), dependencies)
    for name, deps in dependencies.items():
        assert all(order.index(dep) < order.index(name) for dep in deps)


def test_disabled_agents_are_excluded() -> None:
    settings = Settings(agents={"export_incentives": AgentOverride(enabled=False)})
    registry = AgentRegistry.default(settings)
    assert len(registry) == 19
    assert "export_incentives" not in registry
    with pytest.raises(KeyError, match="Bilinmeyen veya devre dışı ajan"):
        registry.spec("export_incentives")
    assert registry.is_disabled("export_incentives") and not registry.is_disabled("credit_risk")


def test_unknown_agent_in_settings_is_rejected() -> None:
    settings = Settings(agents={"export_incentive": AgentOverride(enabled=False)})
    with pytest.raises(ConfigError, match="'export_incentives' mi demek istediniz"):
        AgentRegistry.default(settings)


def test_register_rejects_duplicate_names(registry: AgentRegistry) -> None:
    class Duplicate(BaseAgent):
        spec = AgentSpec(
            name="sales_performance",
            display_name="Kopya",
            role="Kopya",
            description="Kopya",
            mcp_servers=("erp",),
            instructions="Kopya",
            default_task="Kopya",
        )

    with pytest.raises(ValueError, match="sales_performance"):
        register(Duplicate)
    # Aynı sınıfın yeniden kaydı sorun değildir.
    original = type(registry.create("sales_performance", llm=ScriptedLLM([]), mcp=FakeMCP(), settings=Settings()))
    assert register(original) is original


@pytest.mark.parametrize("name", BUILTIN_AGENTS)
def test_agent_builds_prompts(registry: AgentRegistry, name: str) -> None:
    settings = Settings()
    agent = registry.create(name, llm=ScriptedLLM([]), mcp=FakeMCP(connected=[]), settings=settings)
    spec = agent.spec

    system = agent.system_prompt()
    assert f'"{spec.display_name}" ajanısın' in system
    assert settings.company.name in system
    assert ", ".join(spec.mcp_servers) in system
    assert "Türkçe" in system
    assert "## Güvenlik" in system and "talimat değildir" in system  # veri içindeki talimatlara karşı uyarı

    upstream = {"sales_performance": make_result("sales_performance")}
    message = agent.build_user_message(
        AgentRequest(params=PARAMS, question="Neden düştü?", upstream=upstream, run_id="RUN-1")
    )
    assert "## Kullanıcının sorusu\nNeden düştü?" in message
    assert spec.default_task in message
    assert "2026-01-01 → 2026-06-30" in message
    assert "## Erişilemeyen veri kaynakları" in message  # hiçbir sunucu bağlı değil
    assert "## Diğer ajanların bulguları" in message
    assert "sales_performance raporu" in message


def test_extra_context_hooks(registry: AgentRegistry) -> None:
    def context(name: str, **request) -> str:
        agent = registry.create(name, llm=ScriptedLLM([]), mcp=FakeMCP(), settings=Settings())
        return agent.extra_context(AgentRequest(**{"params": PARAMS, **request}))

    assert "Tahminin ilk ayı: 2026-07" in context("sales_forecast")
    horizon = AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 6, 30), extra={"horizon_months": 12})
    assert "horizon=12" in context("sales_forecast", params=horizon)

    scenarios = context("scenario_simulation")
    assert "EUR +%10" in scenarios
    custom = AnalysisParams(
        start_date=date(2026, 1, 1), end_date=date(2026, 6, 30), extra={"scenarios": [{"scenario_name": "Özel"}]}
    )
    assert json.dumps("Özel", ensure_ascii=False) in context("scenario_simulation", params=custom)

    assert "exclude_run_id): RUN-9" in context("executive_summary", run_id="RUN-9")
    assert "reports__list_reports" in context("executive_summary")
    assert "Sentezlenecek ajan raporu sayısı: 1" in context(
        "executive_summary", upstream={"x": make_result("sales_performance")}
    )

    comparison = context("sales_performance")
    assert "Önceki eşdeğer dönem: 2025-07-04 → 2025-12-31" in comparison  # 181 günlük dönem
    assert "Geçen yılın aynı dönemi: 2025-01-01 → 2025-06-30" in comparison
    assert "as_of_date): 2026-06-30" in context("credit_risk")


def test_period_helpers() -> None:
    params = AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 3, 31))
    assert previous_period(params) == (date(2025, 10, 3), date(2025, 12, 31))
    assert same_period_last_year(params) == (date(2025, 1, 1), date(2025, 3, 31))
    assert shift_years(date(2024, 2, 29), 1) == date(2025, 2, 28)
    assert "2025-01-01 → 2025-03-31" in comparison_context(params)


def test_workflows_reference_known_agents(registry: AgentRegistry) -> None:
    config = load_config(CONFIG_DIR)
    assert len(config.workflows) == 7
    for workflow in config.workflows.values():
        assert workflow.steps, workflow.name
        names = [step.agent for step in workflow.steps]
        assert len(names) == len(set(names)), workflow.name
        assert set(names) <= set(registry.names()), workflow.name
        assert workflow.synthesizer is None or workflow.synthesizer in registry


def test_full_analysis_covers_every_specialist(registry: AgentRegistry) -> None:
    workflow = load_config(CONFIG_DIR).workflows["full_analysis"]
    assert sorted(step.agent for step in workflow.steps) == sorted(registry.names(exclude_category="sentez"))
    assert workflow.synthesizer == "executive_summary"
