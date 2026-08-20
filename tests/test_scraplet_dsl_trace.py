from collections.abc import Mapping

import pytest

from scraplet_dsl import StepTrace
from scraplet_dsl.engine import AdapterSpec, ScriptEngine, UrlTriggers
from scraplet_dsl.errors import ExecutionError
from scraplet_dsl.http import Fetcher, FetchResult
from scraplet_dsl.steps import FetchStep, OutputStep, SelectStep


class _Fetcher(Fetcher):
    def fetch(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResult:
        return FetchResult("<h1>Title</h1>", 200, url + "/final", {})


class _Node:
    def text(self) -> str:
        return "Title"

    def html(self) -> str:
        return "<h1>Title</h1>"

    def attr(self, name: str) -> str | None:
        return None


class _Parser:
    def select(self, html: str, selector: str) -> list[_Node]:
        return [_Node()]


def _adapter(*steps) -> AdapterSpec:
    return AdapterSpec("trace", UrlTriggers(("example.com",)), steps)


def test_resolve_trace_records_step_details_and_callback() -> None:
    events: list[StepTrace] = []
    adapter = _adapter(
        FetchStep(url_var="input_url", save_body_as="html", save_status_as="status"),
        SelectStep(html_var="html", selector="h1", output="title"),
        OutputStep(output={"title": "${title}"}),
    )

    result = ScriptEngine(fetcher=_Fetcher(), parser=_Parser()).resolve(
        adapter, "https://example.com/article", on_step=events.append
    )

    assert result.output == {"title": "Title"}
    assert result.trace == tuple(events)
    assert [event.step_type for event in events] == ["FetchStep", "SelectStep", "OutputStep"]
    assert events[0].input_vars == ("input_url",)
    assert events[0].output_vars == ("html", "status")
    assert events[0].details == {"status": 200, "final_url": "https://example.com/article/final"}
    assert events[1].details == {"match_count": 1}
    assert all(event.duration >= 0 for event in events)
    assert all(event.error is None for event in events)


def test_resolve_trace_is_disabled_without_callback() -> None:
    adapter = _adapter(OutputStep(output={"ok": "yes"}))

    result = ScriptEngine(fetcher=_Fetcher()).resolve(adapter, "https://example.com")

    assert result.output == {"ok": "yes"}
    assert result.trace is None


def test_resolve_trace_records_failure_before_raising() -> None:
    events: list[StepTrace] = []
    adapter = _adapter(SelectStep(html_var="missing", selector="h1", output="title"))

    with pytest.raises(ExecutionError, match="SelectStep"):
        ScriptEngine(fetcher=_Fetcher(), parser=_Parser()).resolve(
            adapter, "https://example.com", on_step=events.append
        )

    assert len(events) == 1
    assert events[0].step_type == "SelectStep"
    assert events[0].error == "Missing variable: missing"
