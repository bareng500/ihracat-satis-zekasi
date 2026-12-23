"""Ajan kayıt defteri: tüm uzman ajan sınıflarını adlarıyla tutar ve örnekler."""

from __future__ import annotations

import importlib
from collections.abc import Iterable, Iterator

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.config import ConfigError, Settings, suggestion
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

    def __init__(self, classes: dict[str, type[BaseAgent]], *, disabled: Iterable[str] = ()) -> None:
        self._classes = dict(classes)
        self._disabled = frozenset(disabled)

    @classmethod
    def default(cls, settings: Settings | None = None) -> AgentRegistry:
        """Kayıtlı ajanlar; ``settings`` verilirse devre dışı bırakılanlar hariç.

        ``settings.agents`` altındaki yanlış yazılmış bir ajan adı ``ConfigError`` verir: aksi halde devre dışı
        bırakıldığı sanılan ajan çalışmaya devam ederdi.
        """
        _load_builtin_agents()
        if settings is None:
            return cls(_REGISTRY)
        for name in settings.agents:
            if name not in _REGISTRY:
                raise ConfigError(
                    f"settings.yaml: 'agents.{name}' tanınmayan bir ajan.{suggestion(name, sorted(_REGISTRY))}"
                )
        disabled = [name for name in _REGISTRY if not settings.agent_override(name).enabled]
        return cls({name: agent for name, agent in _REGISTRY.items() if name not in disabled}, disabled=disabled)

    def is_disabled(self, name: str) -> bool:
        """Ajan var, ancak ayarlarda devre dışı bırakılmış."""
        return name in self._disabled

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
