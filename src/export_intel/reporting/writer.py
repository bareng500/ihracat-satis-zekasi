"""Çalıştırma sonuçlarını rapor arşivine yazar.

Dizin yapısı (``reports`` MCP sunucusu bu yapıyı okur)::

    <reports_dir>/<run_id>/
        run.json            # manifesto: tür, başlık, parametreler, ajan durumları, kullanım
        summary.md          # yönetici özeti / çalıştırma özeti
        agents/<ajan>.json  # ajanın tam sonucu (yapılandırılmış rapor, araç çağrıları, kullanım)
        agents/<ajan>.md    # ajan raporunun okunabilir Markdown hâli

Raporlar şirketin ciro, marj ve müşteri bilgilerini içerdiği için POSIX sistemlerde çalıştırma dizinleri ``0700``,
dosyalar ``0600`` izinleriyle (yalnızca sahibi okuyabilir) yazılır. Dosyalar önce geçici bir dosyaya yazılıp
atomik olarak yerine taşınır; yarıda kalan bir yazma bozuk rapor bırakmaz.

Her ajanın raporu ajan biter bitmez yazılır; çalıştırma yarıda kalsa bile tamamlanan raporlar kaybolmaz.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from export_intel.reporting.archive import is_safe_name
from export_intel.reporting.markdown import render_agent_markdown, render_summary_markdown
from export_intel.schemas import AgentResult, RunOutcome

PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600


def _safe_name(value: str, kind: str) -> str:
    """Dosya/dizin adı olarak kullanılacak değeri denetler (``..`` veya yol ayırıcısı içeremez)."""
    if not is_safe_name(value):
        raise ValueError(f"Geçersiz {kind}: {value!r}")
    return value


def make_private_dir(path: Path) -> Path:
    """Dizini oluşturur; POSIX sistemlerde yalnızca sahibinin erişebileceği izinleri (0700) verir."""
    path.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(path, PRIVATE_DIR_MODE)
    return path


def write_private_text(path: Path, text: str) -> None:
    """Metni atomik olarak ve yalnızca sahibinin okuyabileceği izinlerle (0600) yazar."""
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        if os.name != "nt":
            os.chmod(temporary, PRIVATE_FILE_MODE)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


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
        "warnings": outcome.warnings,
        "interrupted": outcome.interrupted,
        "connected_servers": outcome.connected_servers,
        "failed_servers": outcome.failed_servers,
        "usage": outcome.total_usage().model_dump(),
    }


class ReportWriter:
    def __init__(self, reports_dir: Path) -> None:
        self.reports_dir = Path(reports_dir)

    def start(self, outcome: RunOutcome) -> Path:
        """Çalıştırma dizinini oluşturur. Ajanlardan önce çağrılır: rapor dizinine yazılamıyorsa bu, para
        harcanmadan anlaşılır."""
        run_dir = self.reports_dir / _safe_name(outcome.run_id, "çalıştırma kimliği")
        if not self.reports_dir.exists():
            make_private_dir(self.reports_dir)
        make_private_dir(run_dir)
        make_private_dir(run_dir / "agents")
        outcome.output_dir = str(run_dir)
        return run_dir

    def write_agent(self, outcome: RunOutcome, result: AgentResult) -> None:
        """Tek bir ajanın sonucunu yazar."""
        agents_dir = self.reports_dir / _safe_name(outcome.run_id, "çalıştırma kimliği") / "agents"
        name = _safe_name(result.agent, "ajan adı")
        write_private_text(agents_dir / f"{name}.json", result.model_dump_json(indent=2))
        write_private_text(agents_dir / f"{name}.md", render_agent_markdown(result))

    def discard(self, outcome: RunOutcome) -> None:
        """Hiç rapor yazılmamış (boş) çalıştırma dizinini kaldırır; içinde dosya varsa dokunmaz."""
        run_dir = self.reports_dir / _safe_name(outcome.run_id, "çalıştırma kimliği")
        with contextlib.suppress(OSError):
            (run_dir / "agents").rmdir()
            run_dir.rmdir()
            outcome.output_dir = None

    def write(self, outcome: RunOutcome) -> Path:
        run_dir = self.start(outcome)
        for result in outcome.all_results():
            self.write_agent(outcome, result)

        write_private_text(run_dir / "summary.md", render_summary_markdown(outcome))
        # Manifesto en son yazılır: rapor arşivi yalnızca run.json'u olan çalıştırmaları listeler.
        write_private_text(
            run_dir / "run.json",
            json.dumps(build_manifest(outcome), ensure_ascii=False, indent=2, default=str),
        )
        return run_dir
