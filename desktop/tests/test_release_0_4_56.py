"""0.4.56 — Megasoft: «Ο πάροχος ζητά σύνδεση» ήταν το WAF της Azure.

Το invoicelink.megasoft.gr (πίσω από Azure Front Door) απαντά 403 «Forbidden by
Azure Front Door WAF policy» σε όποιον δηλώνει «python-requests» ως User-Agent.
Το 403 το διαβάζαμε ως «ζητά σύνδεση». Με User-Agent browser το «/pdf» δίνει
κανονικό PDF (ζωντανά: 89.028 B, application/pdf, 1,2″) — χωρίς σύνδεση και
χωρίς browser. Ο stealth Chrome το περνά κι αυτός (74 KB σε 7,7″), αλλά η άμεση
λήψη φέρνει το πρωτότυπο PDF του παρόχου, πιο γρήγορα.
"""

from __future__ import annotations

import pytest

from timologio.download.provider import (
    PDF_MAGIC,
    ProviderAuthRequired,
    ProviderDownloader,
    pdf_url,
)

URL = ("https://invoicelink.megasoft.gr/invoiceinspect/qr?QrCode="
       "NkIzNDI0NkQ4RTg4QTNFQjU3QUM2MDg3RUZGQzI0MTdDOTFCQzAzRi04MDA4NDI5MzYtSXU2d3cxazRGTFlKZXlHcjBhT3lwdz09")


class _Resp:
    def __init__(self, status, content=b"", headers=None):
        self.status_code = status
        self.content = content
        self.headers = headers or {}


class _WafSession:
    """Σαν το Azure Front Door: 403 χωρίς UA browser, PDF με UA browser."""

    def __init__(self, headers):
        self.headers = headers
        self.seen: list[str] = []

    def get(self, url, **_kw):
        self.seen.append(url)
        if "Mozilla/" not in self.headers.get("User-Agent", ""):
            return _Resp(403, b'{"errors":[{"code": 9000,"message": "Forbidden by Azure Front Door WAF policy"}]}')
        return _Resp(200, PDF_MAGIC + b"-1.4 test", {"Content-Type": "application/pdf"})


@pytest.fixture
def settings():
    return type("S", (), {"provider_timeout": 5.0})()


def test_the_downloader_speaks_like_a_browser(settings):
    d = ProviderDownloader(settings)
    ua = d._session.headers["User-Agent"]
    assert ua.startswith("Mozilla/5.0") and "python-requests" not in ua
    assert d._session.headers["Accept"] == "application/pdf,*/*"
    d.close()


def test_megasoft_pdf_comes_through_the_waf(settings, monkeypatch):
    d = ProviderDownloader(settings)
    fake = _WafSession(d._session.headers)
    monkeypatch.setattr(d, "_session", fake)
    result = d.fetch_pdf(URL)
    assert result.payload.startswith(PDF_MAGIC)
    assert fake.seen == [pdf_url(URL)] and fake.seen[0].endswith("/pdf")


def test_without_the_browser_ua_it_would_still_look_like_a_login(settings, monkeypatch):
    d = ProviderDownloader(settings)
    fake = _WafSession({"User-Agent": "python-requests/2.32"})
    monkeypatch.setattr(d, "_session", fake)
    with pytest.raises(ProviderAuthRequired):
        d.fetch_pdf(URL)
