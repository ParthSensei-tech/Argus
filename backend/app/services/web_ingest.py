"""Safe URL ingestion: SSRF-guarded fetch plus stdlib HTML -> text extraction.

Every outbound fetch re-validates the resolved address (including redirect hops)
so the server can never be tricked into reaching internal networks.
"""
import ipaddress
import re
import socket
import time
from urllib.parse import urljoin, urlparse

import httpx

from app.core.config import get_settings

settings = get_settings()

BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".lan", ".localhost")


class UrlIngestError(Exception):
    pass


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return _is_public_ip(str(ip.ipv4_mapped))
    if ip.version == 6 and (ip.is_site_local or getattr(ip, "is_unicast_link_local", False)):
        return False
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified)


def validate_public_url(url: str) -> str:
    """Return a normalised URL, or raise if scheme/host/port is invalid or the host
    resolves to any non-public address (loopback, RFC1918, link-local, cloud metadata...)."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UrlIngestError("Only http and https URLs are supported")
    host = parsed.hostname
    if not host:
        raise UrlIngestError("URL has no hostname")
    if parsed.username or parsed.password:
        raise UrlIngestError("URL credentials are not allowed")
    if host.lower() == "localhost" or host.lower().endswith(BLOCKED_HOST_SUFFIXES):
        raise UrlIngestError("Internal hostnames are not allowed")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        raise UrlIngestError("Invalid port")
    if port < 1 or port > 65535:
        raise UrlIngestError("Invalid port")
    # Literal IPs are checked directly; names are resolved and every answer must be public.
    try:
        literal = ipaddress.ip_address(host)
        addrs = {str(literal)}
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            raise UrlIngestError(f"DNS resolution failed for {host}")
        addrs = {info[4][0] for info in infos}
    if not addrs:
        raise UrlIngestError(f"DNS resolution returned no addresses for {host}")
    for addr in addrs:
        if not _is_public_ip(addr):
            raise UrlIngestError("URL resolves to a private or reserved address (SSRF blocked)")
    return parsed.geturl()


def fetch_url_bytes(url: str) -> tuple[str, bytes, str]:
    """Fetch url following redirects manually (each hop re-validated).
    Returns (final_url, body, content_type); capped at MAX_URL_BYTES.

    The per-socket read timeout is not the bound that matters: a page that answers 200 after
    answering two redirects can still take three timeouts, and the request that waits for it dies
    at the platform's own limit with nothing to show the reviewer. So the whole walk shares
    URL_FETCH_TOTAL_SECONDS, and running out says so in the same terms the UI can repeat."""
    deadline = time.monotonic() + settings.URL_FETCH_TOTAL_SECONDS
    client = httpx.Client(timeout=settings.URL_FETCH_TIMEOUT_S, follow_redirects=False)
    current = validate_public_url(url)
    try:
        for _ in range(settings.MAX_URL_REDIRECTS + 1):
            if time.monotonic() >= deadline:
                raise UrlIngestError(
                    f"the page did not finish responding within {settings.URL_FETCH_TOTAL_SECONDS} seconds")
            try:
                with client.stream("GET", current, headers={"User-Agent": "ArgusBot/1.0 (brand-governance ingest)"}) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location", "")
                        if not location:
                            raise UrlIngestError("Redirect without location")
                        current = validate_public_url(urljoin(current, location))
                        continue
                    if resp.status_code != 200:
                        raise UrlIngestError(f"URL returned HTTP {resp.status_code}")
                    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                    if ctype not in ("text/html", "application/xhtml+xml", "text/plain"):
                        raise UrlIngestError(f"Unsupported content type: {ctype or 'unknown'}")
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        # A read timeout only catches a page that stops answering. A site that
                        # trickles one chunk a minute answers forever and never trips one, so the
                        # whole budget is checked between chunks too.
                        if time.monotonic() >= deadline:
                            raise UrlIngestError(
                                f"the page did not finish responding within "
                                f"{settings.URL_FETCH_TOTAL_SECONDS} seconds")
                        total += len(chunk)
                        if total > settings.MAX_URL_BYTES:
                            raise UrlIngestError(f"Page exceeds {settings.MAX_URL_BYTES} bytes")
                        chunks.append(chunk)
                    return current, b"".join(chunks), ctype
            except httpx.HTTPError as exc:
                raise UrlIngestError(f"Fetch failed: {exc}")
        raise UrlIngestError("Too many redirects")
    finally:
        client.close()


class _TextExtractor:
    """stdlib HTMLParser-based main-text extraction; scripts/styles are never treated as content."""

    SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "canvas"}
    BREAK_TAGS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
                  "section", "article", "header", "footer", "tr", "table", "blockquote",
                  "pre", "figcaption", "main", "aside", "nav"}

    def __init__(self):
        self.parts: list[str] = []
        self.title = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BREAK_TAGS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BREAK_TAGS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
            return
        self.parts.append(data)


def html_to_text(markup: str) -> str:
    from html.parser import HTMLParser

    class Parser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.ex = _TextExtractor()

        def handle_starttag(self, tag, attrs):
            self.ex.handle_starttag(tag, attrs)

        def handle_endtag(self, tag):
            self.ex.handle_endtag(tag)

        def handle_data(self, data):
            self.ex.handle_data(data)

    p = Parser()
    p.feed(markup)
    text = "".join(p.ex.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n *(?:\n *)+", "\n\n", text)
    return text.strip()


def html_title(markup: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", markup, re.S | re.I)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def extract_page(url: str) -> dict:
    """Fetch and extract a public web page. Returns title/text/final_url metadata."""
    final_url, body, ctype = fetch_url_bytes(url)
    markup = body.decode("utf-8", errors="replace")
    if ctype == "text/plain":
        text, title = markup.strip(), ""
    else:
        text = html_to_text(markup)
        title = html_title(markup)
    return {"url": final_url, "title": title or final_url, "text": text[:200000], "content_type": ctype}
