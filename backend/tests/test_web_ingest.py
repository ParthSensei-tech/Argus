import pytest

import app.services.extraction as ex
import app.services.web_ingest as wi


@pytest.fixture
def fake_dns(monkeypatch):
    table = {
        "good.example": [("93", 184, 216, 34)],
        "multi.example": [("93", 184, 216, 34)],
        "bad.example": [("10", 0, 0, 5)],  # one private answer among public ones
    }

    def getaddrinfo(host, port, proto=0, **kw):
        if host in table:
            addrs = table[host]
            if host == "multi.example":
                addrs = addrs + [("104", 16, 0, 1)]
            return [(2, 1, proto, "", (f"{a[0]}.{a[1]}.{a[2]}.{a[3]}", port)) for a in addrs]
        raise __import__("socket").gaierror("unknown host")

    monkeypatch.setattr(wi.socket, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "http://127.0.0.1/admin",
    "http://localhost:8000/x",
    "http://169.254.169.254/latest/meta-data/",  # cloud metadata
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "http://172.16.0.1/",
    "http://[::1]/",
    "http://server.internal/x",
    "http://user:pass@good.example/page",
])
def test_ssrf_rejections(url):
    with pytest.raises(wi.UrlIngestError):
        wi.validate_public_url(url)


def test_public_urls_accepted(fake_dns):
    assert wi.validate_public_url("https://good.example/page")
    assert wi.validate_public_url("http://multi.example")
    with pytest.raises(wi.UrlIngestError, match="private or reserved"):
        wi.validate_public_url("http://bad.example/")
    with pytest.raises(wi.UrlIngestError, match="DNS"):
        wi.validate_public_url("http://nope.invalid/")


class FakeResp:
    def __init__(self, status, headers, body=b""):
        self.status_code = status
        self.headers = headers
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        yield self._body


def make_client(responses):
    class FakeClient:
        def __init__(self, **kw):
            self.calls = []

        def stream(self, method, url, headers=None):
            self.calls.append(url)
            return responses[url]

        def close(self):
            pass

    return FakeClient


def test_fetch_accepts_html_and_strips(monkeypatch, fake_dns):
    page = (b"<html><head><title>Acme Guidelines</title><style>.x{color:red}</style></head>"
            b"<body><script>fetch('http://169.254.169.254')</script>"
            b"<h1>Brand Voice</h1><p>We say \"guaranteed\" never.</p><div>Second rule.</div></body></html>")
    monkeypatch.setattr(wi.httpx, "Client", make_client({
        "https://good.example/page": FakeResp(200, {"content-type": "text/html; charset=utf-8"}, page),
    }))
    final_url, body, ctype = wi.fetch_url_bytes("https://good.example/page")
    assert ctype == "text/html"
    text = wi.html_to_text(body.decode())
    assert "Brand Voice" in text and "guaranteed" in text and "Second rule" in text
    assert "color:red" not in text and "fetch(" not in text  # script/style never become content
    assert wi.html_title(body.decode()) == "Acme Guidelines"


def test_redirect_to_internal_is_blocked(monkeypatch, fake_dns):
    monkeypatch.setattr(wi.httpx, "Client", make_client({
        "https://good.example/redirect": FakeResp(302, {"location": "http://127.0.0.1/secret"}),
    }))
    with pytest.raises(wi.UrlIngestError, match="private or reserved"):
        wi.fetch_url_bytes("https://good.example/redirect")


def test_non_html_content_and_oversize_rejected(monkeypatch, fake_dns):
    monkeypatch.setattr(wi.httpx, "Client", make_client({
        "https://good.example/binary": FakeResp(200, {"content-type": "application/octet-stream"}, b"\x00"),
        "https://good.example/big": FakeResp(200, {"content-type": "text/html"}, b"x" * (wi.settings.MAX_URL_BYTES + 1)),
        "https://good.example/missing": FakeResp(404, {}),
    }))
    with pytest.raises(wi.UrlIngestError, match="content type"):
        wi.fetch_url_bytes("https://good.example/binary")
    with pytest.raises(wi.UrlIngestError, match="exceeds"):
        wi.fetch_url_bytes("https://good.example/big")
    with pytest.raises(wi.UrlIngestError, match="HTTP 404"):
        wi.fetch_url_bytes("https://good.example/missing")


def test_extract_content_routes_html():
    html = "<html><body><p>Our founded year is 2016.</p><p>Never use the word cheap.</p></body></html>"
    result = ex.extract_content("DOCUMENT", "org1", None, file_data=html.encode(),
                                mime="text/html", filename="webpage-good.example.html")
    assert result.extraction_status == "COMPLETE"
    assert result.metadata["format"] == "html"
    assert len(result.blocks) == 2
    b = result.blocks[0]
    assert result.full_text[b.location.char_start:b.location.char_end] == b.text
