import json
import math
import sys
from collections.abc import Mapping

import pytest

from scraplet_dsl.engine import AdapterSpec, ScriptEngine, UrlTriggers, select_adapter
from scraplet_dsl.errors import ExecutionError, MissingDependencyError
from scraplet_dsl.http import Fetcher, FetchResult
from scraplet_dsl.steps import (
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
)


class _UnusedFetcher(Fetcher):
    def fetch(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResult:
        raise AssertionError("fetcher should not be called")


class _FalseyFetcher(Fetcher):
    def __init__(self) -> None:
        self.calls = 0

    def __bool__(self) -> bool:
        return False

    def fetch(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResult:
        self.calls += 1
        return FetchResult(body="custom", status=200, final_url=url, headers={})


def test_adapter_match_domain() -> None:
    triggers = UrlTriggers(domains=("example.com",), path_patterns=("^/news",))
    adapter = AdapterSpec(name="example", triggers=triggers, steps=())
    assert adapter.matches("https://example.com/news") is True
    assert adapter.matches("https://sub.example.com/news") is True
    assert adapter.matches("https://example.com/other") is False


def test_url_triggers_match_path_patterns() -> None:
    triggers = UrlTriggers(domains=("example.com",), path_patterns=(r"^/news/[0-9]+$",))

    assert triggers.match("https://example.com/news/42") is True
    assert triggers.match("https://example.com/news/latest") is False


def test_script_engine_assign_and_output() -> None:
    steps = (
        AssignStep(var="channel_id", value="UC123", template=False),
        OutputStep(output={"feed_url": "https://example.com/feed?c=${channel_id}"}),
    )
    adapter = AdapterSpec(
        name="demo",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com")
    assert result.adapter == "demo"
    assert result.output is not None
    assert result.output["feed_url"] == "https://example.com/feed?c=UC123"


def test_script_engine_preserves_falsey_fetcher() -> None:
    fetcher = _FalseyFetcher()
    adapter = AdapterSpec(
        name="falsey_fetcher",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(FetchStep(url_var="input_url", save_body_as="body"),),
    )

    result = ScriptEngine(fetcher=fetcher).resolve(adapter, "https://example.com")

    assert fetcher.calls == 1
    assert result.variables["body"] == "custom"


def test_regex_step_search_group() -> None:
    steps = (
        AssignStep(var="html", value="channel_id=UC123", template=False),
        RegexStep(input_var="html", pattern=r"channel_id=([A-Za-z0-9]+)", output="cid"),
        OutputStep(output={"feed_url": "https://example.com/feed?c=${cid}"}),
    )
    adapter = AdapterSpec(
        name="regex",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com")
    assert result.output is not None
    assert str(result.output["feed_url"]).endswith("c=UC123")


def test_engine_populates_input_parts() -> None:
    adapter = AdapterSpec(
        name="parts",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(),
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com/path?q=1")
    assert result.variables["input_host"] == "example.com"
    assert result.variables["input_path"] == "/path"
    assert result.variables["input_query"] == "q=1"


def test_set_url_step_updates_input_url() -> None:
    steps = (
        SetUrlStep(value="${input_url}/rss"),
        OutputStep(output={"feed_url": "${input_url}"}),
    )
    adapter = AdapterSpec(
        name="rewrite",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com")
    assert result.output is not None
    assert result.output["feed_url"] == "https://example.com/rss"


def test_replace_step_updates_input_url() -> None:
    steps = (
        ReplaceStep(
            input_var="input_url",
            pattern=r"/$",
            replacement="/rss",
            output="input_url",
        ),
        OutputStep(output={"feed_url": "${input_url}"}),
    )
    adapter = AdapterSpec(
        name="replace",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com/")
    assert result.output is not None
    assert result.output["feed_url"] == "https://example.com/rss"


def test_set_url_step_refreshes_derived_url_parts() -> None:
    steps = (
        SetUrlStep(value="${input_url}/rss"),
        OutputStep(
            output={
                "url": "${input_url}",
                "host": "${input_host}",
                "path": "${input_path}",
                "query": "${input_query}",
            }
        ),
    )
    adapter = AdapterSpec(
        name="rewrite_parts",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com/news?c=1")
    assert result.output is not None
    assert result.output["url"] == "https://example.com/news/rss?c=1"
    assert result.output["host"] == "example.com"
    assert result.output["path"] == "/news/rss"
    assert result.output["query"] == "c=1"


def test_set_url_step_prefix_and_suffix_wrap_the_existing_path() -> None:
    steps = (
        SetUrlStep(value="archive${input_url}/rss"),
        OutputStep(output={"url": "${input_url}", "path": "${input_path}"}),
    )
    adapter = AdapterSpec(
        name="rewrite_prefix_suffix",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com/news?c=1")
    assert result.output is not None
    assert result.output["url"] == "https://example.com/archive/news/rss?c=1"
    assert result.output["path"] == "/archive/news/rss"


def test_set_url_step_relative_value_joins_against_input_url() -> None:
    """Relative values are joined onto `input_url` via `urljoin`, preserving the
    query string instead of being concatenated verbatim into the path."""
    steps = (
        SetUrlStep(value="/feed"),
        OutputStep(output={"url": "${input_url}"}),
    )
    adapter = AdapterSpec(
        name="join",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com/news?c=1")
    assert result.output is not None
    assert result.output["url"] == "https://example.com/feed"


def test_set_url_step_absolute_value_overrides_input_url() -> None:
    """Values with a scheme are treated as absolute URL overrides."""
    steps = (
        SetUrlStep(value="https://other.example/feed"),
        OutputStep(output={"url": "${input_url}", "host": "${input_host}"}),
    )
    adapter = AdapterSpec(
        name="absolute",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com/news")
    assert result.output is not None
    assert result.output["url"] == "https://other.example/feed"
    assert result.output["host"] == "other.example"


def test_replace_step_on_input_url_refreshes_derived_url_parts() -> None:
    steps = (
        ReplaceStep(
            input_var="input_url",
            pattern=r"^https://([^/]+)/.*$",
            replacement=r"https://\1/feed",
            output="input_url",
        ),
        OutputStep(
            output={
                "url": "${input_url}",
                "host": "${input_host}",
                "path": "${input_path}",
            }
        ),
    )
    adapter = AdapterSpec(
        name="replace_parts",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    result = engine.resolve(adapter, "https://example.com/old/path?x=1")
    assert result.output is not None
    assert result.output["url"] == "https://example.com/feed"
    assert result.output["host"] == "example.com"
    assert result.output["path"] == "/feed"


def test_datetime_step_formats_value() -> None:
    steps = (
        DateTimeStep(var="now", format="%Y"),
        OutputStep(output={"year": "${now}"}),
    )
    adapter = AdapterSpec(
        name="datetime",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.output is not None
    assert str(result.output["year"]).isdigit()
    assert len(str(result.output["year"])) == 4


def test_parse_date_step_with_custom_month_names() -> None:
    steps = (
        AssignStep(var="date_raw", value="14 september 2024", template=False),
        ParseDateStep(
            input_var="date_raw",
            output="date",
            format="%Y-%m-%d",
            month_names=(
                "january",
                "february",
                "march",
                "april",
                "may",
                "june",
                "july",
                "august",
                "september",
                "october",
                "november",
                "december",
            ),
        ),
        OutputStep(output={"date": "${date}"}),
    )
    adapter = AdapterSpec(
        name="parse_date",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.output is not None
    assert result.output["date"] == "2024-09-14"


def test_parse_date_step_custom_month_names_do_not_match_inside_other_words() -> None:
    steps = (
        AssignStep(var="date_raw", value="smart 14 2024", template=False),
        ParseDateStep(
            input_var="date_raw",
            output="date",
            format="%Y-%m-%d",
            month_names=("mar",),
        ),
        OutputStep(output={"date": "${date}"}),
    )
    adapter = AdapterSpec(
        name="parse_date_no_substring_match",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.output is not None
    assert result.output["date"] == ""


def test_select_adapter_uses_name_as_deterministic_tiebreaker() -> None:
    alpha = AdapterSpec(
        name="alpha",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(),
        priority=10,
    )
    beta = AdapterSpec(
        name="beta",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(),
        priority=10,
    )

    assert select_adapter([alpha, beta], "https://example.com/news") is alpha
    assert select_adapter([beta, alpha], "https://example.com/news") is alpha


def _resolve_json_path(payload: object, path: str) -> object:
    steps = (
        AssignStep(
            var="payload",
            value=json.dumps(payload),
            template=False,
        ),
        JsonStep(input_var="payload", path=path, output="value"),
    )
    adapter = AdapterSpec(
        name="json",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    return result.variables["value"]


@pytest.mark.parametrize(
    ("payload", "path", "expected"),
    [
        ({"items": [{"name": "a"}, {"name": "b"}]}, "items[*].name", ["a", "b"]),
        ({"items": [{"id": 1}, {"id": 2}, {"id": 3}]}, "items[*].id", [1, 2, 3]),
        (
            {"items": [{"ok": True, "score": 1.5}, {"ok": False, "score": 2.25}]},
            "items[*].ok",
            [True, False],
        ),
        (
            {"items": [{"ok": True, "score": 1.5}, {"ok": False, "score": 2.25}]},
            "items[*].score",
            [1.5, 2.25],
        ),
        ({"matrix": [[1, 2], [3, 4]]}, "matrix", [[1, 2], [3, 4]]),
        ({"items": [{"id": 42}, {"id": 7}]}, "items[0].id", 42),
        ({"items": [{"id": 42}, {"id": 7}]}, "items[1].id", 7),
        ({"items": [{"name": "a"}, {"name": "b"}]}, "items.name", ["a", "b"]),
        (
            {"items": [{"name": {"first": "a"}}, {"name": {"first": "b"}}]},
            "items.name.first",
            ["a", "b"],
        ),
        ({"obj": {"name": "a"}}, "obj[0]", ""),
        ({"obj": {"name": "a"}}, "obj[*]", ""),
    ],
)
def test_json_step_preserves_path_result_shapes_and_scalar_types(
    payload: object,
    path: str,
    expected: object,
) -> None:
    assert _resolve_json_path(payload, path) == expected


def test_json_typed_list_renders_in_partial_output_template() -> None:
    steps = (
        AssignStep(
            var="payload",
            value=json.dumps({"items": [{"id": 1}, {"id": 2.5}, {"id": False}]}),
            template=False,
        ),
        JsonStep(input_var="payload", path="items[*].id", output="ids"),
        OutputStep(output={"ids": "IDs=${ids}"}),
    )
    adapter = AdapterSpec(
        name="json_template",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["ids"] == [1, 2.5, False]
    assert result.output == {"ids": "IDs=1,2.5,False"}


def test_json_step_invalid_json_raises_execution_error() -> None:
    steps = (
        AssignStep(var="payload", value="{invalid}", template=False),
        JsonStep(input_var="payload", path="items[*].name", output="names"),
    )
    adapter = AdapterSpec(
        name="json_invalid",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match="JsonStep: invalid JSON"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


class _RetryFetcher(Fetcher):
    def __init__(self) -> None:
        self.calls = 0
        self.timeouts: list[float | None] = []

    def fetch(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResult:
        self.calls += 1
        self.timeouts.append(timeout)
        if self.calls < 3:
            raise RuntimeError("temporary")
        return FetchResult(body="ok", status=200, final_url=url, headers={})


def test_fetch_step_retries_and_passes_timeout() -> None:
    fetcher = _RetryFetcher()
    steps = (
        FetchStep(
            url_var="input_url",
            retry=2,
            retry_backoff=0,
            timeout=1.5,
            save_body_as="html",
        ),
        OutputStep(output={"body": "${html}"}),
    )
    adapter = AdapterSpec(
        name="fetch_retry",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=fetcher).resolve(adapter, "https://example.com")
    assert fetcher.calls == 3
    assert fetcher.timeouts == [1.5, 1.5, 1.5]
    assert result.output is not None
    assert result.output["body"] == "ok"


def test_fetch_step_saves_status_and_final_url() -> None:
    class RedirectingFetcher(Fetcher):
        def fetch(
            self,
            url: str,
            *,
            timeout: float | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> FetchResult:
            return FetchResult(
                body="body",
                status=206,
                final_url="https://example.com/final",
                headers={},
            )

    adapter = AdapterSpec(
        name="fetch_metadata",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            FetchStep(
                url_var="input_url",
                save_body_as="body",
                save_status_as="status",
                save_final_url_as="final_url",
            ),
        ),
    )

    result = ScriptEngine(fetcher=RedirectingFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["body"] == "body"
    assert result.variables["status"] == 206
    assert result.variables["final_url"] == "https://example.com/final"


def test_fetch_step_raises_after_retry_exhaustion() -> None:
    class AlwaysFailFetcher(Fetcher):
        def fetch(
            self,
            url: str,
            *,
            timeout: float | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> FetchResult:
            raise RuntimeError("unavailable")

    adapter = AdapterSpec(
        name="fetch_exhausted",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(FetchStep(url_var="input_url", retry=2, retry_backoff=0),),
    )

    with pytest.raises(ExecutionError, match=r"FetchStep failed after 3 attempts: unavailable"):
        ScriptEngine(fetcher=AlwaysFailFetcher()).resolve(adapter, "https://example.com")


def test_fetch_step_applies_linear_retry_backoff(monkeypatch) -> None:
    fetcher = _RetryFetcher()
    sleeps: list[float] = []
    monkeypatch.setattr("scraplet_dsl.steps.time.sleep", sleeps.append)
    adapter = AdapterSpec(
        name="fetch_backoff",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(FetchStep(url_var="input_url", retry=2, retry_backoff=0.25, save_body_as="html"),),
    )

    ScriptEngine(fetcher=fetcher).resolve(adapter, "https://example.com")
    assert sleeps == [0.25, 0.5]


def test_fetch_step_passes_headers() -> None:
    class HeaderFetcher(Fetcher):
        def __init__(self) -> None:
            self.passed_headers = None

        def fetch(
            self,
            url: str,
            *,
            timeout: float | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> FetchResult:
            self.passed_headers = headers
            return FetchResult(body="ok", status=200, final_url=url, headers={})

    fetcher = HeaderFetcher()
    adapter = AdapterSpec(
        name="headers_test",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(FetchStep(url_var="input_url"),),
        headers={"X-Test-Adapter": "adapter-value"},
    )

    # Test adapter headers are passed to fetcher.fetch()
    ScriptEngine(fetcher=fetcher).resolve(adapter, "https://example.com")
    assert fetcher.passed_headers == {"X-Test-Adapter": "adapter-value"}


def test_engine_wraps_invalid_regex_into_execution_error() -> None:
    steps = (
        AssignStep(var="text", value="hello", template=False),
        RegexStep(input_var="text", pattern="(", output="bad"),
    )
    adapter = AdapterSpec(
        name="bad_regex",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"step 1 \(RegexStep\):"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_engine_wraps_invalid_regex_group_into_execution_error() -> None:
    steps = (
        AssignStep(var="text", value="abc", template=False),
        RegexStep(input_var="text", pattern=r"(a)", output="bad", group=5),
    )
    adapter = AdapterSpec(
        name="bad_group",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"step 1 \(RegexStep\):"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_regex_step_ignores_case_with_flags() -> None:
    steps = (
        AssignStep(var="text", value="Hello World", template=False),
        RegexStep(input_var="text", pattern=r"hello", output="match", flags="i"),
    )
    adapter = AdapterSpec(
        name="flags",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.variables["match"] == "Hello"


def test_regex_step_search_without_match_saves_empty_string() -> None:
    adapter = AdapterSpec(
        name="regex_no_match",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            AssignStep(var="text", value="hello", template=False),
            RegexStep(input_var="text", pattern="world", output="match"),
        ),
    )

    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["match"] == ""


@pytest.mark.parametrize("group", [None, 1, "optional"])
def test_regex_step_search_normalizes_unmatched_optional_group(group: int | str | None) -> None:
    adapter = AdapterSpec(
        name="regex_optional_group",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            AssignStep(var="text", value="b", template=False),
            RegexStep(
                input_var="text",
                pattern=r"(?P<optional>a)?b",
                output="match",
                group=group,
            ),
        ),
    )

    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["match"] == ""


@pytest.mark.parametrize("group", [None, 1, "optional"])
def test_regex_step_findall_normalizes_unmatched_optional_group(group: int | str | None) -> None:
    adapter = AdapterSpec(
        name="regex_optional_findall",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            AssignStep(var="text", value="b", template=False),
            RegexStep(
                input_var="text",
                pattern=r"(?P<optional>a)?b",
                output="matches",
                mode="findall",
                group=group,
            ),
        ),
    )

    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["matches"] == [""]


def test_regex_step_rejects_unknown_flag() -> None:
    steps = (
        AssignStep(var="text", value="hi", template=False),
        RegexStep(input_var="text", pattern="hi", output="match", flags="x"),
    )
    adapter = AdapterSpec(
        name="bad_flag",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"Unknown regex flag\(s\): x"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_regex_step_findall_supports_named_and_numeric_groups() -> None:
    steps = (
        AssignStep(var="text", value="alpha-1 beta-22", template=False),
        RegexStep(
            input_var="text",
            pattern=r"(?P<word>[a-z]+)-(\d+)",
            output="words",
            mode="findall",
            group="word",
        ),
        RegexStep(
            input_var="text",
            pattern=r"(?P<word>[a-z]+)-(\d+)",
            output="ids",
            mode="findall",
            group=2,
        ),
    )
    adapter = AdapterSpec(
        name="findall_groups",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.variables["words"] == ["alpha", "beta"]
    assert result.variables["ids"] == ["1", "22"]


def test_regex_step_findall_invalid_group_is_wrapped() -> None:
    steps = (
        AssignStep(var="text", value="alpha-1", template=False),
        RegexStep(
            input_var="text",
            pattern=r"(?P<word>[a-z]+)-(\d+)",
            output="bad",
            mode="findall",
            group=5,
        ),
    )
    adapter = AdapterSpec(
        name="findall_bad_group",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"step 1 \(RegexStep\):"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_regex_step_reuses_compiled_pattern_between_resolutions(monkeypatch) -> None:
    step = RegexStep(input_var="text", pattern=r"hello", output="match", flags="i")
    adapter = AdapterSpec(
        name="flags_cached",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(AssignStep(var="text", value="Hello World", template=False), step),
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())

    first = engine.resolve(adapter, "https://example.com")
    assert first.variables["match"] == "Hello"

    def fail_compile(*args, **kwargs):
        raise AssertionError("unexpected re.compile during execute")

    monkeypatch.setattr("scraplet_dsl.steps.re.compile", fail_compile)
    second = engine.resolve(adapter, "https://example.com")
    assert second.variables["match"] == "Hello"


def test_replace_step_ignores_case_with_flags() -> None:
    steps = (
        AssignStep(var="text", value="Hello World", template=False),
        ReplaceStep(
            input_var="text",
            pattern="hello",
            replacement="hi",
            output="out",
            flags="i",
        ),
    )
    adapter = AdapterSpec(
        name="replace_flags",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.variables["out"] == "hi World"


def test_regex_step_rejects_duplicate_flag() -> None:
    steps = (
        AssignStep(var="text", value="hi", template=False),
        RegexStep(input_var="text", pattern="hi", output="match", flags="ii"),
    )
    adapter = AdapterSpec(
        name="dup_flag",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"Duplicate regex flag\(s\): i"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_replace_step_rejects_unknown_flag() -> None:
    steps = (
        AssignStep(var="text", value="hi", template=False),
        ReplaceStep(
            input_var="text",
            pattern="hi",
            replacement="bye",
            output="out",
            flags="q",
        ),
    )
    adapter = AdapterSpec(
        name="replace_bad_flag",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"Unknown regex flag\(s\): q"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_replace_step_rejects_duplicate_flag() -> None:
    steps = (
        AssignStep(var="text", value="hi", template=False),
        ReplaceStep(
            input_var="text",
            pattern="hi",
            replacement="bye",
            output="out",
            flags="ii",
        ),
    )
    adapter = AdapterSpec(
        name="replace_dup_flag",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"Duplicate regex flag\(s\): i"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_engine_wraps_unsafe_regex_into_execution_error() -> None:
    steps = (
        AssignStep(var="text", value="aaaaaaaaaaaaaaaaaaaaaaaaa!", template=False),
        RegexStep(input_var="text", pattern=r"^(a+)+$", output="bad"),
    )
    adapter = AdapterSpec(
        name="unsafe_regex",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(ExecutionError, match=r"unsafe regex pattern '\^\(a\+\)\+\$':"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_replace_step_reuses_compiled_pattern_between_resolutions(monkeypatch) -> None:
    step = ReplaceStep(
        input_var="text",
        pattern="hello",
        replacement="hi",
        output="out",
        flags="i",
    )
    adapter = AdapterSpec(
        name="replace_cached",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(AssignStep(var="text", value="Hello World", template=False), step),
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())

    first = engine.resolve(adapter, "https://example.com")
    assert first.variables["out"] == "hi World"

    def fail_compile(*args, **kwargs):
        raise AssertionError("unexpected re.compile during execute")

    monkeypatch.setattr("scraplet_dsl.steps.re.compile", fail_compile)
    second = engine.resolve(adapter, "https://example.com")
    assert second.variables["out"] == "hi World"


def test_datetime_step_emits_utc_value_with_tz_aware_now(monkeypatch) -> None:
    """`DateTimeStep` now uses `datetime.now(datetime.UTC)` instead of a naive
    local timestamp. Verify the formatted output reflects the tz-aware value
    we injected, not whatever the host's local clock returns.
    """
    import datetime as _datetime
    from datetime import datetime

    fixed = datetime(2030, 1, 2, 3, 4, 5, tzinfo=_datetime.UTC)

    class _FixedDateTime:
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                raise AssertionError("DateTimeStep should request a tz-aware datetime")
            return fixed.astimezone(tz)

    monkeypatch.setattr("scraplet_dsl.steps.datetime", _FixedDateTime)
    steps = (
        DateTimeStep(var="now", format="%Y-%m-%dT%H:%M:%S%z"),
        OutputStep(output={"stamp": "${now}"}),
    )
    adapter = AdapterSpec(
        name="datetime_utc",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert result.output is not None
    assert result.output["stamp"] == "2030-01-02T03:04:05+0000"


def test_select_step_requires_attr_for_attribute_extraction() -> None:
    adapter = AdapterSpec(
        name="select_missing_attr",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            AssignStep(var="html", value="<root><a>link</a></root>", template=False),
            SelectStep(html_var="html", selector="a", output="value", extract="attr"),
        ),
    )

    with pytest.raises(ExecutionError, match="SelectStep requires attr when extract='attr'"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


@pytest.mark.parametrize("value", [None, [], "   "])
def test_assert_step_rejects_missing_and_empty_values(value) -> None:
    class ValueStep:
        def execute(self, ctx) -> None:
            ctx.variables.set("value", value)

    adapter = AdapterSpec(
        name="assert_empty",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(ValueStep(), AssertStep(var="value")),
    )

    with pytest.raises(ExecutionError, match="Missing or empty variable: value"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_assert_step_uses_custom_message() -> None:
    adapter = AdapterSpec(
        name="assert_message",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(AssertStep(var="missing", message="required field missing"),),
    )

    with pytest.raises(ExecutionError, match="required field missing"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_parse_date_step_reports_missing_optional_dependency(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "dateparser", None)
    adapter = AdapterSpec(
        name="parse_date_missing_dependency",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            AssignStep(var="raw", value="14 September 2024", template=False),
            ParseDateStep(input_var="raw", output="date"),
        ),
    )

    with pytest.raises(MissingDependencyError, match="optional dependency 'dateparser'"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")


def test_resolve_rejects_non_positive_timeout() -> None:
    steps = (OutputStep(output={"ok": "yes"}),)
    adapter = AdapterSpec(
        name="timeout_validation",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    with pytest.raises(ExecutionError, match="resolve timeout must be > 0"):
        engine.resolve(adapter, "https://example.com", timeout=0)
    with pytest.raises(ExecutionError, match="resolve timeout must be > 0"):
        engine.resolve(adapter, "https://example.com", timeout=-0.5)


@pytest.mark.parametrize("timeout", [math.nan, math.inf, -math.inf])
def test_resolve_rejects_non_finite_timeout(timeout: float) -> None:
    adapter = AdapterSpec(
        name="non_finite_timeout",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(OutputStep(output={"ok": "yes"}),),
    )

    with pytest.raises(ExecutionError, match="resolve timeout must be finite"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(
            adapter, "https://example.com", timeout=timeout
        )


class _ProbeStep:
    """Plain `Step` protocol implementation that records execution."""

    def __init__(self) -> None:
        self.executions = 0

    def execute(self, ctx) -> None:
        self.executions += 1


def test_resolve_uses_default_timeout(monkeypatch) -> None:
    """Omitting `timeout=` should propagate the default 60-second deadline."""
    from scraplet_dsl.steps import ExecutionContext

    monkeypatch.setattr("scraplet_dsl.engine.time.monotonic", lambda: 100.0)

    probe = _ProbeStep()
    steps = (probe, OutputStep(output={"ok": "yes"}))
    adapter = AdapterSpec(
        name="no_deadline",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    captured: list[ExecutionContext] = []

    real_execute = OutputStep.execute

    def spy_execute(self: OutputStep, ctx: ExecutionContext) -> None:
        captured.append(ctx)
        return real_execute(self, ctx)

    OutputStep.execute = spy_execute  # type: ignore[method-assign]
    try:
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    finally:
        OutputStep.execute = real_execute  # type: ignore[method-assign]

    assert len(captured) == 1
    assert captured[0].deadline == 160.0
    assert captured[0].remaining() == 60.0


def test_resolve_deadline_aborts_before_step_executes(monkeypatch) -> None:
    """A deadline that elapsed during a previous step must abort the next one."""
    probe = _ProbeStep()
    steps = (probe, OutputStep(output={"ok": "yes"}))
    adapter = AdapterSpec(
        name="slow_then_expired",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    import scraplet_dsl.engine as engine_module

    ticks = iter([100.0, 100.0, 100.1])
    monkeypatch.setattr(engine_module.time, "monotonic", lambda: next(ticks))

    with pytest.raises(
        ExecutionError, match=r"step 1 \(OutputStep\): resolution deadline exceeded"
    ):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com", timeout=0.05)

    assert probe.executions == 1


def test_fetch_step_caps_retry_backoff_sleep_to_remaining_budget(monkeypatch) -> None:
    """Retry sleeps must not exceed the remaining deadline budget."""
    sleeps: list[float] = []
    monkeypatch.setattr("scraplet_dsl.steps.time.sleep", sleeps.append)

    fetcher = _RetryFetcher()  # fails twice, succeeds on attempt 3
    steps = (
        FetchStep(url_var="input_url", retry=3, retry_backoff=1.0, save_body_as="html"),
        OutputStep(output={"body": "${html}"}),
    )
    adapter = AdapterSpec(
        name="fetch_capped_sleep",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = ScriptEngine(fetcher=fetcher).resolve(
        adapter,
        "https://example.com",
        timeout=0.05,
    )
    assert fetcher.calls == 3
    assert result.output is not None
    assert result.output["body"] == "ok"
    # Backoff would normally be 1.0s and 2.0s; deadline caps them aggressively.
    assert sleeps, "expected at least one capped retry sleep"
    assert all(sleep <= 0.05 for sleep in sleeps), sleeps


def test_fetch_step_caps_timeout_and_rejects_late_completion(monkeypatch) -> None:
    clock = [100.0]

    class _LateFetcher(Fetcher):
        def __init__(self) -> None:
            self.timeouts: list[float | None] = []

        def fetch(
            self,
            url: str,
            *,
            timeout: float | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> FetchResult:
            self.timeouts.append(timeout)
            clock[0] = 100.06
            return FetchResult(body="late", status=200, final_url=url, headers={})

    fetcher = _LateFetcher()
    adapter = AdapterSpec(
        name="late_fetch",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(FetchStep(url_var="input_url", save_body_as="body"),),
    )
    monkeypatch.setattr("scraplet_dsl.engine.time.monotonic", lambda: clock[0])

    with pytest.raises(ExecutionError, match=r"step 0 \(FetchStep\): resolution deadline exceeded"):
        ScriptEngine(fetcher=fetcher).resolve(adapter, "https://example.com", timeout=0.01)

    assert fetcher.timeouts == [pytest.approx(0.01)]


def test_fetch_step_aborts_when_no_budget_left_for_next_retry(monkeypatch) -> None:
    """If the remaining budget is already 0 between retries, raise rather than
    starting another attempt that the deadline would immediately reject.
    """

    class _AlwaysFailFetcher(Fetcher):
        def __init__(self) -> None:
            self.calls = 0

        def fetch(
            self,
            url: str,
            *,
            timeout: float | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> FetchResult:
            self.calls += 1
            raise RuntimeError("nope")

    sleeps: list[float] = []
    monkeypatch.setattr("scraplet_dsl.steps.time.sleep", sleeps.append)

    # Drive `time.monotonic()` so the deadline (computed once at the start
    # of `resolve`) is still in the future during the first fetch but already
    # elapsed by the time the retry path checks the remaining budget.
    counter = [0]
    import scraplet_dsl.steps as steps_module

    def advancing_monotonic() -> float:
        counter[0] += 1
        # Advance enough per call that, after five monotonic calls, time has
        # caught up with the tiny `timeout` budget below.
        return 100.0 + (counter[0] - 1) * 0.00025

    monkeypatch.setattr(steps_module.time, "monotonic", advancing_monotonic)

    fetcher = _AlwaysFailFetcher()
    steps = (
        FetchStep(
            url_var="input_url",
            retry=5,
            retry_backoff=0.5,
            save_body_as="html",
        ),
    )
    adapter = AdapterSpec(
        name="no_budget",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    with pytest.raises(
        ExecutionError, match=r"FetchStep aborted: resolution deadline exceeded before retry 2"
    ):
        ScriptEngine(fetcher=fetcher).resolve(
            adapter,
            "https://example.com",
            timeout=0.001,  # tiny; advancing monotonic quickly exceeds it
        )
    # Only the first attempt ran; the step refused to start a second one
    # because there was no budget left for the backoff.
    assert fetcher.calls == 1
    assert sleeps == []


def test_fetch_step_rejects_non_positive_timeout_direct_construction() -> None:
    with pytest.raises(ExecutionError, match="FetchStep timeout must be > 0"):
        FetchStep(url="https://example.com", timeout=0)

    with pytest.raises(ExecutionError, match="FetchStep timeout must be > 0"):
        FetchStep(url="https://example.com", timeout=-1)


@pytest.mark.parametrize("retry_backoff", [math.nan, math.inf, -math.inf])
def test_fetch_step_rejects_non_finite_retry_backoff_direct_construction(
    retry_backoff: float,
) -> None:
    with pytest.raises(ExecutionError, match="FetchStep retry_backoff must be finite"):
        FetchStep(url="https://example.com", retry_backoff=retry_backoff)


@pytest.mark.parametrize("timeout", [math.nan, math.inf, -math.inf])
def test_fetch_step_rejects_non_finite_timeout_direct_construction(timeout: float) -> None:
    with pytest.raises(ExecutionError, match="FetchStep timeout must be finite"):
        FetchStep(url="https://example.com", timeout=timeout)


def test_select_all_preserves_empty_text_values() -> None:
    # Wrapped in a single root so lxml doesn't coalesce the multi-root
    # fragment into the first <div> (which would duplicate "hello").
    steps = (
        AssignStep(
            var="html",
            value="<root><div></div><div>hello</div></root>",
            template=False,
        ),
        SelectStep(html_var="html", selector="div", output="values", mode="all"),
    )
    adapter = AdapterSpec(
        name="select_empty_text",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["values"] == ["", "hello"]


def test_select_all_preserves_empty_attr_values() -> None:
    steps = (
        AssignStep(
            var="html",
            value='<a href=""></a><a href="https://example.com"></a>',
            template=False,
        ),
        SelectStep(
            html_var="html",
            selector="a",
            output="hrefs",
            mode="all",
            extract="attr",
            attr="href",
        ),
    )
    adapter = AdapterSpec(
        name="select_empty_attr",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    result = ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")

    assert result.variables["hrefs"] == ["", "https://example.com"]
