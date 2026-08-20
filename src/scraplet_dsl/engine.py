from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from urllib.parse import urlparse

from .errors import ExecutionError, MissingDependencyError, ScrapletError
from .html import HtmlParser, LxmlHtmlParser
from .http import Fetcher, HttpxFetcher
from .regex_utils import compile_safe_regex
from .steps import ExecutionContext, Step
from .types import ResolutionResult, StepTrace
from .variables import VarStore


@dataclass(frozen=True)
class UrlTriggers:
    """Match rules for URLs based on domain and path patterns."""

    domains: tuple[str, ...]
    path_patterns: tuple[str, ...] = ()
    _compiled_path_patterns: tuple[re.Pattern[str], ...] = field(
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        compiled: list[re.Pattern[str]] = []
        for pattern in self.path_patterns:
            compiled.append(
                compile_safe_regex(
                    pattern,
                    label="url_triggers.path_patterns regex",
                )
            )
        object.__setattr__(self, "_compiled_path_patterns", tuple(compiled))

    def match(self, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or parsed.netloc or "").lower()
        if not host:
            return False
        if not any(_host_matches(host, domain) for domain in self.domains):
            return False
        if not self.path_patterns:
            return True
        path = parsed.path or "/"
        return any(pattern.search(path) for pattern in self._compiled_path_patterns)


def _host_matches(host: str, domain: str) -> bool:
    host = host.lower().strip(".")
    domain = domain.lower().strip(".")
    if host == domain:
        return True
    return host.endswith(f".{domain}")


def _format_step_error(adapter_name: str, index: int, step: object, exc: BaseException) -> str:
    step_name = step.__class__.__name__
    return f"Adapter '{adapter_name}' step {index} ({step_name}): {exc}"


def _trace_vars(step: object, kind: str) -> tuple[str, ...]:
    if not is_dataclass(step):
        return ()
    names: list[str] = []
    for item in fields(step):
        value = getattr(step, item.name)
        if isinstance(value, str) and (
            (kind == "input" and (item.name.endswith("_var") or item.name == "var"))
            or (kind == "output" and (item.name in {"output", "var"} or item.name.endswith("_as")))
        ):
            names.append(value)
        elif kind == "output" and item.name == "output" and isinstance(value, dict):
            names.extend(str(name) for name in value)
    return tuple(dict.fromkeys(names))


@dataclass(frozen=True)
class AdapterSpec:
    """An adapter definition with triggers and ordered steps."""

    name: str
    triggers: UrlTriggers
    steps: tuple[Step, ...]
    priority: int = 100
    headers: Mapping[str, str] = field(default_factory=dict)

    def matches(self, url: str) -> bool:
        return self.triggers.match(url)


class ScriptEngine:
    """Execute adapters and return resolved outputs."""

    def __init__(
        self,
        *,
        fetcher: Fetcher | None = None,
        parser: HtmlParser | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self._fetcher = fetcher if fetcher is not None else HttpxFetcher(headers=headers)
        # The HTML parser is built lazily so that non-HTML adapters/tests can
        # construct a `ScriptEngine` without the optional `lxml`/`cssselect`
        # dependencies being importable. Only steps that need an HTML parser
        # (currently `SelectStep`) trigger the build via `_get_parser`.
        self._parser = parser
        self._parser_factory: Callable[[], HtmlParser] = (
            (lambda: parser) if parser is not None else LxmlHtmlParser
        )

    def _get_parser(self) -> HtmlParser:
        if self._parser is None:
            self._parser = self._parser_factory()
        return self._parser

    def resolve(
        self,
        adapter: AdapterSpec,
        url: str,
        *,
        timeout: float | None = 60.0,
        on_step: Callable[[StepTrace], None] | None = None,
    ) -> ResolutionResult:
        """Run `adapter.steps` against `url` and return the resolved result.

        Parameters
        ----------
        adapter:
            The adapter whose steps should be executed.
        url:
            The URL that is being resolved. It populates the `input_url` family
            of variables.
        timeout:
            Overall budget in seconds for the whole `resolve()` call. Defaults
            to 60 seconds; pass `None` to disable the deadline. When set, an
            internal deadline is propagated through
            `ExecutionContext`; steps check it before expensive work and
            `FetchStep` additionally caps its retry backoff sleep so a slow or
            wedged fetch cannot exhaust the budget. Must be `> 0` when given.
        on_step:
            Optional callback that enables tracing and receives one `StepTrace`
            after each step, including steps that raise an execution error.
        """
        if timeout is not None:
            if not math.isfinite(timeout):
                raise ExecutionError("resolve timeout must be finite")
            if timeout <= 0:
                raise ExecutionError("resolve timeout must be > 0")
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        parsed = urlparse(url)
        host = parsed.hostname or parsed.netloc or ""
        path = parsed.path or "/"
        query = parsed.query or ""
        variables = VarStore(
            {
                "input_url": url,
                "input_host": host,
                "input_path": path,
                "input_query": query,
            }
        )
        ctx = ExecutionContext(
            variables=variables,
            fetcher=self._fetcher,
            get_parser=self._get_parser,
            headers=adapter.headers,
            deadline=deadline,
            trace_details={} if on_step is not None else None,
        )
        trace: list[StepTrace] | None = [] if on_step is not None else None
        for index, step in enumerate(adapter.steps):
            started = time.monotonic() if trace is not None else 0.0
            if ctx.trace_details is not None:
                ctx.trace_details.clear()
            error: str | None = None
            try:
                ctx.check_deadline()
                step.execute(ctx)
            except MissingDependencyError as exc:
                error = str(exc)
                raise MissingDependencyError(
                    _format_step_error(adapter.name, index, step, exc)
                ) from exc
            except ScrapletError as exc:
                error = str(exc)
                raise ExecutionError(_format_step_error(adapter.name, index, step, exc)) from exc
            except Exception as exc:
                error = str(exc)
                raise ExecutionError(_format_step_error(adapter.name, index, step, exc)) from exc
            finally:
                if trace is not None:
                    event = StepTrace(
                        step_type=step.__class__.__name__,
                        input_vars=_trace_vars(step, "input"),
                        output_vars=_trace_vars(step, "output"),
                        duration=time.monotonic() - started,
                        error=error,
                        details=dict(ctx.trace_details or {}),
                    )
                    trace.append(event)
                    on_step(event)
        return ResolutionResult(
            adapter=adapter.name,
            variables=variables.values,
            output=ctx.output,
            trace=tuple(trace) if trace is not None else None,
        )


def select_adapter(adapters: Iterable[AdapterSpec], url: str) -> AdapterSpec | None:
    matching = [adapter for adapter in adapters if adapter.matches(url)]
    if not matching:
        return None
    return sorted(matching, key=lambda adapter: (adapter.priority, adapter.name))[0]
