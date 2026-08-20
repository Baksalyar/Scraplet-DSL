"""Scraplet DSL: a safe, data-driven scraper runner."""

from .engine import AdapterSpec, ScriptEngine, UrlTriggers
from .errors import (
    ExecutionError,
    MissingDependencyError,
    ScrapletError,
    ScriptValidationError,
)
from .loader import AdapterBundle, load_adapter_bundle, load_adapters_from_dir
from .types import ResolutionResult, StepTrace

__version__ = "0.1.1"

__all__ = [
    "AdapterBundle",
    "AdapterSpec",
    "ExecutionError",
    "MissingDependencyError",
    "ResolutionResult",
    "ScrapletError",
    "ScriptEngine",
    "ScriptValidationError",
    "StepTrace",
    "UrlTriggers",
    "__version__",
    "load_adapter_bundle",
    "load_adapters_from_dir",
]
