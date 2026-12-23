"""Serbest metin sorular için ajan seçim planı üreten planlayıcı.

Planlayıcı, ajan kataloğunu ve kullanıcının sorusunu Claude'a verir; Claude hangi uzman ajanların
hangi görevlerle çalışacağını ``plan_schema`` JSON şemasına uygun bir plan olarak döndürür.
"""

from __future__ import annotations

import json
import logging
from datetime import date

from export_intel.agents.registry import AgentRegistry
from export_intel.config import Settings
from export_intel.llm import (
    DISCARD_STOP_REASONS,
    MAX_DISCARDED_RESPONSES,
    ClaudeClient,
    refusal_details,
    structured_text,
)
from export_intel.pricing import PriceBook
from export_intel.schemas import AnalysisParams, ExecutionPlan, PlanStep, UsageStats, plan_schema

logger = logging.getLogger(__name__)

SYNTHESIS_CATEGORY = "sentez"
PLANNER_MAX_TOKENS = 16000
#: Plan ilk çıktı sınırına sığmazsa (uzun düşünme) ikinci istekte kullanılan sınır.
PLANNER_RETRY_MAX_TOKENS = 64000

#: Planlayıcı yanıtı ayrıştırılamazsa kullanılacak genel amaçlı ajanlar.
FALLBACK_AGENTS = ("sales_performance", "product_profitability", "sales_forecast")

PLANNER_SYSTEM_PROMPT = """Sen {company_name} şirketinin yapay zekâ analiz ekibini yöneten orkestratörsün.
Görevin, kullanıcının sorusunu yanıtlamak için hangi uzman ajanların çalışacağını ve her birine hangi görevin
verileceğini planlamaktır. Analizi kendin yapmazsın; yalnızca planı oluşturursun.

## Uzman ajanlar
{catalog}

## Planlama kuralları
- Soruyu yanıtlamak için gereken en küçük ajan kümesini seç. Çoğu soru için 1-6 ajan yeterlidir; kapsamlı
  bir değerlendirme istenmedikçe tüm ajanları seçme.
- Her ajana soruya özel, somut bir görev yaz: hangi ülke, ürün, müşteri veya metriğe odaklanacağını ve
  hangi alt soruyu yanıtlayacağını belirt.
- Bir ajanın bağımlılıkları (bulgularını girdi olarak kullandığı ajanlar) soruyla ilgiliyse onları da plana
  ekle. Ajanlar bağımlılık sırasına göre otomatik çalıştırılır; bağımsız olanlar paralel çalışır.
- Birden fazla ajan seçtiysen ve yanıt bulguların birleştirilmesini gerektiriyorsa `needs_synthesis`
  değerini true yap; tek ajan soruyu tek başına yanıtlayabiliyorsa false yap.
- `reasoning` alanında seçimini 2-4 cümleyle açıkla.
Tüm metinleri {language} yaz."""


class PlanningError(RuntimeError):
    """Plan üretilemediğinde fırlatılır."""


class Planner:
    def __init__(self, llm: ClaudeClient, registry: AgentRegistry, settings: Settings) -> None:
        self.llm = llm
        self.registry = registry
        self.settings = settings

    def candidate_agents(self) -> list[str]:
        return self.registry.names(exclude_category=SYNTHESIS_CATEGORY)

    def catalog_text(self) -> str:
        lines = []
        for name in self.candidate_agents():
            spec = self.registry.spec(name)
            line = f"- `{spec.name}` — {spec.display_name}: {spec.description}"
            if spec.depends_on:
                line += f" (bağımlılıklar: {', '.join(spec.depends_on)})"
            lines.append(line)
        return "\n".join(lines)

    def system_prompt(self) -> str:
        return PLANNER_SYSTEM_PROMPT.format(
            company_name=self.settings.company.name,
            catalog=self.catalog_text(),
            language=self.settings.language,
        )

    @staticmethod
    def user_message(question: str, params: AnalysisParams) -> str:
        return (
            f"## Kullanıcının sorusu\n{question}\n\n"
            f"## Analiz parametreleri\n{params.to_prompt()}\n\n"
            f"Bugünün tarihi: {date.today().isoformat()}"
        )

    async def plan(self, question: str, params: AnalysisParams) -> tuple[ExecutionPlan, UsageStats]:
        names = self.candidate_agents()
        usage = UsageStats()
        model = self.settings.orchestrator_model
        prices = PriceBook(self.settings.llm.prices)
        max_tokens = PLANNER_MAX_TOKENS
        for attempt in range(MAX_DISCARDED_RESPONSES + 1):
            response = await self.llm.create(
                model=model,
                system=self.system_prompt(),
                messages=[{"role": "user", "content": self.user_message(question, params)}],
                effort=self.settings.orchestrator.effort,
                output_schema=plan_schema(names),
                max_tokens=max_tokens,
            )
            usage.add(getattr(response, "usage", None), model=model, prices=prices)
            if response.stop_reason == "max_tokens":
                max_tokens = PLANNER_RETRY_MAX_TOKENS
            elif response.stop_reason not in DISCARD_STOP_REASONS:
                break
            logger.warning(
                "Plan yarım kaldı (deneme %s/%s): %s", attempt + 1, MAX_DISCARDED_RESPONSES + 1, response.stop_reason
            )

        if response.stop_reason == "refusal":
            raise PlanningError(refusal_details(response))

        plan = self._parse(structured_text(response.content), names, question)
        logger.info("Plan: %s", ", ".join(step.agent for step in plan.steps) or "(boş)")
        return plan, usage

    def _parse(self, text: str, names: list[str], question: str) -> ExecutionPlan:
        try:
            plan = ExecutionPlan.model_validate(json.loads(text))
        except ValueError:
            logger.warning("Planlayıcı yanıtı ayrıştırılamadı; varsayılan plan kullanılıyor.")
            return ExecutionPlan(
                reasoning="Planlayıcı yanıtı ayrıştırılamadı; genel değerlendirme ajanları seçildi.",
                steps=[PlanStep(agent=name, task=question) for name in FALLBACK_AGENTS if name in names],
                needs_synthesis=True,
            )

        # Bilinmeyen ve tekrarlanan ajanları ayıkla (şema zaten kısıtlar; savunmacı kontrol).
        seen: set[str] = set()
        steps: list[PlanStep] = []
        for step in plan.steps:
            if step.agent in names and step.agent not in seen:
                seen.add(step.agent)
                steps.append(step)
        plan.steps = steps
        return plan
