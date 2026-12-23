"""Ajanlar, orkestratör ve raporlama katmanı arasında paylaşılan veri modelleri."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from export_intel.pricing import PriceBook

Level = Literal["high", "medium", "low"]
AgentStatus = Literal[
    "pending", "completed", "unstructured", "max_iterations", "budget_exceeded", "refused", "failed"
]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Ajan raporu (yapılandırılmış çıktı)
# ---------------------------------------------------------------------------


class Finding(BaseModel):
    finding: str
    evidence: str
    impact: Level


class Metric(BaseModel):
    name: str
    value: float
    unit: str
    period: str
    comment: str


class Recommendation(BaseModel):
    action: str
    rationale: str
    priority: Level
    owner: str
    expected_impact: str


class AgentReport(BaseModel):
    title: str
    executive_summary: str
    key_findings: list[Finding] = Field(default_factory=list)
    metrics: list[Metric] = Field(default_factory=list)
    recommendations: list[Recommendation] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    data_gaps: list[str] = Field(default_factory=list)
    confidence: Level = "medium"
    detailed_analysis_markdown: str = ""


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_STR: dict[str, Any] = {"type": "string"}
_LEVEL: dict[str, Any] = {"type": "string", "enum": ["high", "medium", "low"]}

#: Claude'un nihai yanıtını kısıtlayan JSON şeması (structured outputs).
AGENT_REPORT_SCHEMA: dict[str, Any] = _object(
    {
        "title": _STR,
        "executive_summary": _STR,
        "key_findings": {
            "type": "array",
            "items": _object({"finding": _STR, "evidence": _STR, "impact": _LEVEL}),
        },
        "metrics": {
            "type": "array",
            "items": _object(
                {"name": _STR, "value": {"type": "number"}, "unit": _STR, "period": _STR, "comment": _STR}
            ),
        },
        "recommendations": {
            "type": "array",
            "items": _object(
                {
                    "action": _STR,
                    "rationale": _STR,
                    "priority": _LEVEL,
                    "owner": _STR,
                    "expected_impact": _STR,
                }
            ),
        },
        "risks": {"type": "array", "items": _STR},
        "data_gaps": {"type": "array", "items": _STR},
        "confidence": _LEVEL,
        "detailed_analysis_markdown": _STR,
    }
)


# ---------------------------------------------------------------------------
# Planlama
# ---------------------------------------------------------------------------


class PlanStep(BaseModel):
    agent: str
    task: str


class ExecutionPlan(BaseModel):
    reasoning: str = ""
    steps: list[PlanStep] = Field(default_factory=list)
    needs_synthesis: bool = True


def plan_schema(agent_names: list[str]) -> dict[str, Any]:
    """Orkestratörün ajan seçim planı için JSON şeması."""
    return _object(
        {
            "reasoning": _STR,
            "steps": {
                "type": "array",
                "items": _object({"agent": {"type": "string", "enum": agent_names}, "task": _STR}),
            },
            "needs_synthesis": {"type": "boolean"},
        }
    )


# ---------------------------------------------------------------------------
# Analiz parametreleri
# ---------------------------------------------------------------------------


class AnalysisParams(BaseModel):
    start_date: date
    end_date: date
    countries: list[str] = Field(default_factory=list)
    product_categories: list[str] = Field(default_factory=list)
    customer_ids: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def last_months(cls, months: int = 12, *, today: date | None = None, **kwargs: Any) -> AnalysisParams:
        """Bugünden önceki son ``months`` tam ayı kapsayan parametreler üretir."""
        today = today or date.today()
        end = today.replace(day=1) - timedelta(days=1)
        index = end.year * 12 + (end.month - 1) - (months - 1)
        start = date(index // 12, index % 12 + 1, 1)
        return cls(start_date=start, end_date=end, **kwargs)

    def to_prompt(self) -> str:
        def _fmt(values: list[str]) -> str:
            return ", ".join(values) if values else "Tümü"

        lines = [
            f"- Analiz dönemi: {self.start_date.isoformat()} → {self.end_date.isoformat()}"
            " (araçlarda start_date / end_date olarak kullan)",
            f"- Ülkeler: {_fmt(self.countries)}",
            f"- Ürün kategorileri: {_fmt(self.product_categories)}",
            f"- Müşteriler: {_fmt(self.customer_ids)}",
        ]
        for key, value in self.extra.items():
            lines.append(f"- {key}: {value}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Çalıştırma sonuçları
# ---------------------------------------------------------------------------


class ToolCallRecord(BaseModel):
    tool: str
    server: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    is_error: bool = False
    duration_ms: int = 0
    result_preview: str = ""


class UsageStats(BaseModel):
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    #: Tahmini maliyet (USD); fiyatı bilinmeyen modellerin istekleri dahil değildir.
    cost_usd: float = 0.0
    unpriced_requests: int = 0

    def add(self, usage: Any, *, model: str | None = None, prices: PriceBook | None = None) -> float:
        """Anthropic SDK `usage` nesnesini toplama ekler ve bu isteğin tahmini maliyetini (USD) döndürür.

        Sunucu tarafında yedek modele geçildiyse üst düzey alanlar yalnızca son denemeyi kapsar; her denemenin token
        sayısı ve modeli ``usage.iterations`` içindedir. ``model``, isteğin gönderildiği modeldir.
        """
        if usage is None:
            return 0.0
        prices = prices or PriceBook()
        self.requests += 1
        attempts = list(getattr(usage, "iterations", None) or [])
        if not any(getattr(attempt, "type", None) == "fallback_message" for attempt in attempts):
            attempts = [usage]
        cost, priced = 0.0, True
        for attempt in attempts:
            self.input_tokens += int(getattr(attempt, "input_tokens", 0) or 0)
            self.output_tokens += int(getattr(attempt, "output_tokens", 0) or 0)
            self.cache_read_input_tokens += int(getattr(attempt, "cache_read_input_tokens", 0) or 0)
            self.cache_creation_input_tokens += int(getattr(attempt, "cache_creation_input_tokens", 0) or 0)
            amount = prices.cost(attempt, getattr(attempt, "model", None) or model)
            if amount is None:
                amount = prices.cost(attempt, model)  # listede olmayan yedek model: istenen modelin fiyatı
            if amount is None:
                priced = False
            else:
                cost += amount
        self.cost_usd += cost
        self.unpriced_requests += 0 if priced else 1
        return cost

    def merge(self, other: UsageStats) -> None:
        self.requests += other.requests
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        self.cost_usd += other.cost_usd
        self.unpriced_requests += other.unpriced_requests


class AgentResult(BaseModel):
    agent: str
    display_name: str
    task: str
    model: str
    status: AgentStatus = "pending"
    report: AgentReport | None = None
    raw_text: str = ""
    error: str | None = None
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    usage: UsageStats = Field(default_factory=UsageStats)
    iterations: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def has_report(self) -> bool:
        return self.report is not None

    def context_json(self) -> str:
        """Başka bir ajana bağlam olarak aktarılacak JSON gösterimi."""
        if self.report is None:
            return json.dumps({"status": self.status, "error": self.error}, ensure_ascii=False)
        return self.report.model_dump_json(indent=1)


class RunOutcome(BaseModel):
    run_id: str
    kind: Literal["agent", "workflow", "question"]
    title: str
    question: str | None = None
    workflow: str | None = None
    params: AnalysisParams
    plan: ExecutionPlan | None = None
    results: dict[str, AgentResult] = Field(default_factory=dict)
    synthesis: AgentResult | None = None
    planner_usage: UsageStats = Field(default_factory=UsageStats)
    connected_servers: list[str] = Field(default_factory=list)
    failed_servers: dict[str, str] = Field(default_factory=dict)
    #: Sonuçları okurken bilinmesi gerekenler (yarıda kalma, harcama sınırı, atlanan sentez).
    warnings: list[str] = Field(default_factory=list)
    #: Çalıştırma tamamlanamadan durduysa nedeni.
    interrupted: str | None = None
    output_dir: str | None = None
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None

    def all_results(self) -> list[AgentResult]:
        items = list(self.results.values())
        if self.synthesis is not None:
            items.append(self.synthesis)
        return items

    def total_usage(self) -> UsageStats:
        total = UsageStats()
        total.merge(self.planner_usage)
        for result in self.all_results():
            total.merge(result.usage)
        return total

    @property
    def has_reports(self) -> bool:
        return any(result.has_report for result in self.all_results())

    def final_result(self) -> AgentResult | None:
        """Kullanıcıya gösterilecek ana sonuç: sentez varsa o, yoksa tek ajanın sonucu."""
        if self.synthesis is not None:
            return self.synthesis
        if len(self.results) == 1:
            return next(iter(self.results.values()))
        return None
