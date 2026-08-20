from pathlib import Path

from scraplet_dsl.engine import ScriptEngine
from scraplet_dsl.html import LxmlHtmlParser
from scraplet_dsl.steps import FetchStep, OutputStep, RegexStep, SelectStep


def test_end_to_end_fetch_select_regex_output(make_adapter, make_fetcher, fixture_path) -> None:
    html = Path(fixture_path("article.html")).read_text()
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
    adapter = make_adapter(steps)
    engine = ScriptEngine(
        fetcher=make_fetcher({"https://example.com/article": html}), parser=LxmlHtmlParser()
    )
    result = engine.resolve(adapter, "https://example.com/article")
    assert result.output == {"title": "Sample Title", "published_at": "2024-01-01"}
