"""Rapor arşivi MCP sunucusu: önceki analiz çalıştırmalarının özetlerine ve ajan raporlarına erişim.

Orkestratör her çalıştırmayı ``<reports_dir>/<run_id>/`` altına yazar:
``run.json`` (manifesto), ``summary.md`` ve ``agents/<ajan>.json|md``.
"""

import json
from pathlib import Path

from export_intel.mcp_servers._common import ExportMCPServer, envelope, match_key, reports_dir, run_server
from export_intel.reporting.archive import is_safe_name, list_runs, read_report_text, run_directories

mcp = ExportMCPServer(
    "reports",
    instructions=(
        "Önceki analiz çalıştırmalarının arşivi. Dönemler arası karşılaştırma, önceki önerilerin takibi "
        "ve geçmiş bulguların doğrulanması için kullanılır."
    ),
)

MAX_LIST_LIMIT = 200
MAX_SEARCH_LIMIT = 100
MIN_KEYWORD_LENGTH = 2
MAX_KEYWORD_LENGTH = 200

_AGENT_FIELDS = ("agent", "display_name", "task", "model", "status", "report", "error", "finished_at")
_MANIFEST_FIELDS = (
    "run_id", "kind", "title", "workflow", "question", "started_at", "finished_at", "params", "interrupted",
)


def _checked(name: str, kind: str) -> str:
    # Nokta ile başlayan adlar ("." / "..") rapor dizininin dışına çıkmaya izin vereceği için reddedilir.
    if not is_safe_name(name):
        raise ValueError(f"Geçersiz {kind}: {name}")
    return name


def _clamp(limit: int, maximum: int) -> int:
    return max(1, min(int(limit), maximum))


def _run_dir(run_id: str) -> Path:
    path = reports_dir() / _checked(run_id, "run_id")
    if path.is_symlink() or not (path / "run.json").is_file():
        raise ValueError(f"Rapor bulunamadı: {run_id}")
    return path


def _read_json(path: Path) -> dict:
    return json.loads(read_report_text(reports_dir(), path))


def _run_params(run: Path) -> dict | None:
    try:
        params = _read_json(run / "run.json").get("params")
    except (OSError, ValueError, AttributeError):
        return None
    return params if isinstance(params, dict) else None


def _agent_payload(path: Path) -> dict:
    data = _read_json(path)
    return {field: data.get(field) for field in _AGENT_FIELDS}


@mcp.tool()
def list_reports(limit: int = 20, kind: str | None = None, workflow: str | None = None) -> dict:
    """Arşivdeki analiz çalıştırmalarını en yeniden eskiye listeler: run_id, tür (agent / workflow /
    question), başlık, parametreler ve çalışan ajanlar."""
    limit = _clamp(limit, MAX_LIST_LIMIT)
    items = []
    for manifest in list_runs(reports_dir(), None):
        if kind and manifest.get("kind") != kind:
            continue
        if workflow and manifest.get("workflow") != workflow:
            continue
        item = {key: manifest.get(key) for key in _MANIFEST_FIELDS}
        item["agents"] = sorted((manifest.get("agents") or {}).keys())
        items.append(item)
        if len(items) >= limit:
            break
    return envelope(items)


@mcp.tool()
def get_report_summary(run_id: str) -> dict:
    """Bir çalıştırmanın manifestosunu ve yönetici özetini (summary.md) döndürür."""
    path = _run_dir(run_id)
    summary_path = path / "summary.md"
    return envelope(
        {
            "run": _read_json(path / "run.json"),
            "summary_markdown": read_report_text(reports_dir(), summary_path) if summary_path.is_file() else "",
        }
    )


@mcp.tool()
def get_agent_report(run_id: str, agent: str) -> dict:
    """Belirli bir çalıştırmadaki bir ajanın yapılandırılmış raporunu (bulgular, metrikler, öneriler,
    riskler) döndürür."""
    path = _run_dir(run_id) / "agents" / f"{_checked(agent, 'ajan adı')}.json"
    if not path.is_file():
        raise ValueError(f"{run_id} çalıştırmasında '{agent}' ajanının raporu yok.")
    return envelope(_agent_payload(path), run_id=run_id)


@mcp.tool()
def get_latest_agent_report(agent: str, exclude_run_id: str | None = None) -> dict:
    """Bir ajanın arşivdeki en son başarılı raporunu döndürür (dönemler arası karşılaştırma için). Raporun dönemi
    ve filtreleri `meta.params` içindedir; farklı ülke veya müşteri filtresiyle üretilmiş bir rapor karşılaştırılabilir
    değildir."""
    _checked(agent, "ajan adı")
    for path in run_directories(reports_dir()):
        if exclude_run_id and path.name == exclude_run_id:
            continue
        candidate = path / "agents" / f"{agent}.json"
        if not candidate.is_file():
            continue
        try:
            payload = _agent_payload(candidate)
        except (OSError, ValueError):
            continue  # bozuk veya arşiv dışını gösteren dosya: bir önceki çalıştırmaya bakılır
        if payload.get("report"):
            return envelope(payload, run_id=path.name, params=_run_params(path))
    return envelope(None, notes=[f"'{agent}' için arşivde rapor bulunamadı."])


@mcp.tool()
def search_reports(keyword: str, limit: int = 10) -> dict:
    """Arşivdeki özet ve ajan raporlarında anahtar kelime araması yapar; eşleşen satırları bağlamıyla
    döndürür. Anahtar kelime en az 2 karakter olmalıdır."""
    keyword = keyword.strip()
    if not MIN_KEYWORD_LENGTH <= len(keyword) <= MAX_KEYWORD_LENGTH:
        raise ValueError(f"Anahtar kelime {MIN_KEYWORD_LENGTH}-{MAX_KEYWORD_LENGTH} karakter olmalıdır.")
    limit = _clamp(limit, MAX_SEARCH_LIMIT)
    needle = match_key(keyword)
    matches = []
    for run in run_directories(reports_dir()):
        files = [run / "summary.md", *sorted((run / "agents").glob("*.md"))]
        for file in files:
            if not file.is_file():
                continue
            try:
                lines = read_report_text(reports_dir(), file).splitlines()
            except (OSError, ValueError):
                continue
            for index, line in enumerate(lines):
                if needle in match_key(line):
                    context = "\n".join(lines[max(0, index - 1) : index + 2])
                    matches.append({"run_id": run.name, "file": file.name, "line": index + 1, "context": context})
                    if len(matches) >= limit:
                        return envelope(matches, keyword=keyword)
    return envelope(matches, keyword=keyword)


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
