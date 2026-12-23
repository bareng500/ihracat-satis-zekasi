"""Paylaşılan veri modelleri ve JSON şemaları testleri."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import jsonschema
import pytest
from conftest import make_outcome, make_result, report_dict, usage

from export_intel.schemas import (
    AGENT_REPORT_SCHEMA,
    AgentReport,
    AnalysisParams,
    ExecutionPlan,
    UsageStats,
    plan_schema,
)


def _objects(schema: Any):
    """Şemadaki tüm nesne tanımlarını gezer."""
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield schema
        for value in schema.values():
            yield from _objects(value)
    elif isinstance(schema, list):
        for value in schema:
            yield from _objects(value)


@pytest.mark.parametrize("schema", [AGENT_REPORT_SCHEMA, plan_schema(["a", "b"])], ids=["report", "plan"])
def test_schemas_are_strict_for_structured_outputs(schema: dict) -> None:
    jsonschema.Draft202012Validator.check_schema(schema)
    for item in _objects(schema):
        assert item["additionalProperties"] is False
        assert item["required"] == list(item["properties"])


def test_report_schema_matches_pydantic_model() -> None:
    report = report_dict()
    jsonschema.validate(report, AGENT_REPORT_SCHEMA)
    assert AgentReport.model_validate(report).model_dump() == report
    assert set(AGENT_REPORT_SCHEMA["properties"]) == set(AgentReport.model_fields)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**report, "confidence": "çok"}, AGENT_REPORT_SCHEMA)


def test_plan_schema_restricts_agent_names() -> None:
    schema = plan_schema(["sales_performance", "credit_risk"])
    plan = {"reasoning": "r", "steps": [{"agent": "credit_risk", "task": "t"}], "needs_synthesis": False}
    jsonschema.validate(plan, schema)
    assert ExecutionPlan.model_validate(plan).steps[0].agent == "credit_risk"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**plan, "steps": [{"agent": "yok", "task": "t"}]}, schema)


@pytest.mark.parametrize(
    ("months", "today", "expected"),
    [
        (12, date(2026, 12, 19), (date(2025, 12, 1), date(2026, 11, 30))),
        (1, date(2026, 3, 1), (date(2026, 2, 1), date(2026, 2, 28))),
        (3, date(2026, 1, 15), (date(2025, 10, 1), date(2025, 12, 31))),
        (24, date(2024, 3, 31), (date(2022, 3, 1), date(2024, 2, 29))),
    ],
)
def test_last_months(months: int, today: date, expected: tuple[date, date]) -> None:
    params = AnalysisParams.last_months(months, today=today, countries=["Almanya"])
    assert (params.start_date, params.end_date) == expected
    assert params.countries == ["Almanya"]


def test_params_prompt() -> None:
    params = AnalysisParams(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 6, 30),
        countries=["Almanya", "Fransa"],
        extra={"horizon_months": 12},
    )
    text = params.to_prompt()
    assert "2026-01-01 → 2026-06-30" in text
    assert "Ülkeler: Almanya, Fransa" in text
    assert "Ürün kategorileri: Tümü" in text
    assert "- horizon_months: 12" in text


def test_usage_stats() -> None:
    stats = UsageStats()
    stats.add(None)
    assert stats.requests == 0
    stats.add(usage(100, 10))
    stats.add(usage(50, 5))
    other = UsageStats(requests=1, input_tokens=1, output_tokens=1, cache_read_input_tokens=7)
    stats.merge(other)
    assert stats.model_dump() == {
        "cost_usd": 0.0,
        "unpriced_requests": 2,  # model belirtilmedi
        "requests": 3,
        "input_tokens": 151,
        "output_tokens": 16,
        "cache_read_input_tokens": 7,
        "cache_creation_input_tokens": 0,
    }


def test_agent_result_context_json() -> None:
    failed = make_result("credit_risk", status="failed", error="Zaman aşımı")
    assert json.loads(failed.context_json()) == {"status": "failed", "error": "Zaman aşımı"}
    assert not failed.has_report
    completed = make_result("credit_risk")
    assert json.loads(completed.context_json())["title"] == "credit_risk raporu"


def test_run_outcome_final_result_and_usage() -> None:
    first = make_result("sales_performance", usage=UsageStats(requests=2, input_tokens=10))
    second = make_result("credit_risk", usage=UsageStats(requests=1, input_tokens=5))
    synthesis = make_result("executive_summary", usage=UsageStats(requests=1, input_tokens=1))

    single = make_outcome("r1", [first], kind="agent")
    assert single.final_result() is first

    multiple = make_outcome("r2", [first, second])
    assert multiple.final_result() is None

    synthesized = make_outcome("r3", [first, second], synthesis=synthesis, planner_usage=UsageStats(requests=1))
    assert synthesized.final_result() is synthesis
    assert [item.agent for item in synthesized.all_results()] == ["sales_performance", "credit_risk", "executive_summary"]
    total = synthesized.total_usage()
    assert total.requests == 5
    assert total.input_tokens == 16
