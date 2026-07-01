from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

Value = str | int | float | bool | list["Value"]
Variables = dict[str, Value]


@dataclass(frozen=True)
class ResolutionResult:
    """Resolved output and variables for a matched adapter."""

    adapter: str
    variables: Mapping[str, Any]
    output: Mapping[str, Any] | None = None
