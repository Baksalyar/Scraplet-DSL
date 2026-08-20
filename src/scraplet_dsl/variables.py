from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .errors import ExecutionError
from .types import Value, Variables

_template_pattern = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


@dataclass
class VarStore:
    values: Variables = field(default_factory=dict)

    def get(self, name: str, default: Value | None = None) -> Value | None:
        return self.values.get(name, default)

    def require(self, name: str) -> Value:
        if name not in self.values:
            raise ExecutionError(f"Missing variable: {name}")
        return self.values[name]

    def set(self, name: str, value: Value) -> None:
        self.values[name] = value

    def set_input_url(self, url: str) -> None:
        """Update `input_url` and the derived `input_host`/`input_path`/`input_query` parts.

        Re-parsing the URL keeps the derived variables in sync after a rewrite
        via `SetUrlStep` or a `ReplaceStep` whose output is `input_url`.
        """
        parsed = urlparse(url)
        self.set("input_url", url)
        self.set("input_host", parsed.hostname or parsed.netloc or "")
        self.set("input_path", parsed.path or "/")
        self.set("input_query", parsed.query or "")

    def template(self, text: str) -> str:
        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in self.values:
                raise ExecutionError(f"Missing variable for template: {key}")
            value = self.values[key]
            return ",".join(str(item) for item in value) if isinstance(value, list) else str(value)

        return _template_pattern.sub(_replace, text)

    def template_value(self, text: str) -> Value:
        match = _template_pattern.fullmatch(text)
        if match:
            key = match.group(1)
            if key not in self.values:
                raise ExecutionError(f"Missing variable for template: {key}")
            return self.values[key]
        return self.template(text)
