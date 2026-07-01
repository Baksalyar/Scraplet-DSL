from __future__ import annotations


class ScrapletError(Exception):
    """Base error for scraplet DSL."""


class ScriptValidationError(ScrapletError):
    """Raised when an adapter spec is invalid."""


class ExecutionError(ScrapletError):
    """Raised when a step fails at runtime."""


class MissingDependencyError(ScrapletError):
    """Raised when optional runtime dependencies are unavailable."""


__all__ = [
    "ExecutionError",
    "MissingDependencyError",
    "ScrapletError",
    "ScriptValidationError",
]
