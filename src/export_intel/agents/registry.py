"""Ajan kayıt defteri: tüm uzman ajan sınıflarını adlarıyla tutar ve örnekler."""

from __future__ import annotations

import importlib
from collections.abc import Iterator

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.config import Settings
from export_intel.llm import ClaudeClient
from export_intel.mcp_client.manager import MCPConnectionManager

_REGISTRY: dict[str, type[BaseAgent]] = {}


def register(cls: type[BaseAgent]) -> type[BaseAgent]:
    """Sınıf dekoratörü: ajanı küresel kayıt defterine ekler."""
    name = cls.spec.name
    if name in _REGISTRY and _REGISTRY[name] is not cls:
        raise ValueError(f"Aynı adla iki ajan kaydedilemez: {name}")
    _REGISTRY[name] = cls
    return cls


def _load_builtin_agents() -> None:
    importlib.import_module("export_intel.agents.catalog")


class AgentRegistry:
    """Belirli bir yapılandırma için etkin ajanlar."""

    def __init__(self, classes: dict[str, type[BaseAgent]]) -> None:
        self._classes = dict(classes)

    @classmethod
    def default(cls, settings: Settings | None = None) -> AgentRegistry:
        _load_builtin_agents()
        classes = dict(_REGISTRY)
        if settings is not None:
            classes = {name: agent for name, agent in classes.items() if settings.agent_override(name).enabled}
        return cls(classes)

    def __contains__(self, name: object) -> bool:
        return name in self._classes

    def __iter__(self) -> Iterator[AgentSpec]:
        return iter(self.specs())

    def __len__(self) -> int:
        return len(self._classes)

    def names(self, *, category: str | None = None, exclude_category: str | None = None) -> list[str]:
        return [
            spec.name
            for spec in self.specs()
            if (category is None or spec.category == category)
            and (exclude_category is None or spec.category != exclude_category)
        ]

    def specs(self) -> list[AgentSpec]:
        return [agent.spec for agent in self._classes.values()]

    def spec(self, name: str) -> AgentSpec:
        return self._get(name).spec

    def create(self, name: str, *, llm: ClaudeClient, mcp: MCPConnectionManager, settings: Settings) -> BaseAgent:
        return self._get(name)(llm=llm, mcp=mcp, settings=settings)

    def _get(self, name: str) -> type[BaseAgent]:
        try:
            return self._classes[name]
        except KeyError as exc:
            available = ", ".join(sorted(self._classes))
            raise KeyError(f"Bilinmeyen veya devre dışı ajan: '{name}'. Kullanılabilir ajanlar: {available}") from exc
