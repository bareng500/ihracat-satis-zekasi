"""Rapor arşivini (``<reports_dir>/<run_id>/``) okuyan yardımcılar.

``export-intel reports`` komutu ve ``reports`` MCP sunucusu bu modülü kullanır. Arşiv dışına çıkılmaması için
çalıştırma kimlikleri denetlenir, sembolik bağlantılar izlenmez ve aşırı büyük dosyalar okunmaz.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

#: Tek bir rapor dosyasının okunabilecek en büyük boyutu (bayt).
MAX_REPORT_FILE_BYTES = 10_000_000

_SAFE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")


def is_safe_name(name: str) -> bool:
    """Değer tek bir dosya/dizin adı olarak güvenle kullanılabilir mi (yol ayırıcısı, ``..``, satır sonu yok)?"""
    return _SAFE_NAME.fullmatch(name) is not None


def run_directories(reports_dir: str | Path) -> list[Path]:
    """Tamamlanmış (``run.json`` dosyası olan) çalıştırma dizinleri, en yeniden eskiye. Bağlantılar atlanır."""
    base = Path(reports_dir)
    if not base.is_dir():
        return []
    runs = [
        path
        for path in base.iterdir()
        if not path.is_symlink() and path.is_dir() and (path / "run.json").is_file()
    ]
    return sorted(runs, key=lambda path: path.name, reverse=True)


def run_directory(reports_dir: str | Path, run_id: str) -> Path:
    """Çalıştırma dizinini döndürür; geçersiz veya arşivde olmayan kimlikler için ``ValueError`` fırlatır."""
    if not is_safe_name(run_id):
        raise ValueError(f"Geçersiz çalıştırma kimliği: {run_id}")
    path = Path(reports_dir) / run_id
    if path.is_symlink() or not (path / "run.json").is_file():
        raise ValueError(f"Arşivde böyle bir çalıştırma yok: {run_id}")
    return path


def read_report_text(reports_dir: str | Path, path: Path) -> str:
    """Arşivdeki bir dosyayı okur; arşivin dışını gösteren veya çok büyük dosyalar için ``ValueError`` fırlatır."""
    if not path.resolve().is_relative_to(Path(reports_dir).resolve()):
        raise ValueError(f"Rapor dosyası arşiv dizininin dışını gösteriyor: {path.name}")
    if path.stat().st_size > MAX_REPORT_FILE_BYTES:
        raise ValueError(f"Rapor dosyası çok büyük: {path.name}")
    return path.read_text(encoding="utf-8")


def list_runs(reports_dir: str | Path, limit: int | None = 20) -> list[dict[str, Any]]:
    """Tamamlanmış çalıştırmaların manifestolarını en yeniden eskiye döndürür.

    Okunamayan manifestolar atlanır. Her öğeye çalıştırma dizini ``path`` anahtarıyla eklenir.
    """
    items: list[dict[str, Any]] = []
    for path in run_directories(reports_dir):
        try:
            manifest = json.loads(read_report_text(reports_dir, path / "run.json"))
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict):
            continue
        manifest.setdefault("run_id", path.name)
        manifest["path"] = str(path)
        items.append(manifest)
        if limit is not None and len(items) >= limit:
            break
    return items


def read_run_summary(reports_dir: str | Path, run_id: str) -> str:
    """Bir çalıştırmanın ``summary.md`` içeriği."""
    path = run_directory(reports_dir, run_id) / "summary.md"
    if not path.is_file():
        raise ValueError(f"{run_id} çalıştırmasının özet dosyası (summary.md) yok.")
    return read_report_text(reports_dir, path)


def status_counts(manifest: dict[str, Any]) -> dict[str, int]:
    """Manifestodaki ajan durumlarının sayımı (ör. {"completed": 5, "failed": 1})."""
    counts: dict[str, int] = {}
    for info in (manifest.get("agents") or {}).values():
        status = str((info or {}).get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return counts
