from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

Value = str | int | float | bool | list["Value"]
Variables = dict[str, Value]


@dataclass(frozen=True)
class StepTrace:
    """Execution details for one adapter step."""

    step_type: str
    input_vars: tuple[str, ...]
    output_vars: tuple[str, ...]
    duration: float
    error: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolutionResult:
    """Resolved output and variables for a matched adapter."""

    adapter: str
    variables: Mapping[str, Any]
    output: Mapping[str, Any] | None = None
    trace: tuple[StepTrace, ...] | None = None
