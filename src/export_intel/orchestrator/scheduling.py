"""Ajan bağımlılıklarına göre çalıştırma sırası hesaplama.

Bağımlılıklar "yumuşaktır": bir ajanın bağımlı olduğu ajan aynı çalıştırmada yer almıyorsa
ajan yine çalışır, yalnızca o ajanın bulgularını bağlam olarak almaz.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence


class DependencyCycleError(ValueError):
    """Ajan bağımlılıklarında döngü bulunduğunda fırlatılır."""


def in_run_dependencies(name: str, agents: Iterable[str], dependencies: Mapping[str, Iterable[str]]) -> list[str]:
    """``name`` ajanının bu çalıştırmada yer alan bağımlılıkları."""
    selected = set(agents)
    return [dep for dep in dependencies.get(name, ()) if dep in selected and dep != name]


def execution_levels(agents: Sequence[str], dependencies: Mapping[str, Iterable[str]]) -> list[list[str]]:
    """Ajanları bağımlılık seviyelerine ayırır.

    Aynı seviyedeki ajanlar birbirinden bağımsızdır ve paralel çalışabilir. Seviyeler içindeki sıra,
    girdi listesindeki sırayı korur.
    """
    selected = list(dict.fromkeys(agents))
    deps = {name: in_run_dependencies(name, selected, dependencies) for name in selected}
    levels: list[list[str]] = []
    done: set[str] = set()
    while len(done) < len(selected):
        level = [name for name in selected if name not in done and all(dep in done for dep in deps[name])]
        if not level:
            remaining = ", ".join(name for name in selected if name not in done)
            raise DependencyCycleError(f"Ajan bağımlılıklarında döngü var: {remaining}")
        levels.append(level)
        done.update(level)
    return levels


def execution_order(agents: Sequence[str], dependencies: Mapping[str, Iterable[str]]) -> list[str]:
    """Bağımlılıkları önce gelecek şekilde (topolojik) sıralanmış ajan listesi."""
    return [name for level in execution_levels(agents, dependencies) for name in level]
