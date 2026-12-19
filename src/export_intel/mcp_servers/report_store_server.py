"""Rapor arşivi MCP sunucusu: önceki analiz çalıştırmalarının özetlerine ve ajan raporlarına erişim.

Orkestratör her çalıştırmayı ``<reports_dir>/<run_id>/`` altına yazar:
``run.json`` (manifesto), ``summary.md`` ve ``agents/<ajan>.json|md``.
"""

import json
import re
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from export_intel.mcp_servers._common import envelope, reports_dir, run_server

mcp = MCPServer(
    "reports",
    instructions=(
        "Önceki analiz çalıştırmalarının arşivi. Dönemler arası karşılaştırma, önceki önerilerin takibi "
        "ve geçmiş bulguların doğrulanması için kullanılır."
    ),
)

_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_AGENT_FIELDS = ("agent", "display_name", "task", "model", "status", "report", "error", "finished_at")


def _runs() -> list[Path]:
    base = reports_dir()
    if not base.exists():
        return []
    runs = [path for path in base.iterdir() if path.is_dir() and (path / "run.json").exists()]
    return sorted(runs, key=lambda path: path.name, reverse=True)


def _checked(name: str, kind: str) -> str:
    # Nokta ile başlayan adlar ("." / "..") rapor dizininin dışına çıkmaya izin vereceği için reddedilir.
    if not _SAFE_NAME.match(name) or name.startswith("."):
        raise ValueError(f"Geçersiz {kind}: {name}")
    return name


def _run_dir(run_id: str) -> Path:
    path = reports_dir() / _checked(run_id, "run_id")
    if not (path / "run.json").exists():
        raise ValueError(f"Rapor bulunamadı: {run_id}")
    return path


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _agent_payload(path: Path) -> dict:
    data = _read_json(path)
    return {field: data.get(field) for field in _AGENT_FIELDS}


@mcp.tool()
def list_reports(limit: int = 20, kind: str | None = None, workflow: str | None = None) -> dict:
    """Arşivdeki analiz çalıştırmalarını en yeniden eskiye listeler: run_id, tür (agent / workflow /
    question), başlık, parametreler ve çalışan ajanlar."""
    items = []
    for path in _runs():
        manifest = _read_json(path / "run.json")
        if kind and manifest.get("kind") != kind:
            continue
        if workflow and manifest.get("workflow") != workflow:
            continue
        item = {
            key: manifest.get(key)
            for key in ("run_id", "kind", "title", "workflow", "question", "started_at", "finished_at", "params")
        }
        item["agents"] = sorted((manifest.get("agents") or {}).keys())
        items.append(item)
        if len(items) >= limit:
            break
    return envelope(items, reports_dir=str(reports_dir()))


@mcp.tool()
def get_report_summary(run_id: str) -> dict:
    """Bir çalıştırmanın manifestosunu ve yönetici özetini (summary.md) döndürür."""
    path = _run_dir(run_id)
    summary_path = path / "summary.md"
    return envelope(
        {
            "run": _read_json(path / "run.json"),
            "summary_markdown": summary_path.read_text(encoding="utf-8") if summary_path.exists() else "",
        }
    )


@mcp.tool()
def get_agent_report(run_id: str, agent: str) -> dict:
    """Belirli bir çalıştırmadaki bir ajanın yapılandırılmış raporunu (bulgular, metrikler, öneriler,
    riskler) döndürür."""
    path = _run_dir(run_id) / "agents" / f"{_checked(agent, 'ajan adı')}.json"
    if not path.exists():
        raise ValueError(f"{run_id} çalıştırmasında '{agent}' ajanının raporu yok.")
    return envelope(_agent_payload(path), run_id=run_id)


@mcp.tool()
def get_latest_agent_report(agent: str, exclude_run_id: str | None = None) -> dict:
    """Bir ajanın arşivdeki en son başarılı raporunu döndürür (dönemler arası karşılaştırma için)."""
    _checked(agent, "ajan adı")
    for path in _runs():
        if exclude_run_id and path.name == exclude_run_id:
            continue
        candidate = path / "agents" / f"{agent}.json"
        if candidate.exists():
            payload = _agent_payload(candidate)
            if payload.get("report"):
                return envelope(payload, run_id=path.name)
    return envelope(None, notes=[f"'{agent}' için arşivde rapor bulunamadı."])


@mcp.tool()
def search_reports(keyword: str, limit: int = 10) -> dict:
    """Arşivdeki özet ve ajan raporlarında anahtar kelime araması yapar; eşleşen satırları bağlamıyla
    döndürür."""
    needle = keyword.casefold()
    matches = []
    for run in _runs():
        files = [run / "summary.md", *sorted((run / "agents").glob("*.md"))]
        for file in files:
            if not file.exists():
                continue
            lines = file.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                if needle in line.casefold():
                    context = "\n".join(lines[max(0, index - 1) : index + 2])
                    matches.append({"run_id": run.name, "file": file.name, "line": index + 1, "context": context})
                    if len(matches) >= limit:
                        return envelope(matches, keyword=keyword)
    return envelope(matches, keyword=keyword)


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
