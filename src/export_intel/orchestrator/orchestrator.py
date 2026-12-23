"""Orkestratör: ajanları seçer, MCP bağlantılarını kurar, ajanları bağımlılık sırasıyla çalıştırır,
sonuçları sentezler ve raporları diske yazar.

Üç çalışma biçimi vardır:

- ``run_agent``    → tek bir uzman ajan
- ``run_workflow`` → ``workflows.yaml`` içindeki hazır bir iş akışı (+ sentez)
- ``ask``          → serbest metin soru; planlayıcı uygun ajanları seçer (+ gerekirse sentez)
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from export_intel.agents.base import AgentRequest
from export_intel.agents.registry import AgentRegistry
from export_intel.config import AppConfig, load_config
from export_intel.llm import ClaudeClient
from export_intel.mcp_client.manager import MCPConnectionManager
from export_intel.orchestrator.planner import Planner
from export_intel.orchestrator.scheduling import execution_order, in_run_dependencies
from export_intel.reporting.writer import ReportWriter
from export_intel.schemas import AgentResult, AnalysisParams, RunOutcome, utcnow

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
        if candidate not in self.registry:
            logger.warning("Sentez ajanı bulunamadı veya devre dışı: %s", candidate)
            return None
        if any(step.agent == candidate for step in steps):
            return None
        return candidate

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

        steps: list[Step] = []
        for step in workflow.steps:
            if step.agent not in self.registry:
                logger.warning("'%s' iş akışındaki '%s' ajanı devre dışı veya tanımsız; atlanıyor.", name, step.agent)
                continue
            steps.append(Step(step.agent, step.task))

        outcome = RunOutcome(
            run_id=new_run_id(),
            kind="workflow",
            title=workflow.title,
            workflow=name,
            params=params or self.default_params(),
        )
        return await self._execute(outcome, steps, synthesizer=self._synthesizer(workflow.synthesizer, steps))

    async def ask(self, question: str, params: AnalysisParams | None = None) -> RunOutcome:
        """Serbest metin bir soruyu planlayıcı aracılığıyla uygun ajanlara yönlendirir."""
        params = params or self.default_params()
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
        names = [step.agent for step in steps]
        for name in names:
            self.registry.spec(name)  # bilinmeyen ajan adlarını bağlantı kurmadan önce yakala

        all_agents = names + ([synthesizer] if synthesizer else [])
        servers = self.required_servers(all_agents)
        logger.info(
            "Çalıştırma %s | ajanlar: %s | MCP sunucuları: %s",
            outcome.run_id,
            ", ".join(all_agents),
            ", ".join(servers),
        )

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

            outcome.results = await self._run_steps(steps, outcome, mcp)

            if synthesizer:
                outcome.synthesis = await self._run_one(
                    synthesizer,
                    AgentRequest(
                        params=outcome.params,
                        question=outcome.question,
                        upstream=dict(outcome.results),
                        run_id=outcome.run_id,
                    ),
                    mcp,
                )

        outcome.finished_at = utcnow()
        output_dir = self.writer.write(outcome)
        logger.info("Raporlar yazıldı: %s", output_dir)
        return outcome

    async def _run_steps(
        self, steps: list[Step], outcome: RunOutcome, mcp: MCPConnectionManager
    ) -> dict[str, AgentResult]:
        tasks_by_agent: dict[str, str | None] = {}
        for step in steps:
            tasks_by_agent.setdefault(step.agent, step.task)

        selected = list(tasks_by_agent)
        dependencies = {name: self.registry.spec(name).depends_on for name in selected}
        order = execution_order(selected, dependencies)
        semaphore = asyncio.Semaphore(self.settings.orchestrator.max_parallel_agents)
        running: dict[str, asyncio.Task[AgentResult]] = {}

        async def run(name: str) -> AgentResult:
            # Bağımlılıklar beklenirken eşzamanlılık kotası tutulmaz (kilitlenmeyi önler).
            upstream = {dep: await running[dep] for dep in in_run_dependencies(name, selected, dependencies)}
            async with semaphore:
                request = AgentRequest(
                    params=outcome.params,
                    task=tasks_by_agent[name],
                    question=outcome.question,
                    upstream=upstream,
                    run_id=outcome.run_id,
                )
                return await self._run_one(name, request, mcp)

        for name in order:
            running[name] = asyncio.create_task(run(name), name=f"agent:{name}")

        results = await asyncio.gather(*running.values())
        return dict(zip(running.keys(), results))

    async def _run_one(self, name: str, request: AgentRequest, mcp: MCPConnectionManager) -> AgentResult:
        try:
            agent = self.registry.create(name, llm=self.llm, mcp=mcp, settings=self.settings)
            return await agent.run(request)
        except Exception as exc:  # noqa: BLE001 - bir ajanın hatası diğerlerini durdurmamalı
            logger.exception("[%s] başlatılamadı", name)
            spec = self.registry.spec(name)
            return AgentResult(
                agent=name,
                display_name=spec.display_name,
                task=request.task or spec.default_task,
                model=self.settings.agent_override(name).model or self.settings.llm.default_model,
                status="failed",
                error=f"{type(exc).__name__}: {exc}",
                started_at=utcnow(),
                finished_at=utcnow(),
            )
