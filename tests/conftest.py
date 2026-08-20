from collections.abc import Callable, Mapping
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from scraplet_dsl.engine import AdapterSpec, UrlTriggers
from scraplet_dsl.http import Fetcher, FetchResult


@pytest.fixture
def make_adapter() -> Callable[..., AdapterSpec]:
    def _make_adapter(
        steps: tuple[object, ...], domains: tuple[str, ...] = ("example.com",)
    ) -> AdapterSpec:
        return AdapterSpec(
            name="test-adapter",
            triggers=UrlTriggers(domains=domains),
            steps=steps,  # type: ignore[arg-type]
        )

    return _make_adapter


@pytest.fixture
def make_fetcher() -> Callable[..., Fetcher]:
    def _make_fetcher(
        bodies: Mapping[str, str] | None = None,
        *,
        status: int = 200,
        raise_error: BaseException | None = None,
    ) -> Fetcher:
        class ConfigurableFetcher:
            def fetch(
                self,
                url: str,
                *,
                timeout: float | None = None,
                headers: Mapping[str, str] | None = None,
            ) -> FetchResult:
                if raise_error is not None:
                    raise raise_error
                body = (bodies or {}).get(url, next(iter((bodies or {}).values()), ""))
                return FetchResult(body=body, status=status, final_url=url, headers={})

        return ConfigurableFetcher()

    return _make_fetcher


@pytest.fixture
def make_bundle_raw() -> Callable[[dict[str, object]], dict[str, object]]:
    def _make_bundle_raw(step: dict[str, object]) -> dict[str, object]:
        return {
            "schema_version": 1,
            "adapters": [
                {
                    "name": "demo",
                    "url_triggers": {"domains": ["example.com"]},
                    "steps": [step],
                }
            ],
        }

    return _make_bundle_raw


@pytest.fixture
def make_response() -> Callable[..., MagicMock]:
    def _make_response(
        *, status: int, body: bytes, url: str, location: str | None = None
    ) -> MagicMock:
        response = MagicMock(spec=httpx.Response)
        response.status_code = status
        response.url = url
        response.headers = {"location": location} if location else {}
        response.iter_bytes = MagicMock(return_value=iter([body]))
        response.next_request = None
        return response

    return _make_response


@pytest.fixture
def fixture_path() -> Callable[[str], Path]:
    root = Path(__file__).parent / "fixtures"
    return lambda name: root / name
