from __future__ import annotations

import datetime as _datetime
import json
import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from typing import Protocol
from urllib.parse import urljoin, urlparse

from .errors import ExecutionError, MissingDependencyError
from .html import HtmlNode, HtmlParser
from .http import Fetcher
from .regex_utils import compile_safe_regex, parse_regex_flags
from .types import Value
from .variables import VarStore


@dataclass
class ExecutionContext:
    variables: VarStore
    fetcher: Fetcher
    get_parser: Callable[[], HtmlParser]
    headers: Mapping[str, str] = field(default_factory=dict)
    output: dict[str, Value] | None = None
    deadline: float | None = None
    trace_details: dict[str, object] | None = None
    html_selection_cache: dict[tuple[str, str, str], list[HtmlNode]] = field(default_factory=dict)

    def remaining(self) -> float | None:
        """Seconds left until the deadline, or None if no deadline is set.

        Always returns a non-negative value; once the deadline has passed,
        remaining() reports 0.0 so callers can use it to cap sleeps without
        needing to re-check `check_deadline()`.
        """
        if self.deadline is None:
            return None
        return max(0.0, self.deadline - time.monotonic())

    def check_deadline(self) -> None:
        """Raise ExecutionError if the resolution deadline has been reached.

        Steps that perform expensive work or sleep between retries should call
        this before doing so to keep `engine.resolve` bounded in time.
        """
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionError("resolution deadline exceeded")


class Step(Protocol):
    def execute(self, ctx: ExecutionContext) -> None:
        raise NotImplementedError


@dataclass(frozen=True)
class FetchStep:
    url: str | None = None
    url_var: str | None = None
    save_body_as: str = "html"
    save_status_as: str | None = None
    save_final_url_as: str | None = None
    retry: int = 0
    retry_backoff: float = 0.5
    timeout: float | None = None

    def __post_init__(self) -> None:
        if self.url and self.url_var:
            raise ExecutionError("FetchStep cannot specify both url and url_var")
        if not math.isfinite(self.retry_backoff):
            raise ExecutionError("FetchStep retry_backoff must be finite")
        if self.retry_backoff < 0:
            raise ExecutionError("FetchStep retry_backoff must be >= 0")
        if self.timeout is not None:
            if not math.isfinite(self.timeout):
                raise ExecutionError("FetchStep timeout must be finite")
            if self.timeout <= 0:
                raise ExecutionError("FetchStep timeout must be > 0")

    def execute(self, ctx: ExecutionContext) -> None:
        if self.url_var:
            raw = ctx.variables.require(self.url_var)
            url = str(raw)
        elif self.url:
            url = self.url
        else:
            raise ExecutionError("FetchStep requires url or url_var")
        url = ctx.variables.template(url)
        last_error: Exception | None = None
        attempts = max(1, self.retry + 1)
        for attempt in range(attempts):
            ctx.check_deadline()
            fetch_timeout = self.timeout
            remaining = ctx.remaining()
            if remaining is not None:
                if remaining <= 0:
                    raise ExecutionError(
                        f"FetchStep aborted: resolution deadline exceeded before attempt {attempt + 1}"
                    )
                if fetch_timeout is None or fetch_timeout > remaining:
                    fetch_timeout = remaining
            try:
                result = ctx.fetcher.fetch(url, timeout=fetch_timeout, headers=ctx.headers)
            except Exception as exc:
                last_error = exc
                if attempt < attempts - 1 and self.retry_backoff > 0:
                    sleep_for = self.retry_backoff * (attempt + 1)
                    remaining = ctx.remaining()
                    if remaining is not None:
                        if remaining <= 0:
                            raise ExecutionError(
                                f"FetchStep aborted: resolution deadline exceeded "
                                f"before retry {attempt + 2}"
                            ) from exc
                        if sleep_for > remaining:
                            sleep_for = remaining
                    time.sleep(sleep_for)
            else:
                # A custom fetcher may ignore the timeout argument, so reject a
                # result that returns after the resolution deadline.
                ctx.check_deadline()
                if ctx.trace_details is not None:
                    ctx.trace_details.update(status=result.status, final_url=result.final_url)
                break
        else:
            raise ExecutionError(f"FetchStep failed after {attempts} attempts: {last_error}")

        ctx.variables.set(self.save_body_as, result.body)
        if self.save_status_as:
            ctx.variables.set(self.save_status_as, result.status)
        if self.save_final_url_as:
            ctx.variables.set(self.save_final_url_as, result.final_url)


@dataclass(frozen=True)
class SelectStep:
    html_var: str
    selector: str
    output: str
    mode: str = "first"
    extract: str = "text"
    attr: str | None = None

    def __post_init__(self) -> None:
        if self.mode not in {"first", "all"}:
            raise ExecutionError("SelectStep mode must be 'first' or 'all'")
        if self.extract not in {"text", "html", "attr"}:
            raise ExecutionError("SelectStep extract must be 'text', 'html', or 'attr'")

    def execute(self, ctx: ExecutionContext) -> None:
        html_value = ctx.variables.require(self.html_var)
        html_text = html_value if isinstance(html_value, str) else str(html_value)
        parser = ctx.get_parser()
        cache_key = (self.html_var, html_text, self.selector)
        nodes = ctx.html_selection_cache.get(cache_key)
        if nodes is None:
            nodes = parser.select(html_text, self.selector)
            ctx.html_selection_cache[cache_key] = nodes
        if ctx.trace_details is not None:
            ctx.trace_details["match_count"] = len(nodes)
        extracted: list[str] = []
        for node in nodes:
            if self.extract == "text":
                extracted.append(node.text().strip())
            elif self.extract == "html":
                extracted.append(node.html())
            else:
                if not self.attr:
                    raise ExecutionError("SelectStep requires attr when extract='attr'")
                value = node.attr(self.attr)
                if value is not None:
                    extracted.append(value)
        if self.mode == "first":
            ctx.variables.set(self.output, extracted[0] if extracted else "")
        else:
            ctx.variables.set(self.output, extracted)


@dataclass(frozen=True)
class RegexStep:
    input_var: str
    pattern: str
    output: str
    mode: str = "search"
    group: int | str | None = None
    flags: str | None = None

    @cached_property
    def _regex(self) -> re.Pattern[str]:
        return compile_safe_regex(
            self.pattern,
            parse_regex_flags(self.flags),
            label="regex pattern",
        )

    def execute(self, ctx: ExecutionContext) -> None:
        value = ctx.variables.require(self.input_var)
        text = value if isinstance(value, str) else str(value)
        regex = self._regex
        if self.mode == "search":
            match = regex.search(text)
            if not match:
                ctx.variables.set(self.output, "")
                return
            if self.group is None:
                value = match.group(1) if match.re.groups else match.group(0)
            else:
                value = match.group(self.group)
            ctx.variables.set(self.output, "" if value is None else value)
        elif self.mode == "findall":
            if self.group is None:
                matches = regex.findall(text)
                extracted: list[str] = []
                for item in matches:
                    value = item[0] if isinstance(item, tuple) and item else item
                    extracted.append("" if value is None else str(value))
                ctx.variables.set(self.output, extracted)
            else:
                extracted = []
                for match in regex.finditer(text):
                    value = match.group(self.group)
                    extracted.append("" if value is None else value)
                ctx.variables.set(self.output, extracted)
        else:
            raise ExecutionError("RegexStep mode must be 'search' or 'findall'")


@dataclass(frozen=True)
class AssignStep:
    var: str
    value: Value
    template: bool = True

    def execute(self, ctx: ExecutionContext) -> None:
        if isinstance(self.value, str) and self.template:
            ctx.variables.set(self.var, ctx.variables.template(self.value))
        else:
            ctx.variables.set(self.var, self.value)


@dataclass(frozen=True)
class AssertStep:
    var: str
    message: str | None = None

    def execute(self, ctx: ExecutionContext) -> None:
        value = ctx.variables.get(self.var)
        is_empty_list = isinstance(value, list) and not value
        is_empty_str = isinstance(value, str) and not value.strip()
        if value is None or is_empty_list or is_empty_str:
            message = self.message or f"Missing or empty variable: {self.var}"
            raise ExecutionError(message)


@dataclass(frozen=True)
class OutputStep:
    output: dict[str, Value]

    def execute(self, ctx: ExecutionContext) -> None:
        resolved: dict[str, Value] = {}
        for key, value in self.output.items():
            if isinstance(value, str):
                resolved[key] = ctx.variables.template_value(value)
            else:
                resolved[key] = value
        ctx.output = resolved


@dataclass(frozen=True)
class SetUrlStep:
    value: str
    template: bool = True

    def execute(self, ctx: ExecutionContext) -> None:
        current = ctx.variables.get("input_url")
        if not isinstance(current, str) or not current:
            url = ctx.variables.template(self.value) if self.template else self.value
        else:
            url = _expand_set_url_value(ctx, self.value, self.template, current)
        if isinstance(current, str) and current and not urlparse(url).scheme:
            base = urlparse(current)._replace(query="", fragment="")
            url = urljoin(base.geturl(), url)
        ctx.variables.set_input_url(url)


def _expand_set_url_value(ctx: ExecutionContext, value: str, template: bool, current: str) -> str:
    """Expand `value` for `SetUrlStep` with URL-aware semantics.

    When `value` contains `${input_url}`, the literal text around the
    reference is treated as path manipulation: the prefix and suffix are
    appended around the base path (query string is preserved, fragment is
    dropped). Other `${var}` references are expanded normally.
    """
    if not template:
        return value
    if "${input_url}" not in value:
        return ctx.variables.template(value)
    head, tail = value.split("${input_url}", 1)
    head_expanded = ctx.variables.template(head) if head else ""
    tail_expanded = ctx.variables.template(tail) if tail else ""
    parsed = urlparse(current)
    base_path = parsed.path
    if base_path in ("", "/"):
        base_path = ""
    new_path = (
        head_expanded + base_path + tail_expanded if head_expanded else base_path + tail_expanded
    )
    parsed = parsed._replace(path=new_path, fragment="")
    return parsed.geturl()


@dataclass(frozen=True)
class ReplaceStep:
    input_var: str
    pattern: str
    replacement: str
    output: str
    flags: str | None = None
    count: int = 0

    @cached_property
    def _regex(self) -> re.Pattern[str]:
        return compile_safe_regex(
            self.pattern,
            parse_regex_flags(self.flags),
            label="replace pattern",
        )

    def execute(self, ctx: ExecutionContext) -> None:
        value = ctx.variables.require(self.input_var)
        text = value if isinstance(value, str) else str(value)
        replacement = ctx.variables.template(self.replacement)
        updated = self._regex.sub(replacement, text, count=max(0, self.count))
        if self.output == "input_url":
            ctx.variables.set_input_url(updated)
        else:
            ctx.variables.set(self.output, updated)


@dataclass(frozen=True)
class DateTimeStep:
    var: str
    format: str = "%Y-%m-%d"

    def execute(self, ctx: ExecutionContext) -> None:
        now = datetime.now(_datetime.UTC)
        formatted = now.strftime(self.format)
        ctx.variables.set(self.var, formatted)


@dataclass(frozen=True)
class ParseDateStep:
    input_var: str
    output: str
    format: str = "%Y-%m-%d"
    month_names: tuple[str, ...] | None = None

    def execute(self, ctx: ExecutionContext) -> None:
        value = ctx.variables.require(self.input_var)
        text = value if isinstance(value, str) else str(value)
        text = text.strip()
        if not text:
            ctx.variables.set(self.output, "")
            return
        parsed = self._parse_date(text)
        if parsed:
            formatted = parsed.strftime(self.format)
            ctx.variables.set(self.output, formatted)
        else:
            ctx.variables.set(self.output, "")

    def _parse_date(self, text: str) -> datetime | None:
        if self.month_names:
            return self._parse_with_custom_months(text)
        try:
            import dateparser
        except ImportError as exc:
            raise MissingDependencyError(
                "parse_date step requires optional dependency 'dateparser'"
            ) from exc

        result = dateparser.parse(text)
        return result

    def _parse_with_custom_months(self, text: str) -> datetime | None:
        month_names = self.month_names or ()
        month_map = {name.lower(): i + 1 for i, name in enumerate(month_names)}
        lowered = text.lower()
        for month_name, month_num in month_map.items():
            if re.search(rf"\b{re.escape(month_name)}\b", lowered):
                year_match = re.search(r"\b(19|20)\d{2}\b", text)
                year = int(year_match.group()) if year_match else datetime.now().year
                day_match = re.search(r"\b(\d{1,2})\b", text)
                day = int(day_match.group()) if day_match else 1
                try:
                    return datetime(year, month_num, day)
                except ValueError:
                    return None
        return None


@dataclass(frozen=True)
class JsonStep:
    input_var: str
    path: str
    output: str

    def execute(self, ctx: ExecutionContext) -> None:
        value = ctx.variables.require(self.input_var)
        text = value if isinstance(value, str) else str(value)
        text = text.strip()

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ExecutionError(f"JsonStep: invalid JSON - {exc}") from exc

        result = self._navigate(data, self.path)
        ctx.variables.set(self.output, result)

    def _navigate(self, data: object, path: str) -> Value:
        if not path:
            return self._to_value(data)

        parts = self._parse_path(path)
        current = data

        for i, (key, index) in enumerate(parts):
            if current is None:
                return ""

            remaining_path = ".".join(
                f"{k}[{idx}]" if isinstance(idx, int) else f"{k}[*]" if idx == "*" else k
                for k, idx in parts[i + 1 :]
            )

            if isinstance(current, dict):
                if key not in current:
                    return ""
                current = current[key]
                if index is not None:
                    if not isinstance(current, list):
                        return ""
                    if index == "*":
                        return self._extract_all_from_array(current, remaining_path)
                    if isinstance(index, int):
                        if 0 <= index < len(current):
                            current = current[index]
                        else:
                            return ""
            elif isinstance(current, list):
                if index == "*":
                    return self._extract_all_from_array(current, remaining_path)
                if isinstance(index, int):
                    if 0 <= index < len(current):
                        current = current[index]
                    else:
                        return ""
                elif key:
                    return self._pluck_from_array(current, key, remaining_path)
                else:
                    return self._list_to_values(current)
            else:
                return ""

        return self._to_value(current)

    def _extract_all_from_array(self, arr: list[object], remaining_path: str) -> Value:
        results: list[Value] = []
        for item in arr:
            value = self._navigate(item, remaining_path) if remaining_path else self._to_value(item)
            if isinstance(value, list):
                results.extend(value)
            else:
                results.append(value)
        return results

    def _to_value(self, data: object) -> Value:
        if data is None:
            return ""
        if isinstance(data, bool):
            return data
        if isinstance(data, (str, int, float)):
            return data
        if isinstance(data, list):
            return self._list_to_values(data)
        if isinstance(data, dict):
            return json.dumps(data)
        return str(data)

    def _pluck_from_array(self, arr: list[object], key: str, remaining_path: str) -> Value:
        results: list[Value] = []
        for item in arr:
            if isinstance(item, dict) and key in item:
                results.append(self._navigate(item[key], remaining_path))
        return results

    def _list_to_values(self, arr: list[object]) -> list[Value]:
        results: list[Value] = []
        for item in arr:
            results.append(self._to_value(item))
        return results

    def _parse_path(self, path: str) -> list[tuple[str, int | str | None]]:
        parts: list[tuple[str, int | str | None]] = []
        segments = path.split(".")

        for segment in segments:
            match = re.match(r"^(\w+)?(?:\[(\*|\d+)\])?$", segment)
            if match:
                key = match.group(1) or ""
                index_str = match.group(2)
                if index_str == "*":
                    index: int | str | None = "*"
                elif index_str:
                    index = int(index_str)
                else:
                    index = None
                parts.append((key, index))
            else:
                parts.append((segment, None))

        return parts
