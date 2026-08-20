import re

import pytest

from scraplet_dsl.loader import load_adapter_bundle, load_adapters_from_dir
from scraplet_dsl.steps import DateTimeStep, FetchStep, JsonStep, ParseDateStep


def _select_step(**overrides: object) -> dict[str, object]:
    step: dict[str, object] = {
        "type": "select",
        "html_var": "html",
        "selector": "h1",
        "output": "title",
    }
    step.update(overrides)
    return step


def _fetch_step(**overrides: object) -> dict[str, object]:
    step: dict[str, object] = {"type": "fetch", "url_var": "input_url"}
    step.update(overrides)
    return step


def _replace_step(**overrides: object) -> dict[str, object]:
    step: dict[str, object] = {
        "type": "replace",
        "input_var": "text",
        "pattern": "x",
        "replacement": "y",
        "output": "out",
    }
    step.update(overrides)
    return step


def _regex_step(**overrides: object) -> dict[str, object]:
    step: dict[str, object] = {
        "type": "regex",
        "input_var": "text",
        "pattern": "x",
        "output": "out",
    }
    step.update(overrides)
    return step


@pytest.mark.parametrize(
    ("bundle", "expected"),
    [
        ({"adapters": []}, "schema_version must be an int"),
        ({"schema_version": "1", "adapters": []}, "schema_version must be an int"),
        ({"schema_version": True, "adapters": []}, "schema_version must be an int"),
        ({"schema_version": False, "adapters": []}, "schema_version must be an int"),
        ({"schema_version": 2, "adapters": []}, "Unsupported schema_version 2"),
    ],
)
def test_load_adapter_bundle_rejects_invalid_schema_version(
    bundle: dict[str, object],
    expected: str,
) -> None:
    with pytest.raises(Exception, match=expected):
        load_adapter_bundle(bundle)


@pytest.mark.parametrize(
    ("bundle", "expected"),
    [
        ({"schema_version": 1, "adapters": "nope"}, "adapters must be a list"),
        ({"schema_version": 1, "adapters": ["nope"]}, "adapter must be a table"),
        (
            {"schema_version": 1, "adapters": [{"url_triggers": {}, "steps": []}]},
            "adapter.name must be a non-empty string",
        ),
        (
            {"schema_version": 1, "adapters": [{"name": "demo", "steps": []}]},
            "url_triggers must be a table",
        ),
        (
            {
                "schema_version": 1,
                "adapters": [
                    {"name": "demo", "url_triggers": {}, "steps": []},
                ],
            },
            "url_triggers.domains must be a non-empty list",
        ),
        (
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                    },
                ],
            },
            "adapter 'demo' must include steps",
        ),
        (
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [None],
                    },
                ],
            },
            "step must be a table",
        ),
        (
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [{}],
                    },
                ],
            },
            "step.type must be a string",
        ),
        (
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [{"type": "unknown"}],
                    },
                ],
            },
            "Unknown step type: unknown",
        ),
    ],
)
def test_loader_rejects_malformed_bundle_shapes(bundle: dict[str, object], expected: str) -> None:
    with pytest.raises(Exception, match=expected):
        load_adapter_bundle(bundle)


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        ({"type": "assign", "var": "value", "value": object()}, "assign.value must be"),
        (
            {"type": "assign", "var": "value", "value": [1]},
            "assign.value list must be strings",
        ),
        ({"type": "output", "output": {}}, "output.output must be a non-empty table"),
        ({"type": "output", "output": {1: "value"}}, "output.output keys must be strings"),
        ({"type": "output", "output": {"value": object()}}, "output.output values must be"),
        (
            {"type": "output", "output": {"value": [1]}},
            "output.output list values must be strings",
        ),
        ({"type": "datetime", "var": "now", "format": 1}, "datetime.format must be a string"),
        (
            {"type": "parse_date", "input_var": "raw", "output": "date", "month_names": "jan"},
            "parse_date.month_names must be a list",
        ),
    ],
)
def test_loader_rejects_invalid_step_values(
    step: dict[str, object], expected: str, make_bundle_raw
) -> None:
    with pytest.raises(Exception, match=expected):
        load_adapter_bundle(make_bundle_raw(step))


def test_loader_rejects_invalid_trigger_lists_and_headers() -> None:
    invalid_bundles = [
        (
            {"domains": [1]},
            "url_triggers.domains must contain strings",
        ),
        (
            {"domains": ["example.com"], "path_patterns": "pattern"},
            "url_triggers.path_patterns must be a list",
        ),
        (
            {"domains": ["example.com"], "path_patterns": [""]},
            "url_triggers.path_patterns must contain strings",
        ),
    ]
    for triggers, expected in invalid_bundles:
        with pytest.raises(Exception, match=expected):
            load_adapter_bundle(
                {
                    "schema_version": 1,
                    "adapters": [
                        {
                            "name": "demo",
                            "url_triggers": triggers,
                            "steps": [{"type": "output", "output": {"ok": "yes"}}],
                        }
                    ],
                }
            )

    for headers, expected in [(None, "headers must be a table"), ({"": "value"}, "header keys")]:
        with pytest.raises(Exception, match=expected):
            load_adapter_bundle(
                {
                    "schema_version": 1,
                    "adapters": [
                        {
                            "name": "demo",
                            "url_triggers": {"domains": ["example.com"]},
                            "headers": headers,
                            "steps": [{"type": "output", "output": {"ok": "yes"}}],
                        }
                    ],
                }
            )


def test_load_adapters_from_dir_rejects_missing_or_invalid_toml(tmp_path) -> None:
    with pytest.raises(Exception, match="Not a directory"):
        load_adapters_from_dir(tmp_path / "missing")

    invalid = tmp_path / "invalid.toml"
    invalid.write_text("not = [valid", encoding="utf-8")
    with pytest.raises(Exception, match=r"Invalid TOML in .*invalid\.toml"):
        load_adapters_from_dir(tmp_path)


def test_loader_parses_new_step_types_and_fetch_options() -> None:
    bundle = load_adapter_bundle(
        {
            "schema_version": 1,
            "adapters": [
                {
                    "name": "demo",
                    "url_triggers": {"domains": ["example.com"]},
                    "steps": [
                        {
                            "type": "fetch",
                            "url_var": "input_url",
                            "retry": 2,
                            "retry_backoff": 1.25,
                            "timeout": 3,
                        },
                        {"type": "datetime", "var": "now"},
                        {
                            "type": "parse_date",
                            "input_var": "raw",
                            "output": "parsed",
                            "month_names": ["jan"],
                        },
                        {
                            "type": "json",
                            "input_var": "payload",
                            "path": "items[0]",
                            "output": "first",
                        },
                        {"type": "output", "output": {"ok": "yes"}},
                    ],
                }
            ],
        }
    )
    steps = bundle.adapters[0].steps
    assert isinstance(steps[0], FetchStep)
    assert steps[0].retry == 2
    assert steps[0].retry_backoff == 1.25
    assert steps[0].timeout == 3.0
    assert isinstance(steps[1], DateTimeStep)
    assert isinstance(steps[2], ParseDateStep)
    assert steps[2].month_names == ("jan",)
    assert isinstance(steps[3], JsonStep)


def test_load_adapters_from_dir_reads_single_adapter_file(tmp_path) -> None:
    adapter_file = tmp_path / "demo.toml"
    adapter_file.write_text(
        """
name = "demo"

[url_triggers]
domains = ["example.com"]

[[steps]]
type = "output"
[steps.output]
feed_url = "https://example.com/feed.xml"
""",
        encoding="utf-8",
    )

    bundle = load_adapters_from_dir(tmp_path)
    assert len(bundle.adapters) == 1
    assert bundle.adapters[0].name == "demo"


@pytest.mark.parametrize("field", ["retry_backoff", "timeout"])
def test_loader_rejects_non_finite_fetch_timing_from_toml(tmp_path, field: str) -> None:
    adapter_file = tmp_path / "non_finite.toml"
    adapter_file.write_text(
        f"""
name = "demo"

[url_triggers]
domains = ["example.com"]

[[steps]]
type = "fetch"
url = "https://example.com"
{field} = nan
""",
        encoding="utf-8",
    )

    with pytest.raises(
        Exception, match=rf"{re.escape(str(adapter_file))}: fetch\.{field} must be finite"
    ):
        load_adapters_from_dir(tmp_path)


def test_load_adapters_from_dir_includes_source_file_in_validation_errors(
    tmp_path,
) -> None:
    adapter_file = tmp_path / "broken.toml"
    adapter_file.write_text(
        """
name = "demo"

[url_triggers]
domains = ["example.com"]

[[steps]]
type = "select"
html_var = "html"
selector = "h1"
output = "title"
mode = 42
""",
        encoding="utf-8",
    )

    match = rf"{re.escape(str(adapter_file))}: select\.mode must be a string"
    with pytest.raises(Exception, match=match):
        load_adapters_from_dir(tmp_path)


def test_loader_enforces_step_limit(make_bundle_raw) -> None:
    bundle = make_bundle_raw({"type": "output", "output": {"ok": "yes"}})
    adapter = bundle["adapters"][0]
    adapter["steps"] *= 50
    assert len(load_adapter_bundle(bundle).adapters[0].steps) == 50

    adapter["steps"].append({"type": "output", "output": {"ok": "no"}})
    with pytest.raises(Exception, match="adapter 'demo' must contain at most 50 steps"):
        load_adapter_bundle(bundle)


def test_loader_enforces_adapter_limit() -> None:
    def make_adapter(index: int) -> dict[str, object]:
        return {
            "name": f"demo-{index}",
            "url_triggers": {"domains": ["example.com"]},
            "steps": [{"type": "output", "output": {"ok": "yes"}}],
        }

    adapters = [make_adapter(index) for index in range(200)]
    bundle: dict[str, object] = {"schema_version": 1, "adapters": adapters}
    assert len(load_adapter_bundle(bundle).adapters) == 200

    adapters.append(make_adapter(200))
    with pytest.raises(Exception, match="adapters must contain at most 200 entries"):
        load_adapter_bundle(bundle)


def test_load_adapters_from_dir_enforces_adapter_limit(tmp_path) -> None:
    for index in range(201):
        (tmp_path / f"{index:03}.toml").touch()

    with pytest.raises(Exception, match="adapter directory must contain at most 200 TOML files"):
        load_adapters_from_dir(tmp_path)


def test_loader_parses_adapter_headers() -> None:
    bundle = load_adapter_bundle(
        {
            "schema_version": 1,
            "adapters": [
                {
                    "name": "demo",
                    "url_triggers": {"domains": ["example.com"]},
                    "headers": {"User-Agent": "test-agent"},
                    "steps": [{"type": "output", "output": {"ok": "yes"}}],
                }
            ],
        }
    )
    adapter = bundle.adapters[0]
    assert adapter.headers == {"User-Agent": "test-agent"}


def test_loader_rejects_unsupported_adapter_url_field() -> None:
    with pytest.raises(Exception, match="'url' is not a supported adapter field"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url": "https://example.com/canonical",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [{"type": "output", "output": {"ok": "yes"}}],
                    }
                ],
            }
        )


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (_select_step(mode=42), "select.mode must be a string"),
        (_select_step(extract=["text"]), "select.extract must be a string"),
        (_select_step(mode="last"), r"SelectStep mode must be 'first' or 'all'"),
        (
            _select_step(extract="outer_html"),
            r"SelectStep extract must be 'text', 'html', or 'attr'",
        ),
    ],
)
def test_loader_rejects_invalid_select_options(
    step: dict[str, object], expected: str, make_bundle_raw
) -> None:
    with pytest.raises(Exception, match=expected):
        load_adapter_bundle(make_bundle_raw(step))


def test_loader_rejects_non_string_step_format() -> None:
    with pytest.raises(Exception, match="datetime.format must be a string"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [
                            {"type": "datetime", "var": "now", "format": 123},
                        ],
                    }
                ],
            }
        )


def test_loader_rejects_non_string_save_body_as() -> None:
    with pytest.raises(Exception, match="fetch.save_body_as must be a string"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [
                            {
                                "type": "fetch",
                                "url_var": "input_url",
                                "save_body_as": 7,
                            }
                        ],
                    }
                ],
            }
        )


def test_loader_rejects_string_template_value() -> None:
    """`template = "false"` must NOT silently become True (bool("false") is True)."""
    with pytest.raises(Exception, match="assign.template must be a bool"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [
                            {
                                "type": "assign",
                                "var": "raw",
                                "value": "hi",
                                "template": "false",
                            }
                        ],
                    }
                ],
            }
        )


def test_loader_accepts_explicit_bool_template_false() -> None:
    bundle = load_adapter_bundle(
        {
            "schema_version": 1,
            "adapters": [
                {
                    "name": "demo",
                    "url_triggers": {"domains": ["example.com"]},
                    "steps": [
                        {
                            "type": "assign",
                            "var": "raw",
                            "value": "hi",
                            "template": False,
                        }
                    ],
                }
            ],
        }
    )
    assert bundle.adapters[0].steps[0].template is False


def test_loader_rejects_non_scalar_regex_group() -> None:
    with pytest.raises(Exception, match="regex.group must be an int, string, or null"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [
                            {
                                "type": "regex",
                                "input_var": "text",
                                "pattern": "x",
                                "output": "out",
                                "group": ["1"],
                            }
                        ],
                    }
                ],
            }
        )


def test_loader_rejects_non_string_header_value() -> None:
    with pytest.raises(Exception, match="header 'X-Test' must be a string"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "headers": {"X-Test": 123},
                        "steps": [{"type": "output", "output": {"ok": "yes"}}],
                    }
                ],
            }
        )


def test_loader_rejects_non_string_url() -> None:
    with pytest.raises(Exception, match="fetch.url must be a string or null"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [{"type": "fetch", "url": 99, "save_body_as": "html"}],
                    }
                ],
            }
        )


def test_loader_rejects_fetch_with_both_url_and_url_var() -> None:
    with pytest.raises(Exception, match="FetchStep cannot specify both url and url_var"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [
                            {
                                "type": "fetch",
                                "url": "https://example.com/feed.xml",
                                "url_var": "input_url",
                            }
                        ],
                    }
                ],
            }
        )


def test_loader_rejects_bool_priority() -> None:
    with pytest.raises(Exception, match="adapter 'demo' priority must be an int"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "priority": True,
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [{"type": "output", "output": {"ok": "yes"}}],
                    }
                ],
            }
        )


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (_fetch_step(retry=True), r"fetch\.retry must be (an int|>= 0)"),
        (_fetch_step(retry=-1), r"fetch\.retry must be (an int|>= 0)"),
        (_fetch_step(retry=11), r"fetch\.retry must be <= 10"),
        (_fetch_step(retry_backoff=True), "fetch.retry_backoff must be a number"),
        (_fetch_step(retry_backoff=-1), "fetch.retry_backoff must be >= 0"),
        (_fetch_step(timeout=True), "fetch.timeout must be a number"),
        (_fetch_step(timeout=0), "fetch.timeout must be > 0"),
        (_fetch_step(timeout=-1), "fetch.timeout must be > 0"),
    ],
)
def test_loader_rejects_invalid_fetch_numeric_options(
    step: dict[str, object],
    expected: str,
    make_bundle_raw,
) -> None:
    with pytest.raises(Exception, match=expected):
        load_adapter_bundle(make_bundle_raw(step))


def test_loader_accepts_fetch_retry_ceiling(make_bundle_raw) -> None:
    bundle = load_adapter_bundle(make_bundle_raw(_fetch_step(retry=10)))

    assert bundle.adapters[0].steps[0].retry == 10


@pytest.mark.parametrize("value", [True, -1])
def test_loader_rejects_invalid_replace_count(value: object, make_bundle_raw) -> None:
    with pytest.raises(Exception, match=r"replace\.count must be (an int|>= 0)"):
        load_adapter_bundle(make_bundle_raw(_replace_step(count=value)))


def test_loader_rejects_invalid_path_pattern_regex() -> None:
    with pytest.raises(
        Exception,
        match=r"adapter 'demo': invalid url_triggers\.path_patterns regex '\(':",
    ):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {
                            "domains": ["example.com"],
                            "path_patterns": ["("],
                        },
                        "steps": [{"type": "output", "output": {"ok": "yes"}}],
                    }
                ],
            }
        )


def test_loader_rejects_unsafe_path_pattern_regex() -> None:
    with pytest.raises(
        Exception,
        match=r"adapter 'demo': unsafe url_triggers\.path_patterns regex '\^\(a\+\)\+\$':",
    ):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {
                            "domains": ["example.com"],
                            "path_patterns": [r"^(a+)+$"],
                        },
                        "steps": [{"type": "output", "output": {"ok": "yes"}}],
                    }
                ],
            }
        )


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (_regex_step(pattern=r"^(a+)+$"), r"unsafe regex\.pattern regex '\^\(a\+\)\+\$':"),
        (_replace_step(pattern=r"^(a+)+$"), r"unsafe replace\.pattern regex '\^\(a\+\)\+\$':"),
    ],
)
def test_loader_rejects_unsafe_step_regexes(
    step: dict[str, object], expected: str, make_bundle_raw
) -> None:
    with pytest.raises(Exception, match=expected):
        load_adapter_bundle(make_bundle_raw(step))


def test_loader_rejects_duplicate_adapter_names_in_bundle() -> None:
    with pytest.raises(Exception, match=r"duplicate adapter names: 'demo'"):
        load_adapter_bundle(
            {
                "schema_version": 1,
                "adapters": [
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.com"]},
                        "steps": [{"type": "output", "output": {"ok": "first"}}],
                    },
                    {
                        "name": "demo",
                        "url_triggers": {"domains": ["example.org"]},
                        "steps": [{"type": "output", "output": {"ok": "second"}}],
                    },
                ],
            }
        )


def test_loader_rejects_duplicate_adapter_names_from_directory(tmp_path) -> None:
    first = tmp_path / "a.toml"
    second = tmp_path / "b.toml"
    first.write_text(
        """
name = "demo"

[url_triggers]
domains = ["example.com"]

[[steps]]
type = "output"
[steps.output]
ok = "first"
""",
        encoding="utf-8",
    )
    second.write_text(
        """
name = "demo"

[url_triggers]
domains = ["example.org"]

[[steps]]
type = "output"
[steps.output]
ok = "second"
""",
        encoding="utf-8",
    )

    with pytest.raises(Exception, match=r"duplicate adapter names: 'demo'"):
        load_adapters_from_dir(tmp_path)
