"""Ajan bağımlılık zamanlaması testleri."""

from __future__ import annotations

import pytest

from export_intel.orchestrator.scheduling import (
    DependencyCycleError,
    execution_levels,
    execution_order,
    in_run_dependencies,
)

DEPENDENCIES = {"b": ["a"], "c": ["a", "b"], "d": []}


def test_levels_group_independent_agents() -> None:
    assert execution_levels(["c", "b", "a", "d"], DEPENDENCIES) == [["a", "d"], ["b"], ["c"]]
    assert execution_order(["c", "b", "a", "d"], DEPENDENCIES) == ["a", "d", "b", "c"]


def test_dependencies_outside_the_run_are_ignored() -> None:
    assert in_run_dependencies("c", ["a", "c"], DEPENDENCIES) == ["a"]
    assert execution_levels(["c", "b"], DEPENDENCIES) == [["b"], ["c"]]
    assert execution_levels(["c"], DEPENDENCIES) == [["c"]]


def test_self_dependency_and_duplicates() -> None:
    assert execution_levels(["a"], {"a": ["a"]}) == [["a"]]
    assert execution_order(["a", "b", "a"], {}) == ["a", "b"]
    assert execution_levels([], {}) == []


def test_cycle_is_reported() -> None:
    with pytest.raises(DependencyCycleError, match="a, b"):
        execution_levels(["a", "b", "c"], {"a": ["b"], "b": ["a"]})
    assert issubclass(DependencyCycleError, ValueError)
