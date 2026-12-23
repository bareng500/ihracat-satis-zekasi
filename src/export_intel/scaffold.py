"""Paketle birlikte dağıtılan varsayılan dosyalar (yapılandırma ve veri sözlüğü).

Paket ``pip install`` ile kurulduğunda depo elde olmaz; ``export-intel init`` bu dosyaları çalışma dizinine yazar.
"""

from __future__ import annotations

import shutil
from pathlib import Path

DEFAULT_FILES = (
    "config/settings.yaml",
    "config/mcp_servers.yaml",
    "config/workflows.yaml",
    "data/README.md",
)


def defaults_root() -> Path:
    """Varsayılan dosyaların kökü: kurulu pakette ``_defaults``, geliştirme kurulumunda deponun kendisi."""
    package = Path(__file__).resolve().parent
    for root in (package / "_defaults", package.parents[1]):
        if all((root / name).is_file() for name in DEFAULT_FILES):
            return root
    raise FileNotFoundError("Paketteki varsayılan dosyalar bulunamadı; paketi yeniden kurun.")


def write_defaults(directory: Path) -> tuple[list[Path], list[Path]]:
    """Varsayılan dosyaları yazar. Var olan dosyalara dokunmaz; (yazılanlar, korunanlar) döndürür."""
    root = defaults_root()
    written: list[Path] = []
    kept: list[Path] = []
    for name in DEFAULT_FILES:
        target = Path(directory) / name
        if target.exists():
            kept.append(target)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, target)
        written.append(target)
    return written, kept
