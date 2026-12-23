"""İhracat Satış Zekâsı — ihracat firmaları için çoklu yapay zekâ ajanı platformu.

Ana giriş noktaları tembel (lazy) olarak yüklenir; böylece MCP sunucu alt süreçleri
yalnızca ihtiyaç duydukları veri katmanını içe aktarır.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

__version__ = "0.6.0"

__all__ = [
    "AgentReport",
    "AgentResult",
    "AnalysisParams",
    "Orchestrator",
    "RunOutcome",
    "load_config",
    "__version__",
]

if TYPE_CHECKING:  # pragma: no cover
    from export_intel.config import load_config
    from export_intel.orchestrator.orchestrator import Orchestrator
    from export_intel.schemas import AgentReport, AgentResult, AnalysisParams, RunOutcome


def __getattr__(name: str) -> Any:
    if name == "Orchestrator":
        from export_intel.orchestrator.orchestrator import Orchestrator

        return Orchestrator
    if name == "load_config":
        from export_intel.config import load_config

        return load_config
    if name in {"AgentReport", "AgentResult", "AnalysisParams", "RunOutcome"}:
        from export_intel import schemas

        return getattr(schemas, name)
    raise AttributeError(f"module 'export_intel' has no attribute {name!r}")
