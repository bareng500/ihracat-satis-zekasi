"""Rapor arşivini (``<reports_dir>/<run_id>/``) okuyan yardımcılar.

``export-intel reports`` komutu bu modülü kullanarak önceki çalıştırmaları listeler ve özetlerini gösterir.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")


def run_directory(reports_dir: str | Path, run_id: str) -> Path:
    """Çalıştırma dizinini döndürür; geçersiz veya arşivde olmayan kimlikler için ``ValueError`` fırlatır."""
    if not _SAFE_RUN_ID.match(run_id):
        raise ValueError(f"Geçersiz çalıştırma kimliği: {run_id}")
    path = Path(reports_dir) / run_id
    if not (path / "run.json").is_file():
        raise ValueError(f"Arşivde böyle bir çalıştırma yok: {run_id}")
    return path


def list_runs(reports_dir: str | Path, limit: int | None = 20) -> list[dict[str, Any]]:
    """Tamamlanmış (``run.json`` dosyası olan) çalıştırmaların manifestolarını en yeniden eskiye döndürür.

    Okunamayan manifestolar atlanır. Her öğeye çalıştırma dizini ``path`` anahtarıyla eklenir.
    """
    base = Path(reports_dir)
    if not base.is_dir():
        return []
    runs = sorted(
        (path for path in base.iterdir() if path.is_dir() and (path / "run.json").is_file()),
        key=lambda path: path.name,
        reverse=True,
    )
    items: list[dict[str, Any]] = []
    for path in runs:
        try:
            manifest = json.loads((path / "run.json").read_text(encoding="utf-8"))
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
    return path.read_text(encoding="utf-8")


def status_counts(manifest: dict[str, Any]) -> dict[str, int]:
    """Manifestodaki ajan durumlarının sayımı (ör. {"completed": 5, "failed": 1})."""
    counts: dict[str, int] = {}
    for info in (manifest.get("agents") or {}).values():
        status = str((info or {}).get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return counts
