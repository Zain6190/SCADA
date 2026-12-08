"""IRSA downloader retry policy: 4xx is final, 5xx/network is retried."""
from datetime import date

import httpx
import pytest
from tenacity import wait_none

from infrastructure.ingestion import irsa_downloader as dl


def _response(status: int, url: str = "http://pakirsa.gov.pk/Doc/Data01-01-2026.pdf") -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("GET", url), content=b"x")


class _FakeClient:
    def __init__(self, statuses, calls):
        self._statuses = statuses
        self._calls = calls

    def get(self, url):
        self._calls.append(url)
        return _response(self._statuses[min(len(self._calls) - 1, len(self._statuses) - 1)], url)

    def close(self):
        pass


@pytest.fixture
def fast_retry(monkeypatch):
    """Keep the production retry policy but drop the minute-long back-off."""
    fast = dl._download_with_retry.retry_with(wait=wait_none())
    monkeypatch.setattr(dl, "_download_with_retry", fast)


def _patch_client(monkeypatch, statuses):
    calls: list[str] = []
    monkeypatch.setattr(dl.httpx, "Client", lambda **kw: _FakeClient(statuses, calls))
    return calls


def test_404_is_not_retried_and_maps_to_not_published(monkeypatch, fast_retry):
    calls = _patch_client(monkeypatch, [404])
    with pytest.raises(FileNotFoundError, match="not found"):
        dl.download_irsa_pdf(date(2026, 1, 1), archive=False)
    assert len(calls) == 1


def test_5xx_is_retried_then_reraised_as_http_error(monkeypatch, fast_retry):
    calls = _patch_client(monkeypatch, [503])
    with pytest.raises(httpx.HTTPStatusError):
        dl.download_irsa_pdf(date(2026, 1, 1), archive=False)
    assert len(calls) == 3


def test_transient_classifier():
    assert dl._is_transient(httpx.ConnectError("boom"))
    assert dl._is_transient(httpx.HTTPStatusError("x", request=_response(502).request, response=_response(502)))
    assert not dl._is_transient(httpx.HTTPStatusError("x", request=_response(404).request, response=_response(404)))
    assert not dl._is_transient(ValueError("nope"))
