from unittest.mock import MagicMock, patch

import httpx
import pytest

from scraplet_dsl.http import HttpxFetcher


@pytest.mark.parametrize(
    ("global_headers", "local_headers", "expected_headers"),
    [
        (
            {"X-Global": "global", "User-Agent": "test-agent"},
            {"X-Local": "local"},
            {"X-Global": "global", "X-Local": "local", "User-Agent": "test-agent"},
        ),
        ({"Authorization": "global"}, {"authorization": "local"}, {"Authorization": "global"}),
    ],
)
def test_httpx_fetcher_merges_headers(
    global_headers: dict[str, str],
    local_headers: dict[str, str],
    expected_headers: dict[str, str],
    make_response,
) -> None:
    mock_response = make_response(status=200, body=b"ok", url="https://example.com/")

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = mock_response

        fetcher = HttpxFetcher(headers=global_headers, allow_domains=("example.com",))
        fetcher.fetch("https://example.com/", headers=local_headers)

        mock_client_class.assert_called_once()
        _, kwargs = mock_client_class.call_args
        headers = kwargs["headers"]
        assert all(headers[key] == value for key, value in expected_headers.items())
        # Redirects must be handled manually so per-redirect validation runs.
        assert kwargs["follow_redirects"] is False


def test_httpx_fetcher_rejects_disallowed_scheme() -> None:
    """Disallowed schemes must be rejected before the client opens a socket."""
    fetcher = HttpxFetcher(allow_domains=("example.com",))
    with patch("httpx.Client") as mock_client_class:
        mock_client_class.return_value.__enter__.return_value.send.side_effect = AssertionError(
            "client.send should not be called for unsupported schemes"
        )
        with pytest.raises(httpx.HTTPError, match="unsupported URL scheme"):
            fetcher.fetch("ftp://example.com/")


def test_httpx_fetcher_rejects_host_not_in_allowlist_before_request() -> None:
    """Allowlist enforcement must happen before the HTTP request is sent."""
    fetcher = HttpxFetcher(allow_domains=("allowed.example",))
    with patch("httpx.Client") as mock_client_class:
        mock_client_class.return_value.__enter__.return_value.send.side_effect = AssertionError(
            "client.send should not be called for disallowed hosts"
        )
        with pytest.raises(httpx.HTTPError, match="domain not allowed"):
            fetcher.fetch("https://blocked.example/")


def test_httpx_fetcher_allows_host_in_allowlist_subdomain(make_response) -> None:
    """Subdomains of an allowed domain are accepted."""
    mock_response = make_response(status=200, body=b"ok", url="https://api.allowed.example/")
    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = mock_response
        result = HttpxFetcher(
            allow_domains=("allowed.example",),
            block_private_networks=False,
        ).fetch("https://api.allowed.example/")
    assert result.body == "ok"


def test_httpx_fetcher_private_network_blocking_is_enabled_by_default(make_response) -> None:
    mock_response = make_response(status=200, body=b"ok", url="http://127.0.0.1/")

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = mock_response

        with pytest.raises(httpx.HTTPError, match="private or local network"):
            HttpxFetcher(allow_domains=("127.0.0.1",)).fetch("http://127.0.0.1/")

        mock_client.send.assert_not_called()


def test_httpx_fetcher_private_network_blocking_can_be_disabled(make_response) -> None:
    mock_response = make_response(status=200, body=b"ok", url="http://127.0.0.1/")

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = mock_response

        result = HttpxFetcher(allow_domains=("127.0.0.1",), block_private_networks=False).fetch(
            "http://127.0.0.1/"
        )

    assert result.body == "ok"


def test_httpx_fetcher_warns_when_domain_allowlist_is_unset() -> None:
    with pytest.warns(UserWarning, match=r"allows all public http\(s\) hosts"):
        HttpxFetcher()


def test_httpx_fetcher_blocks_private_ip_literal_before_request() -> None:
    fetcher = HttpxFetcher(allow_domains=("127.0.0.1",), block_private_networks=True)

    with patch("httpx.Client") as mock_client_class:
        mock_client_class.return_value.__enter__.return_value.send.side_effect = AssertionError(
            "client.send should not be called for private IP literals"
        )
        with pytest.raises(httpx.HTTPError, match="private or local network"):
            fetcher.fetch("http://127.0.0.1/")


def test_httpx_fetcher_blocks_hostname_resolving_to_private_ip_before_request() -> None:
    fetcher = HttpxFetcher(allow_domains=("internal.example",), block_private_networks=True)

    with (
        patch(
            "scraplet_dsl.http.socket.getaddrinfo",
            return_value=[(None, None, None, "", ("127.0.0.1", 0))],
        ),
        patch("httpx.Client") as mock_client_class,
    ):
        mock_client_class.return_value.__enter__.return_value.send.side_effect = AssertionError(
            "client.send should not be called for private DNS targets"
        )
        with pytest.raises(httpx.HTTPError, match="private or local network"):
            fetcher.fetch("https://internal.example/")


def test_httpx_fetcher_allows_public_resolved_host_when_private_blocking_enabled(
    make_response,
) -> None:
    mock_response = make_response(status=200, body=b"ok", url="https://example.com/")

    with (
        patch(
            "scraplet_dsl.http.socket.getaddrinfo",
            return_value=[(None, None, None, "", ("93.184.216.34", 0))],
        ),
        patch("httpx.Client") as mock_client_class,
    ):
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = mock_response
        result = HttpxFetcher(allow_domains=("example.com",), block_private_networks=True).fetch(
            "https://example.com/"
        )

    assert result.body == "ok"


def test_httpx_fetcher_validates_every_redirect_target() -> None:
    """Redirects to disallowed hosts are rejected before being contacted.

    The first response is a 302 pointing at a blocked host; the fetcher must
    not issue the second request at all.
    """
    redirect = MagicMock(spec=httpx.Response)
    redirect.status_code = 302
    redirect.url = "https://allowed.example/start"
    redirect.headers = {"location": "https://blocked.example/elsewhere"}
    next_request = MagicMock()
    next_request.url = "https://blocked.example/elsewhere"
    redirect.next_request = next_request
    redirect.iter_bytes = MagicMock(return_value=iter([]))

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.side_effect = [
            redirect,
            AssertionError("second request must not be issued"),
        ]
        with pytest.raises(httpx.HTTPError, match="domain not allowed"):
            HttpxFetcher(
                allow_domains=("allowed.example",),
                block_private_networks=False,
            ).fetch("https://allowed.example/start")
        # Only the initial request was actually sent.
        assert mock_client.send.call_count == 1


def test_httpx_fetcher_rejects_redirect_to_disallowed_scheme() -> None:
    """Redirects to non-http(s) schemes are rejected before being followed."""
    redirect = MagicMock(spec=httpx.Response)
    redirect.status_code = 302
    redirect.url = "https://example.com/start"
    redirect.headers = {"location": "file:///etc/passwd"}
    next_request = MagicMock()
    next_request.url = "file:///etc/passwd"
    redirect.next_request = next_request
    redirect.iter_bytes = MagicMock(return_value=iter([]))

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = redirect
        with pytest.raises(httpx.HTTPError, match="unsupported URL scheme"):
            HttpxFetcher(allow_domains=("example.com",)).fetch("https://example.com/start")


def test_httpx_fetcher_blocks_redirect_to_private_network_before_request() -> None:
    redirect = MagicMock(spec=httpx.Response)
    redirect.status_code = 302
    redirect.url = "https://example.com/start"
    redirect.headers = {"location": "http://127.0.0.1/admin"}
    next_request = MagicMock()
    next_request.url = "http://127.0.0.1/admin"
    redirect.next_request = next_request
    redirect.iter_bytes = MagicMock(return_value=iter([]))

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.side_effect = [
            redirect,
            AssertionError("private redirect target must not be contacted"),
        ]
        with pytest.raises(httpx.HTTPError, match="private or local network"):
            HttpxFetcher(
                allow_domains=("example.com", "127.0.0.1"), block_private_networks=True
            ).fetch("https://example.com/start")
        assert mock_client.send.call_count == 1


def test_httpx_fetcher_enforces_max_redirects() -> None:
    """Redirects past `max_redirects` are rejected without another request."""

    def _redirect(target: str) -> MagicMock:
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 302
        resp.url = target
        resp.headers = {"location": f"{target}?n=next"}
        next_request = MagicMock()
        next_request.url = f"{target}?n=next"
        resp.next_request = next_request
        resp.iter_bytes = MagicMock(return_value=iter([]))
        return resp

    chain = [_redirect(f"https://example.com/{i}") for i in range(10)]
    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.side_effect = chain
        with pytest.raises(httpx.HTTPError, match="too many redirects"):
            HttpxFetcher(allow_domains=("example.com",), max_redirects=3).fetch(
                "https://example.com/0"
            )


def test_httpx_fetcher_streams_body_and_enforces_max_bytes() -> None:
    """Oversized responses must be rejected without buffering the full body."""
    fetcher = HttpxFetcher(allow_domains=("example.com",), max_bytes=8)
    response = MagicMock(spec=httpx.Response)
    response.status_code = 200
    response.url = "https://example.com/big"
    response.headers = {}

    chunks = [b"1234", b"5678", b"more data past the limit"]
    response.iter_bytes = MagicMock(return_value=iter(chunks))
    response.next_request = None

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = response
        with pytest.raises(httpx.HTTPError, match="response too large"):
            fetcher.fetch("https://example.com/big")


def test_httpx_fetcher_reads_body_via_iter_bytes() -> None:
    """Successful responses stream the body via `iter_bytes` (not `text`)."""
    fetcher = HttpxFetcher(allow_domains=("example.com",), max_bytes=1024)
    response = MagicMock(spec=httpx.Response)
    response.status_code = 200
    response.url = "https://example.com/"
    response.headers = {"Content-Type": "text/html"}
    response.iter_bytes = MagicMock(return_value=iter([b"hello ", b"world"]))
    response.next_request = None

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = response
        result = fetcher.fetch("https://example.com/")
    assert result.body == "hello world"
    response.iter_bytes.assert_called()
    assert mock_client.send.call_args.kwargs["stream"] is True


def test_httpx_fetcher_aborts_oversized_body_during_download() -> None:
    """A streaming response should stop being consumed once the size cap trips."""

    class ObservedStream(httpx.SyncByteStream):
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = chunks
            self.yielded = 0
            self.closed = False

        def __iter__(self):
            for chunk in self._chunks:
                self.yielded += 1
                yield chunk

        def close(self) -> None:
            self.closed = True

    stream = ObservedStream([b"1234", b"5678", b"9012", b"3456"])
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, request=request, stream=stream)
    )
    real_client = httpx.Client

    class ClientFactory:
        def __init__(self, *args, **kwargs) -> None:
            kwargs["transport"] = transport
            self._client = real_client(*args, **kwargs)

        def __enter__(self) -> httpx.Client:
            return self._client.__enter__()

        def __exit__(self, exc_type, exc, tb) -> None:
            self._client.__exit__(exc_type, exc, tb)

    with patch("scraplet_dsl.http.httpx.Client", ClientFactory):
        with pytest.raises(httpx.HTTPError, match="response too large"):
            HttpxFetcher(allow_domains=("example.com",), max_bytes=8).fetch(
                "https://example.com/too-big"
            )

    assert stream.yielded == 3
    assert stream.closed is True


def test_httpx_fetcher_rejects_non_utf8_body() -> None:
    """Bodies that fail UTF-8 decoding raise an HTTPError rather than crash."""
    response = MagicMock(spec=httpx.Response)
    response.status_code = 200
    response.url = "https://example.com/binary"
    response.headers = {}
    # 0xff is not a valid UTF-8 start byte.
    response.iter_bytes = MagicMock(return_value=iter([b"\xff\xfe\xfd"]))
    response.next_request = None

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = response
        with pytest.raises(httpx.HTTPError, match="not valid UTF-8"):
            HttpxFetcher(allow_domains=("example.com",)).fetch("https://example.com/binary")


@pytest.mark.parametrize(
    ("status", "body", "url"),
    [
        (404, b"<h1>Not Found</h1>", "https://example.com/missing"),
        (500, b"server error", "https://example.com/oops"),
    ],
)
def test_httpx_fetcher_returns_error_status_response_without_raising(
    status: int,
    body: bytes,
    url: str,
    make_response,
) -> None:
    """HTTP error status codes are data so adapter logic can branch on status."""
    response = make_response(status=status, body=body, url=url)

    with patch("httpx.Client") as mock_client_class:
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_client.send.return_value = response
        result = HttpxFetcher(allow_domains=("example.com",)).fetch(url)

    assert result.status == status
    assert result.body == body.decode()
    assert result.final_url == url
