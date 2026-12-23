"""Orkestratör: ajanları seçer, MCP bağlantılarını kurar, ajanları bağımlılık sırasıyla çalıştırır,
sonuçları sentezler ve raporları diske yazar.

Üç çalışma biçimi vardır:

- ``run_agent``    → tek bir uzman ajan
- ``run_workflow`` → ``workflows.yaml`` içindeki hazır bir iş akışı (+ sentez)
- ``ask``          → serbest metin soru; planlayıcı uygun ajanları seçer (+ gerekirse sentez)

Biten her ajanın raporu hemen diske yazılır. Çalıştırma yarıda kalırsa (Ctrl+C, bakiye bitmesi, beklenmeyen hata)
tamamlanan raporlar arşivde "yarıda kaldı" notuyla kalır.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from export_intel.agents.base import AgentRequest
from export_intel.agents.registry import AgentRegistry
from export_intel.config import AppConfig, load_config
from export_intel.llm import ClaudeClient, LLMSetupError
from export_intel.mcp_client.manager import MCPConnectionError, MCPConnectionManager
from export_intel.orchestrator.planner import SYNTHESIS_CATEGORY, Planner
from export_intel.orchestrator.preflight import PreflightError, check_data
from export_intel.orchestrator.scheduling import execution_order, in_run_dependencies
from export_intel.pricing import BudgetError, PriceBook, RunBudget
from export_intel.reporting.archive import list_runs
from export_intel.reporting.writer import ReportWriter
from export_intel.schemas import AgentResult, AnalysisParams, RunOutcome, UsageStats, utcnow

logger = logging.getLogger(__name__)

DEFAULT_SYNTHESIZER = "executive_summary"


@dataclass(frozen=True)
class Step:
    """Çalıştırılacak bir ajan ve (isteğe bağlı) ona özel görev."""

    agent: str
    task: str | None = None


def new_run_id() -> str:
    """Kronolojik sıralanabilir çalıştırma kimliği: YYYYAAGG-SSDDSS-<6 hane>."""
    now = datetime.now()
    stamp = f"{now.year:04d}{now.month:02d}{now.day:02d}-{now.hour:02d}{now.minute:02d}{now.second:02d}"
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def _stop_reason(exc: BaseException) -> str:
    """Çalıştırmayı durduran hatanın kullanıcıya gösterilecek açıklaması."""
    if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)):
        return "Çalıştırma iptal edildi."
    if isinstance(exc, LLMSetupError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


class Orchestrator:
    """Çoklu ajan analizlerinin giriş noktası.

    Örnek::

        async with Orchestrator.from_config("config") as orchestrator:
            outcome = await orchestrator.run_workflow("monthly_review")
            print(outcome.output_dir)
    """

    def __init__(
        self,
        config: AppConfig,
        *,
        llm: ClaudeClient | None = None,
        registry: AgentRegistry | None = None,
    ) -> None:
        self.config = config
        self.settings = config.settings
        self.registry = registry or AgentRegistry.default(config.settings)
        self._owns_llm = llm is None
        self.llm = llm or ClaudeClient(config.settings.llm)
        self.planner = Planner(self.llm, self.registry, self.settings)
        self.writer = ReportWriter(self.settings.reports_dir)
        #: Hatayla veya Ctrl+C ile yarıda kalan son çalıştırmanın sonucu (hiç rapor yoksa ``output_dir`` None).
        self.partial_outcome: RunOutcome | None = None

    @classmethod
    def from_config(
        cls,
        config_dir: str | Path | None = None,
        *,
        data_dir: str | Path | None = None,
        reports_dir: str | Path | None = None,
    ) -> Orchestrator:
        return cls(load_config(config_dir, data_dir=data_dir, reports_dir=reports_dir))

    async def __aenter__(self) -> Orchestrator:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_llm:
            await self.llm.close()

    # ------------------------------------------------------------------ yardımcılar

    def default_params(self, **kwargs: object) -> AnalysisParams:
        """Ayarlardaki varsayılan geriye bakış süresiyle (son N tam ay) analiz parametreleri."""
        return AnalysisParams.last_months(self.settings.orchestrator.default_lookback_months, **kwargs)

    def _synthesizer(self, candidate: str | None, steps: list[Step]) -> str | None:
        if not candidate:
            return None
        if self.registry.is_disabled(candidate):
            logger.warning("Sentez ajanı devre dışı: %s", candidate)
            return None
        self.registry.spec(candidate)  # tanımsız sentez ajanı (yazım hatası) hata verir
        if any(step.agent == candidate for step in steps):
            return None
        return candidate

    def _budget(self, models: Iterable[str], spent_usd: float = 0.0) -> RunBudget:
        """Çalıştırmanın harcama sayacı. Sınır varsa kullanılacak bütün modellerin fiyatı bilinmelidir."""
        limit = self.settings.orchestrator.max_cost_usd
        if limit is not None:
            prices = PriceBook(self.settings.llm.prices)
            unknown = sorted({model for model in models if prices.price(model) is None})
            if unknown:
                raise BudgetError(
                    f"Harcama sınırı uygulanamıyor; fiyatı bilinmeyen model: {', '.join(unknown)}. "
                    "Fiyatını settings.yaml içindeki llm.prices bölümüne ekleyin."
                )
        return RunBudget(limit, spent_usd)

    def _check_data(self, agents: Iterable[str], params: AnalysisParams) -> list[str]:
        """Ajanların okuyacağı veriyi denetler (``check_data``) ve uyarıları döndürür.

        Yalnızca arşivdeki raporları birleştiren sentez ajanı güncel satış verisi olmadan da çalışabilir.
        """
        analysts = [name for name in agents if self.registry.spec(name).category != SYNTHESIS_CATEGORY]
        return check_data(self.settings.data_dir, self.config.mcp_servers, self.required_servers(analysts), params)

    def _model(self, agent: str) -> str:
        return self.settings.agent_override(agent).model or self.settings.llm.default_model

    def required_servers(self, agents: list[str]) -> list[str]:
        servers: set[str] = set()
        for name in agents:
            servers.update(self.registry.spec(name).mcp_servers)
        return sorted(servers)

    # ------------------------------------------------------------------ çalışma biçimleri

    async def run_agent(
        self,
        name: str,
        params: AnalysisParams | None = None,
        *,
        task: str | None = None,
        question: str | None = None,
    ) -> RunOutcome:
        """Tek bir ajanı çalıştırır."""
        spec = self.registry.spec(name)
        outcome = RunOutcome(
            run_id=new_run_id(),
            kind="agent",
            title=spec.display_name,
            question=question,
            params=params or self.default_params(),
        )
        return await self._execute(outcome, [Step(name, task)], synthesizer=None)

    async def run_workflow(self, name: str, params: AnalysisParams | None = None) -> RunOutcome:
        """``workflows.yaml`` içinde tanımlı bir iş akışını çalıştırır."""
        try:
            workflow = self.config.workflows[name]
        except KeyError as exc:
            available = ", ".join(sorted(self.config.workflows))
            raise KeyError(f"Bilinmeyen iş akışı: '{name}'. Tanımlı iş akışları: {available}") from exc

        # Devre dışı bırakılan ajan atlanır; tanımsız ajan (yazım hatası) _execute içinde hata verir.
        steps = [Step(step.agent, step.task) for step in workflow.steps if not self.registry.is_disabled(step.agent)]
        skipped = [step.agent for step in workflow.steps if self.registry.is_disabled(step.agent)]

        outcome = RunOutcome(
            run_id=new_run_id(),
            kind="workflow",
            title=workflow.title,
            workflow=name,
            params=params or self.default_params(),
            warnings=[f"Devre dışı olduğu için atlanan ajanlar: {', '.join(skipped)}."] if skipped else [],
        )
        return await self._execute(outcome, steps, synthesizer=self._synthesizer(workflow.synthesizer, steps))

    async def ask(self, question: str, params: AnalysisParams | None = None) -> RunOutcome:
        """Serbest metin bir soruyu planlayıcı aracılığıyla uygun ajanlara yönlendirir."""
        params = params or self.default_params()
        # Harcama sınırı uygulanamıyorsa bu, ücretli planlayıcı isteğinden önce anlaşılsın.
        self._budget([self.settings.orchestrator_model, *map(self._model, self.registry.names())])
        try:
            self._check_data(self.registry.names(), params)
        except PreflightError:
            # Veri yoksa ücretli planlayıcı isteği boşa gider; ama arşivde rapor varsa soru onlardan yanıtlanabilir.
            if not list_runs(self.settings.reports_dir, limit=1):
                raise
        plan, planner_usage = await self.planner.plan(question, params)

        steps = [Step(step.agent, step.task) for step in plan.steps]
        synthesizer: str | None = None
        if not steps:
            # Planlayıcı uzman ajan seçmediyse soru, arşivdeki raporlar üzerinden sentez ajanıyla yanıtlanır.
            if DEFAULT_SYNTHESIZER in self.registry:
                steps = [Step(DEFAULT_SYNTHESIZER, None)]
        elif plan.needs_synthesis and len(steps) > 1:
            synthesizer = self._synthesizer(DEFAULT_SYNTHESIZER, steps)

        outcome = RunOutcome(
            run_id=new_run_id(),
            kind="question",
            title=question if len(question) <= 80 else question[:77] + "...",
            question=question,
            params=params,
            plan=plan,
            planner_usage=planner_usage,
        )
        return await self._execute(outcome, steps, synthesizer=synthesizer)

    # ------------------------------------------------------------------ yürütme

    async def _execute(self, outcome: RunOutcome, steps: list[Step], *, synthesizer: str | None) -> RunOutcome:
        tasks: dict[str, str | None] = {}
        for step in steps:
            self.registry.spec(step.agent)  # bilinmeyen ajan adlarını bağlantı kurmadan önce yakala
            tasks.setdefault(step.agent, step.task)
        if not tasks:
            raise PreflightError("Çalıştırılacak etkin ajan yok; settings.yaml içindeki agents ayarlarını denetleyin.")

        all_agents = [*tasks, synthesizer] if synthesizer else list(tasks)
        budget = self._budget(map(self._model, all_agents), outcome.planner_usage.cost_usd)
        outcome.warnings += self._check_data(tasks, outcome.params)

        servers = self.required_servers(all_agents)
        logger.info(
            "Çalıştırma %s | ajanlar: %s | MCP sunucuları: %s",
            outcome.run_id,
            ", ".join(all_agents),
            ", ".join(servers),
        )

        self.partial_outcome = None
        self.writer.start(outcome)
        saved = False
        try:
            async with MCPConnectionManager(
                self.config.mcp_servers,
                data_dir=self.settings.data_dir,
                reports_dir=self.settings.reports_dir,
                max_result_chars=self.settings.agent_defaults.max_tool_result_chars,
                privacy_args=self.settings.privacy.server_args(),
            ) as mcp:
                await mcp.connect(servers)
                outcome.connected_servers = mcp.connected_servers
                outcome.failed_servers = mcp.failed_servers
                if servers and not mcp.connected_servers:
                    raise MCPConnectionError(
                        "Hiçbir MCP sunucusuna bağlanılamadı: "
                        + "; ".join(f"{name} ({reason})" for name, reason in sorted(mcp.failed_servers.items()))
                    )

                await self._run_steps(tasks, outcome, mcp, budget)
                if synthesizer:
                    outcome.synthesis = await self._synthesize(synthesizer, outcome, mcp, budget)
                if any(result.status == "budget_exceeded" for result in outcome.all_results()):
                    outcome.warnings.append(f"{budget.describe()}; bazı analizler eksik kalmış olabilir.")

                outcome.finished_at = utcnow()
                self.writer.write(outcome)
                saved = True
        except BaseException as exc:
            if saved and isinstance(exc, Exception):
                logger.warning("MCP bağlantıları kapatılırken hata oluştu: %s", exc)
            else:
                if not saved:
                    self._save_interrupted(outcome, exc)
                raise

        logger.info("Raporlar yazıldı: %s", outcome.output_dir)
        return outcome

    async def _run_steps(
        self, tasks: dict[str, str | None], outcome: RunOutcome, mcp: MCPConnectionManager, budget: RunBudget
    ) -> None:
        """Ajanları bağımlılık sırasıyla çalıştırır ve sonuçları ``outcome.results`` içine yazar.

        Çalıştırmayı durduran bir hatada diğer ajanlar iptal edilir, bitenlerin sonuçları korunur ve kalanlar
        başarısız olarak işaretlenir. Hata yalnızca Claude hesabıyla ilgiliyse ve elde rapor varsa yükseltilmez.
        """
        selected = list(tasks)
        dependencies = {name: self.registry.spec(name).depends_on for name in selected}
        order = execution_order(selected, dependencies)
        semaphore = asyncio.Semaphore(self.settings.orchestrator.max_parallel_agents)
        usage = {name: UsageStats() for name in order}
        finished: dict[str, AgentResult] = {}
        running: dict[str, asyncio.Task[AgentResult]] = {}

        async def run(name: str) -> AgentResult:
            # Bağımlılıklar beklenirken eşzamanlılık kotası tutulmaz (kilitlenmeyi önler).
            upstream = {dep: await running[dep] for dep in in_run_dependencies(name, selected, dependencies)}
            async with semaphore:
                request = AgentRequest(
                    params=outcome.params,
                    task=tasks[name],
                    question=outcome.question,
                    upstream=upstream,
                    run_id=outcome.run_id,
                    budget=budget,
                    usage=usage[name],
                )
                finished[name] = await self._run_one(name, request, mcp)
            self._save_report(outcome, finished[name])
            return finished[name]

        for name in order:
            running[name] = asyncio.create_task(run(name), name=f"agent:{name}")

        try:
            await asyncio.gather(*running.values())
        except BaseException as exc:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)
            reason = _stop_reason(exc)
            for name in order:
                if name not in finished:
                    error = f"Çalıştırma durduğu için tamamlanamadı: {reason}"
                    finished[name] = self._failed(name, tasks[name], error, usage[name])
            if not isinstance(exc, LLMSetupError) or not any(result.has_report for result in finished.values()):
                raise
            outcome.interrupted = reason
        finally:
            outcome.results = {name: finished[name] for name in order if name in finished}

    async def _synthesize(
        self, name: str, outcome: RunOutcome, mcp: MCPConnectionManager, budget: RunBudget
    ) -> AgentResult:
        """Ajan raporlarını birleştirir. Birleştirilecek rapor yoksa istek göndermeden başarısız sonuç döndürür."""
        if outcome.interrupted:
            return self._failed(name, None, f"Çalıştırma durduğu için sentez yapılamadı: {outcome.interrupted}")
        if not outcome.has_reports:
            return self._failed(name, None, "Hiçbir ajan rapor üretemediği için sentez yapılmadı.")
        request = AgentRequest(
            params=outcome.params,
            question=outcome.question,
            upstream=dict(outcome.results),
            run_id=outcome.run_id,
            budget=budget,
            essential=True,
        )
        try:
            return await self._run_one(name, request, mcp)
        except LLMSetupError as exc:
            outcome.interrupted = _stop_reason(exc)
            return self._failed(name, None, str(exc), request.usage)
        except BaseException as exc:
            # İptal edilen sentezin harcaması da çalıştırmanın maliyetinde görünmeli.
            error = f"Çalıştırma durduğu için tamamlanamadı: {_stop_reason(exc)}"
            outcome.synthesis = self._failed(name, None, error, request.usage)
            raise

    async def _run_one(self, name: str, request: AgentRequest, mcp: MCPConnectionManager) -> AgentResult:
        try:
            agent = self.registry.create(name, llm=self.llm, mcp=mcp, settings=self.settings)
            return await agent.run(request)
        except LLMSetupError:
            raise
        except Exception as exc:  # noqa: BLE001 - bir ajanın hatası diğerlerini durdurmamalı
            logger.exception("[%s] başlatılamadı", name)
            return self._failed(name, request.task, f"{type(exc).__name__}: {exc}", request.usage)

    def _failed(self, name: str, task: str | None, error: str, usage: UsageStats | None = None) -> AgentResult:
        spec = self.registry.spec(name)
        now = utcnow()
        return AgentResult(
            agent=name,
            display_name=spec.display_name,
            task=task or spec.default_task,
            model=self._model(name),
            status="failed",
            error=error,
            usage=usage or UsageStats(),
            started_at=now,
            finished_at=now,
        )

    # ------------------------------------------------------------------ kayıt

    def _save_report(self, outcome: RunOutcome, result: AgentResult) -> None:
        """Biten ajanın raporunu hemen yazar. Yazılamazsa çalıştırma sürer; rapor sonda yeniden yazılır."""
        if not result.has_report:
            return
        try:
            self.writer.write_agent(outcome, result)
        except OSError as exc:
            logger.warning("[%s] raporu yazılamadı, çalıştırma sonunda yeniden denenecek: %s", result.agent, exc)

    def _save_interrupted(self, outcome: RunOutcome, exc: BaseException) -> None:
        """Yarıda kalan çalıştırmayı arşive kaydeder; hiç rapor yoksa boş dizini kaldırır.

        ``partial_outcome`` iki durumda da doldurulur: rapor çıkmasa bile yapılan harcama gösterilebilsin.
        """
        outcome.interrupted = _stop_reason(exc)
        outcome.finished_at = utcnow()
        self.partial_outcome = outcome
        if not outcome.has_reports:
            self.writer.discard(outcome)
            return
        try:
            self.writer.write(outcome)
        except OSError as error:
            logger.error("Yarıda kalan çalıştırmanın özeti yazılamadı: %s", error)
