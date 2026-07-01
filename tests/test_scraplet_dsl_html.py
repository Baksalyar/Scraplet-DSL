import builtins

import pytest

from scraplet_dsl.engine import AdapterSpec, ScriptEngine, UrlTriggers
from scraplet_dsl.errors import MissingDependencyError
from scraplet_dsl.html import LxmlHtmlParser
from scraplet_dsl.steps import AssignStep, OutputStep, SelectStep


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
    engine = ScriptEngine()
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
        ScriptEngine().resolve(adapter, "https://example.com")
    assert import_select["calls"] > 0
