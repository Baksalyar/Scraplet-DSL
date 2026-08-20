from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .engine import AdapterSpec, UrlTriggers
from .errors import ExecutionError, ScriptValidationError
from .regex_utils import compile_safe_regex, parse_regex_flags
from .steps import (
    AssertStep,
    AssignStep,
    DateTimeStep,
    FetchStep,
    JsonStep,
    OutputStep,
    ParseDateStep,
    RegexStep,
    ReplaceStep,
    SelectStep,
    SetUrlStep,
    Step,
)
from .types import Value

_MAX_ADAPTERS_PER_BUNDLE = 200
_MAX_STEPS_PER_ADAPTER = 50


@dataclass(frozen=True)
class AdapterBundle:
    """Loaded adapter bundle from a validated spec."""

    adapters: tuple[AdapterSpec, ...]

    def list_names(self) -> list[str]:
        return [adapter.name for adapter in self.adapters]


def load_adapter_bundle(raw: dict[str, object]) -> AdapterBundle:
    """Parse and validate a raw adapter bundle definition."""

    schema_version = raw.get("schema_version")
    if not _is_plain_int(schema_version):
        raise ScriptValidationError(f"schema_version must be an int (got {schema_version!r})")
    if schema_version != 1:
        raise ScriptValidationError(f"Unsupported schema_version {schema_version!r} (expected 1)")
    adapters_raw = raw.get("adapters")
    if not isinstance(adapters_raw, list):
        raise ScriptValidationError("adapters must be a list")
    if len(adapters_raw) > _MAX_ADAPTERS_PER_BUNDLE:
        raise ScriptValidationError(
            f"adapters must contain at most {_MAX_ADAPTERS_PER_BUNDLE} entries"
        )
    adapters: list[AdapterSpec] = []
    for item in adapters_raw:
        if not isinstance(item, dict):
            raise ScriptValidationError("adapter must be a table")
        adapters.append(_parse_adapter(item))
    _ensure_unique_adapter_names(adapters)
    return AdapterBundle(adapters=tuple(adapters))


def load_adapters_from_dir(directory: Path | str) -> AdapterBundle:
    """Load all adapter TOML files from a directory into a bundle."""

    dir_path = Path(directory)
    if not dir_path.is_dir():
        raise ScriptValidationError(f"Not a directory: {dir_path}")

    toml_files = sorted(dir_path.glob("*.toml"))
    if len(toml_files) > _MAX_ADAPTERS_PER_BUNDLE:
        raise ScriptValidationError(
            f"adapter directory must contain at most {_MAX_ADAPTERS_PER_BUNDLE} TOML files"
        )

    adapters: list[AdapterSpec] = []
    for toml_file in toml_files:
        try:
            with toml_file.open("rb") as handle:
                raw = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise ScriptValidationError(f"Invalid TOML in {toml_file}: {exc}") from exc

        if not isinstance(raw, dict):
            raise ScriptValidationError(f"Adapter file must contain a TOML table: {toml_file}")

        adapters.append(_parse_adapter(raw, source_file=str(toml_file)))

    _ensure_unique_adapter_names(adapters)
    return AdapterBundle(adapters=tuple(adapters))


def _parse_adapter(raw: dict[str, object], source_file: str | None = None) -> AdapterSpec:
    try:
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            raise ScriptValidationError("adapter.name must be a non-empty string")
        triggers = _parse_triggers(raw.get("url_triggers"), adapter_name=name)
        steps_raw = raw.get("steps")
        if not isinstance(steps_raw, list) or not steps_raw:
            raise ScriptValidationError(f"adapter '{name}' must include steps")
        if len(steps_raw) > _MAX_STEPS_PER_ADAPTER:
            raise ScriptValidationError(
                f"adapter '{name}' must contain at most {_MAX_STEPS_PER_ADAPTER} steps"
            )
        steps = tuple(_parse_step(step, adapter_name=name) for step in steps_raw)
        priority = _coerce_int(raw.get("priority"), f"adapter '{name}' priority", default=100)
        if "url" in raw:
            raise ScriptValidationError(
                f"adapter '{name}': 'url' is not a supported adapter field; "
                "use url_triggers to match URLs"
            )
        headers = raw.get("headers", {})
        if not isinstance(headers, dict):
            raise ScriptValidationError(f"adapter '{name}' headers must be a table")
        typed_headers: dict[str, str] = {}
        for key, value in headers.items():
            if not isinstance(key, str) or not key:
                raise ScriptValidationError(
                    f"adapter '{name}' header keys must be non-empty strings"
                )
            if not isinstance(value, str):
                raise ScriptValidationError(f"adapter '{name}' header '{key}' must be a string")
            typed_headers[key] = value
        return AdapterSpec(
            name=name,
            triggers=triggers,
            steps=steps,
            priority=priority,
            headers=typed_headers,
        )
    except ScriptValidationError as exc:
        if source_file is None:
            raise
        raise ScriptValidationError(f"{source_file}: {exc}") from exc


def _ensure_unique_adapter_names(adapters: list[AdapterSpec]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for adapter in adapters:
        if adapter.name in seen and adapter.name not in duplicates:
            duplicates.append(adapter.name)
        seen.add(adapter.name)
    if duplicates:
        listed = ", ".join(repr(name) for name in duplicates)
        raise ScriptValidationError(f"duplicate adapter names: {listed}")


def _parse_triggers(raw: object, adapter_name: str) -> UrlTriggers:
    if not isinstance(raw, dict):
        raise ScriptValidationError(f"adapter '{adapter_name}': url_triggers must be a table")
    domains_raw = raw.get("domains")
    if not isinstance(domains_raw, list) or not domains_raw:
        raise ScriptValidationError(
            f"adapter '{adapter_name}': url_triggers.domains must be a non-empty list"
        )
    domains = _coerce_str_list(domains_raw, f"adapter '{adapter_name}': url_triggers.domains")
    patterns_raw = raw.get("path_patterns", [])
    path_patterns = _coerce_str_list(
        patterns_raw, f"adapter '{adapter_name}': url_triggers.path_patterns"
    )
    try:
        return UrlTriggers(domains=tuple(domains), path_patterns=tuple(path_patterns))
    except ExecutionError as exc:
        raise ScriptValidationError(f"adapter '{adapter_name}': {exc}") from exc


def _parse_step(raw: object, adapter_name: str) -> Step:
    if not isinstance(raw, dict):
        raise ScriptValidationError(f"adapter '{adapter_name}': step must be a table")
    kind = raw.get("type")
    if not isinstance(kind, str):
        raise ScriptValidationError(f"adapter '{adapter_name}': step.type must be a string")
    try:
        if kind == "fetch":
            retry_backoff = _coerce_float(
                raw.get("retry_backoff"),
                "fetch.retry_backoff",
                min_value=0.0,
            )
            return FetchStep(
                url=_coerce_optional_str(raw.get("url"), "fetch.url"),
                url_var=_coerce_optional_str(raw.get("url_var"), "fetch.url_var"),
                save_body_as=_coerce_str(raw.get("save_body_as"), "fetch.save_body_as", "html"),
                save_status_as=_coerce_optional_str(
                    raw.get("save_status_as"), "fetch.save_status_as"
                ),
                save_final_url_as=_coerce_optional_str(
                    raw.get("save_final_url_as"), "fetch.save_final_url_as"
                ),
                retry=_coerce_int(
                    raw.get("retry"),
                    "fetch.retry",
                    default=0,
                    min_value=0,
                    max_value=10,
                ),
                timeout=_coerce_float(
                    raw.get("timeout"),
                    "fetch.timeout",
                    min_value=0.0,
                    exclusive_min=True,
                ),
                retry_backoff=0.5 if retry_backoff is None else retry_backoff,
            )
        if kind == "select":
            return SelectStep(
                html_var=_require_str(raw.get("html_var"), "select.html_var"),
                selector=_require_str(raw.get("selector"), "select.selector"),
                output=_require_str(raw.get("output"), "select.output"),
                mode=_coerce_str(raw.get("mode"), "select.mode", "first"),
                extract=_coerce_str(raw.get("extract"), "select.extract", "text"),
                attr=_coerce_optional_str(raw.get("attr"), "select.attr"),
            )
        if kind == "regex":
            flags = _coerce_optional_str(raw.get("flags"), "regex.flags")
            compile_safe_regex(
                _require_str(raw.get("pattern"), "regex.pattern"),
                parse_regex_flags(flags),
                label="regex.pattern regex",
            )
            return RegexStep(
                input_var=_require_str(raw.get("input_var"), "regex.input_var"),
                pattern=_require_str(raw.get("pattern"), "regex.pattern"),
                output=_require_str(raw.get("output"), "regex.output"),
                mode=_coerce_str(raw.get("mode"), "regex.mode", "search"),
                group=_coerce_group(raw.get("group")),
                flags=flags,
            )
        if kind == "replace":
            flags = _coerce_optional_str(raw.get("flags"), "replace.flags")
            compile_safe_regex(
                _require_str(raw.get("pattern"), "replace.pattern"),
                parse_regex_flags(flags),
                label="replace.pattern regex",
            )
            return ReplaceStep(
                input_var=_require_str(raw.get("input_var"), "replace.input_var"),
                pattern=_require_str(raw.get("pattern"), "replace.pattern"),
                replacement=_require_str(raw.get("replacement"), "replace.replacement"),
                output=_require_str(raw.get("output"), "replace.output"),
                flags=flags,
                count=_coerce_int(raw.get("count"), "replace.count", default=0, min_value=0),
            )
    except ExecutionError as exc:
        raise ScriptValidationError(str(exc)) from exc
    if kind == "assign":
        value = raw.get("value")
        if not isinstance(value, (str, int, float, bool, list)):
            raise ScriptValidationError("assign.value must be a scalar or list")
        if isinstance(value, list) and not all(isinstance(item, str) for item in value):
            raise ScriptValidationError("assign.value list must be strings")
        return AssignStep(
            var=_require_str(raw.get("var"), "assign.var"),
            value=value,
            template=_coerce_bool(raw.get("template"), "assign.template", True),
        )
    if kind == "assert":
        return AssertStep(
            var=_require_str(raw.get("var"), "assert.var"),
            message=_coerce_optional_str(raw.get("message"), "assert.message"),
        )
    if kind == "output":
        output = raw.get("output")
        if not isinstance(output, dict) or not output:
            raise ScriptValidationError("output.output must be a non-empty table")
        return OutputStep(output=_coerce_output_map(output))
    if kind == "set_url":
        value = _require_str(raw.get("value"), "set_url.value")
        return SetUrlStep(
            value=value,
            template=_coerce_bool(raw.get("template"), "set_url.template", True),
        )
    if kind == "datetime":
        return DateTimeStep(
            var=_require_str(raw.get("var"), "datetime.var"),
            format=_coerce_str(raw.get("format"), "datetime.format", "%Y-%m-%d"),
        )
    if kind == "parse_date":
        month_names_raw = raw.get("month_names")
        month_names: tuple[str, ...] | None = None
        if month_names_raw is not None:
            if not isinstance(month_names_raw, list):
                raise ScriptValidationError("parse_date.month_names must be a list")
            month_names = tuple(_coerce_str_list(month_names_raw, "parse_date.month_names"))
        return ParseDateStep(
            input_var=_require_str(raw.get("input_var"), "parse_date.input_var"),
            output=_require_str(raw.get("output"), "parse_date.output"),
            format=_coerce_str(raw.get("format"), "parse_date.format", "%Y-%m-%d"),
            month_names=month_names,
        )
    if kind == "json":
        return JsonStep(
            input_var=_require_str(raw.get("input_var"), "json.input_var"),
            path=_require_str(raw.get("path"), "json.path"),
            output=_require_str(raw.get("output"), "json.output"),
        )
    raise ScriptValidationError(f"Unknown step type: {kind}")


def _coerce_str(value: object, name: str, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ScriptValidationError(f"{name} must be a string")
    return value


def _coerce_optional_str(value: object, name: str | None = None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        label = f"{name} " if name else ""
        raise ScriptValidationError(f"{label}must be a string or null")
    return value


def _coerce_bool(value: object, name: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ScriptValidationError(f"{name} must be a bool")
    return value


def _coerce_group(value: object) -> int | str | None:
    if value is None or isinstance(value, (int, str)):
        return value
    raise ScriptValidationError("regex.group must be an int, string, or null")


def _require_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ScriptValidationError(f"{name} must be a non-empty string")
    return value


def _coerce_str_list(value: object, name: str) -> list[str]:
    if not isinstance(value, list):
        raise ScriptValidationError(f"{name} must be a list")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ScriptValidationError(f"{name} must contain strings")
        items.append(item)
    return items


def _coerce_output_map(value: dict[object, object]) -> dict[str, Value]:
    output: dict[str, Value] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not key:
            raise ScriptValidationError("output.output keys must be strings")
        if not isinstance(raw, (str, int, float, bool, list)):
            raise ScriptValidationError("output.output values must be scalars or list")
        if isinstance(raw, list) and not all(isinstance(item, str) for item in raw):
            raise ScriptValidationError("output.output list values must be strings")
        output[key] = raw
    return output


def _is_plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _coerce_int(
    value: object,
    name: str,
    *,
    default: int,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if value is None:
        result = default
    elif _is_plain_int(value):
        result = value
    else:
        raise ScriptValidationError(f"{name} must be an int")
    if min_value is not None and result < min_value:
        raise ScriptValidationError(f"{name} must be >= {min_value}")
    if max_value is not None and result > max_value:
        raise ScriptValidationError(f"{name} must be <= {max_value}")
    return result


def _coerce_float(
    value: object,
    name: str,
    *,
    min_value: float | None = None,
    exclusive_min: bool = False,
) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScriptValidationError(f"{name} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise ScriptValidationError(f"{name} must be finite")
    if min_value is not None:
        if exclusive_min and result <= min_value:
            raise ScriptValidationError(f"{name} must be > {min_value:g}")
        if not exclusive_min and result < min_value:
            raise ScriptValidationError(f"{name} must be >= {min_value:g}")
    return result
