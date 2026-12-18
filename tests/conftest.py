"""Testler için ortak fikstürler ve sahte (fake) Claude / MCP bileşenleri."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from export_intel.data import store as store_module
from export_intel.data.store import DataStore
from export_intel.mcp_client.manager import MCPToolBinding, ToolCallOutcome
from export_intel.sample_data import write_sample_data
from export_intel.schemas import AgentReport, AgentResult, AnalysisParams, RunOutcome

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "config"

#: Örnek veri seti: 2024-06 → 2026-11 (30 ay).
SAMPLE_MONTHS = 30
SAMPLE_END_MONTH = "2026-11"
SAMPLE_SEED = 7


# ---------------------------------------------------------------------------
# Veri fikstürleri
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def sample_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("sample_data")
    write_sample_data(directory, months=SAMPLE_MONTHS, end_month=SAMPLE_END_MONTH, seed=SAMPLE_SEED)
    return directory


@pytest.fixture(scope="session")
def _shared_sample_store(sample_dir: Path) -> DataStore:
    return DataStore(sample_dir)


@pytest.fixture
def sample_store(_shared_sample_store: DataStore, monkeypatch: pytest.MonkeyPatch) -> DataStore:
    """MCP sunucu araçlarının kullandığı süreç geneli veri deposunu örnek veriye yönlendirir."""
    monkeypatch.setattr(store_module, "_STORE", _shared_sample_store)
    return _shared_sample_store


@pytest.fixture
def make_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., DataStore]:
    """Verilen tablolarla (satır listesi veya DataFrame) CSV veri dizini oluşturur."""
    counter = {"value": 0}

    def _make(tables: dict[str, list[dict[str, Any]] | pd.DataFrame], *, activate: bool = True) -> DataStore:
        counter["value"] += 1
        directory = tmp_path / f"data_{counter['value']}"
        directory.mkdir()
        for name, rows in tables.items():
            frame = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
            frame.to_csv(directory / f"{name}.csv", index=False, encoding="utf-8")
        data_store = DataStore(directory)
        if activate:
            monkeypatch.setattr(store_module, "_STORE", data_store)
        return data_store

    return _make


# ---------------------------------------------------------------------------
# Sahte Claude yanıtları
# ---------------------------------------------------------------------------


def usage(input_tokens: int = 100, output_tokens: int = 20) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )


def text_message(text: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)], usage=usage())


def tool_message(*calls: tuple[str, dict[str, Any]]) -> SimpleNamespace:
    content = [
        SimpleNamespace(type="tool_use", id=f"tu_{index}", name=name, input=arguments)
        for index, (name, arguments) in enumerate(calls)
    ]
    return SimpleNamespace(stop_reason="tool_use", content=content, usage=usage())


def report_dict(title: str = "Test raporu", **overrides: Any) -> dict[str, Any]:
    report = {
        "title": title,
        "executive_summary": f"{title} özeti.",
        "key_findings": [{"finding": "Ciro arttı", "evidence": "erp__get_sales_summary", "impact": "high"}],
        "metrics": [{"name": "Ciro", "value": 1250000.0, "unit": "USD", "period": "2026", "comment": ""}],
        "recommendations": [
            {
                "action": "Almanya'da fiyat güncelle",
                "rationale": "Marj baskısı",
                "priority": "high",
                "owner": "Satış",
                "expected_impact": "+%2 marj",
            }
        ],
        "risks": ["Kur riski"],
        "data_gaps": [],
        "confidence": "medium",
        "detailed_analysis_markdown": "## Ayrıntı\nMetin",
    }
    report.update(overrides)
    return report


def report_json(title: str = "Test raporu", **overrides: Any) -> str:
    return json.dumps(report_dict(title, **overrides), ensure_ascii=False)


def make_result(agent: str, *, status: str = "completed", title: str | None = None, **fields: Any) -> AgentResult:
    """Rapor arşivi ve raporlama testleri için hazır ajan sonucu."""
    report = AgentReport.model_validate(report_dict(title or f"{agent} raporu")) if status == "completed" else None
    values: dict[str, Any] = {
        "agent": agent,
        "display_name": agent.replace("_", " ").title(),
        "task": f"{agent} görevi",
        "model": "claude-opus-5-5",
        "status": status,
        "report": report,
        "iterations": 2,
    }
    values.update(fields)
    return AgentResult(**values)


def make_outcome(
    run_id: str,
    results: list[AgentResult],
    *,
    synthesis: AgentResult | None = None,
    kind: str = "workflow",
    title: str = "Test çalıştırması",
    **fields: Any,
) -> RunOutcome:
    values: dict[str, Any] = {
        "run_id": run_id,
        "kind": kind,
        "title": title,
        "workflow": "monthly_review" if kind == "workflow" else None,
        "params": AnalysisParams(start_date=date(2026, 1, 1), end_date=date(2026, 6, 30)),
        "results": {result.agent: result for result in results},
        "synthesis": synthesis,
    }
    values.update(fields)
    return RunOutcome(**values)


class ScriptedLLM:
    """Sırayla önceden tanımlı yanıtları döndüren sahte Claude istemcisi.

    Bir yanıt çağrılabilir ise istek argümanlarıyla çağrılır; ``Exception`` ise fırlatılır.
    """

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response(kwargs) if callable(response) else response

    async def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Sahte MCP bağlantı yöneticisi
# ---------------------------------------------------------------------------

SALES_SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"start_date": {"type": "string"}, "limit": {"type": "integer"}},
    "additionalProperties": False,
}


def binding(server: str, tool: str, schema: dict[str, Any] | None = None) -> MCPToolBinding:
    return MCPToolBinding(
        server=server,
        tool=tool,
        qualified_name=f"{server}__{tool}",
        description=f"{tool} açıklaması",
        input_schema=schema or {"type": "object", "properties": {}},
    )


class FakeMCP:
    def __init__(
        self,
        bindings: list[MCPToolBinding] | None = None,
        connected: list[str] | None = None,
        result_text: str = '{"meta": {}, "data": {"ok": true}}',
    ) -> None:
        if bindings is None:
            bindings = [
                binding("erp", "get_sales_summary", SALES_SUMMARY_SCHEMA),
                binding("finance", "get_product_margins"),
                binding("trade", "get_tariff_rates"),
            ]
        self._bindings = {item.qualified_name: item for item in bindings}
        self.connected_servers = sorted(connected if connected is not None else {item.server for item in bindings})
        self.failed_servers: dict[str, str] = {}
        self.result_text = result_text
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def tools_for(self, servers: Any) -> list[dict[str, Any]]:
        wanted = set(servers)
        return [item.to_anthropic() for name, item in sorted(self._bindings.items()) if item.server in wanted]

    def binding(self, name: str) -> MCPToolBinding | None:
        return self._bindings.get(name)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolCallOutcome:
        self.calls.append((name, arguments))
        return ToolCallOutcome(text=self.result_text, is_error=False)
