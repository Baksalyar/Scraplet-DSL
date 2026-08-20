import json

import pytest

from scraplet_dsl.engine import AdapterSpec, ScriptEngine, UrlTriggers
from scraplet_dsl.html import LxmlHtmlParser
from scraplet_dsl.http import FetchResult
from scraplet_dsl.loader import load_adapter_bundle
from scraplet_dsl.regex_utils import compile_safe_regex
from scraplet_dsl.steps import (
    AssignStep,
    FetchStep,
    JsonStep,
    OutputStep,
    RegexStep,
)


class _BenchmarkFetcher:
    def fetch(self, url: str, *, timeout: float | None = None, headers=None) -> FetchResult:
        return FetchResult(
            body=json.dumps({"title": "Benchmark article", "url": url}),
            status=200,
            final_url=url,
            headers={},
        )


def _engine_adapter() -> tuple[ScriptEngine, AdapterSpec]:
    adapter = AdapterSpec(
        name="benchmark",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=(
            AssignStep(var="seed", value="benchmark"),
            FetchStep(url_var="input_url", save_body_as="payload"),
            JsonStep(input_var="payload", path="title", output="title"),
            RegexStep(input_var="title", pattern=r"(Benchmark) article", output="kind"),
            OutputStep(output={"title": "${title}", "kind": "${kind}"}),
        ),
    )
    return ScriptEngine(fetcher=_BenchmarkFetcher()), adapter


def _large_bundle() -> dict[str, object]:
    step = {"type": "assign", "var": "value", "value": "benchmark"}
    adapters = [
        {
            "name": f"adapter-{index}",
            "url_triggers": {"domains": ["example.com"]},
            "steps": [step] * 10,
        }
        for index in range(100)
    ]
    return {"schema_version": 1, "adapters": adapters}


@pytest.mark.benchmark
def test_benchmark_resolve(benchmark) -> None:
    engine, adapter = _engine_adapter()
    result = benchmark(engine.resolve, adapter, "https://example.com/article")
    assert result.output == {"title": "Benchmark article", "kind": "Benchmark"}


@pytest.mark.benchmark
def test_benchmark_html_select(benchmark) -> None:
    parser = LxmlHtmlParser()
    html = (
        "<main>" + "".join(f"<article><h2>Item {i}</h2></article>" for i in range(50)) + "</main>"
    )
    result = benchmark(parser.select, html, "article h2")
    assert len(result) == 50


@pytest.mark.benchmark
def test_benchmark_compile_safe_regex(benchmark) -> None:
    result = benchmark(
        compile_safe_regex,
        r"(?im)^article\s+[a-z]+$",
        label="benchmark",
    )
    assert result.search("Article title")


@pytest.mark.benchmark
def test_benchmark_load_adapter_bundle(benchmark) -> None:
    result = benchmark(load_adapter_bundle, _large_bundle())
    assert len(result.adapters) == 100
