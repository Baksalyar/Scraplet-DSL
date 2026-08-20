import builtins
from collections.abc import Mapping

import pytest

from scraplet_dsl.engine import AdapterSpec, ScriptEngine, UrlTriggers
from scraplet_dsl.errors import MissingDependencyError
from scraplet_dsl.html import LxmlHtmlParser
from scraplet_dsl.http import Fetcher, FetchResult
from scraplet_dsl.steps import AssignStep, OutputStep, SelectStep


class _UnusedFetcher(Fetcher):
    def fetch(
        self,
        url: str,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResult:
        raise AssertionError("fetcher should not be called")


class _CountingParser:
    def __init__(self) -> None:
        self.calls = 0

    def select(self, html: str, selector: str) -> list[object]:
        self.calls += 1
        return []


class _FalseyParser(_CountingParser):
    def __bool__(self) -> bool:
        return False


def test_lxml_parser_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = builtins.__import__

    def _fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("lxml") or name.startswith("cssselect"):
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    with pytest.raises(MissingDependencyError):
        LxmlHtmlParser()


def test_script_engine_construction_does_not_require_lxml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`ScriptEngine()` should not eagerly import lxml/cssselect.

    Only steps that actually need an HTML parser (currently `SelectStep`)
    should trigger the lazy build. Non-HTML adapters/tests can construct
    a `ScriptEngine` even when the optional dependencies are missing.
    """
    original_import = builtins.__import__

    def _fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("lxml") or name.startswith("cssselect"):
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)

    # Constructing the engine must not require lxml/cssselect.
    engine = ScriptEngine(fetcher=_UnusedFetcher())
    assert engine is not None

    # Running a non-HTML adapter (assign + output) must also work.
    steps = (
        AssignStep(var="greeting", value="hi", template=False),
        OutputStep(output={"msg": "${greeting}"}),
    )
    adapter = AdapterSpec(
        name="no_html",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    result = engine.resolve(adapter, "https://example.com")
    assert result.output == {"msg": "hi"}


def test_script_engine_caches_repeated_html_selection_per_resolve() -> None:
    parser = _CountingParser()
    steps = (
        AssignStep(var="html", value="<h1>x</h1>", template=False),
        SelectStep(html_var="html", selector="h1", output="first"),
        SelectStep(html_var="html", selector="h1", output="second"),
    )
    adapter = AdapterSpec(
        name="cached_select",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    result = ScriptEngine(fetcher=_UnusedFetcher(), parser=parser).resolve(
        adapter, "https://example.com"
    )

    assert result.variables["first"] == ""
    assert result.variables["second"] == ""
    assert parser.calls == 1


def test_script_engine_preserves_falsey_parser() -> None:
    parser = _FalseyParser()
    steps = (
        AssignStep(var="html", value="<h1>x</h1>", template=False),
        SelectStep(html_var="html", selector="h1", output="title"),
    )
    adapter = AdapterSpec(
        name="falsey_parser",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )

    result = ScriptEngine(fetcher=_UnusedFetcher(), parser=parser).resolve(
        adapter, "https://example.com"
    )

    assert parser.calls == 1
    assert result.variables["title"] == ""


def test_script_engine_defers_parser_build_until_select_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The parser is built only when a `SelectStep` runs.

    If a non-`SelectStep` step executes first, the engine should not yet have
    imported lxml/cssselect; the missing-dependency error is only raised when
    the select step actually needs the parser.
    """
    import_select = {"calls": 0}
    original_import = builtins.__import__

    def _tracking_import(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("lxml") or name.startswith("cssselect"):
            import_select["calls"] += 1
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _tracking_import)

    # No lxml/cssselect imports should happen before SelectStep runs.
    steps = (
        AssignStep(var="html", value="<h1>x</h1>", template=False),
        SelectStep(html_var="html", selector="h1", output="title"),
    )
    adapter = AdapterSpec(
        name="needs_html",
        triggers=UrlTriggers(domains=("example.com",)),
        steps=steps,
    )
    with pytest.raises(MissingDependencyError, match=r"lxml and cssselect are required"):
        ScriptEngine(fetcher=_UnusedFetcher()).resolve(adapter, "https://example.com")
    assert import_select["calls"] > 0
