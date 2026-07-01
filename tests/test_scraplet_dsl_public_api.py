import tomllib
from pathlib import Path

import scraplet_dsl
from scraplet_dsl import errors


def test_package_exposes_version() -> None:
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    assert scraplet_dsl.__version__ == pyproject["tool"]["poetry"]["version"]


def test_errors_all_lists_public_errors() -> None:
    assert set(errors.__all__) == {
        "ExecutionError",
        "MissingDependencyError",
        "ScrapletError",
        "ScriptValidationError",
    }
