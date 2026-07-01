from collections.abc import Mapping

from scraplet_dsl.engine import AdapterSpec, ScriptEngine, UrlTriggers
from scraplet_dsl.html import LxmlHtmlParser
from scraplet_dsl.http import Fetcher, FetchResult
from scraplet_dsl.steps import FetchStep, OutputStep, RegexStep, SelectStep


class StubFetcher(Fetcher):
    def fetch(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResult:
        html = (
            "<html><head><title>Example</title></head>"
            '<body><h1>Sample Title</h1><time datetime="2024-01-01"></time></body>'
            "</html>"
        )
        return FetchResult(body=html, status=200, final_url=url, headers={})


def test_end_to_end_fetch_select_regex_output() -> None:
    steps = (
        FetchStep(url_var="input_url", save_body_as="html"),
        SelectStep(html_var="html", selector="h1", output="title"),
        RegexStep(
            input_var="html",
            pattern=r"datetime=\"([^\"]+)\"",
            output="published_at",
        ),
        OutputStep(output={"title": "${title}", "published_at": "${published_at}"}),
    )
    adapter = AdapterSpec(
        name="article",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    engine = ScriptEngine(fetcher=StubFetcher(), parser=LxmlHtmlParser())
    result = engine.resolve(adapter, "https://example.com/article")
    assert result.output == {"title": "Sample Title", "published_at": "2024-01-01"}
