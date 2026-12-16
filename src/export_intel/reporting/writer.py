"""Çalıştırma sonuçlarını rapor arşivine yazar.

Dizin yapısı (``reports`` MCP sunucusu bu yapıyı okur)::

    <reports_dir>/<run_id>/
        run.json            # manifesto: tür, başlık, parametreler, ajan durumları, kullanım
        summary.md          # yönetici özeti / çalıştırma özeti
        agents/<ajan>.json  # ajanın tam sonucu (yapılandırılmış rapor, araç çağrıları, kullanım)
        agents/<ajan>.md    # ajan raporunun okunabilir Markdown hâli
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from export_intel.reporting.markdown import render_agent_markdown, render_summary_markdown
from export_intel.schemas import RunOutcome


def build_manifest(outcome: RunOutcome) -> dict[str, Any]:
    return {
        "run_id": outcome.run_id,
        "kind": outcome.kind,
        "title": outcome.title,
        "workflow": outcome.workflow,
        "question": outcome.question,
        "started_at": outcome.started_at.isoformat(),
        "finished_at": outcome.finished_at.isoformat() if outcome.finished_at else None,
        "params": outcome.params.model_dump(mode="json"),
        "plan": outcome.plan.model_dump(mode="json") if outcome.plan else None,
        "synthesizer": outcome.synthesis.agent if outcome.synthesis else None,
        "agents": {
            result.agent: {
                "display_name": result.display_name,
                "status": result.status,
                "model": result.model,
                "confidence": result.report.confidence if result.report else None,
                "iterations": result.iterations,
                "tool_calls": len(result.tool_calls),
                "usage": result.usage.model_dump(),
                "error": result.error,
            }
            for result in outcome.all_results()
        },
        "connected_servers": outcome.connected_servers,
        "failed_servers": outcome.failed_servers,
        "usage": outcome.total_usage().model_dump(),
    }


class ReportWriter:
    def __init__(self, reports_dir: Path) -> None:
        self.reports_dir = Path(reports_dir)

    def write(self, outcome: RunOutcome) -> Path:
        run_dir = self.reports_dir / outcome.run_id
        agents_dir = run_dir / "agents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        outcome.output_dir = str(run_dir)

        for result in outcome.all_results():
            (agents_dir / f"{result.agent}.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
            (agents_dir / f"{result.agent}.md").write_text(render_agent_markdown(result), encoding="utf-8")

        (run_dir / "summary.md").write_text(render_summary_markdown(outcome), encoding="utf-8")
        # Manifesto en son yazılır: rapor arşivi yalnızca run.json'u olan (tamamlanmış) çalıştırmaları listeler.
        (run_dir / "run.json").write_text(
            json.dumps(build_manifest(outcome), ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return run_dir
