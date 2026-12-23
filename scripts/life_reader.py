"""Read a public HTTPS article in a disposable reader. No browser account, cookies or forms."""
import html
from html.parser import HTMLParser
import http.client
import ipaddress
import re
import socket
import ssl
from urllib.parse import urljoin, urlsplit, urlunsplit, quote, unquote

from life_state import LifeError, need, site, safe_label

MAX_BODY = 1800000
# Some local DNS proxies map public hosts to benchmark addresses. Only these exact
# published origins may use that mapping. Private LAN ranges and loopback stay blocked.
PROXY_RANGE = ipaddress.ip_network("198.18.0.0/15")
READING_SITES = ("www.python.org", "www.w3.org", "developer.mozilla.org",
                 "zh.wikipedia.org", "en.wikipedia.org", "www.nasa.gov",
                 "www.metmuseum.org", "www.dpm.org.cn", "www.gutenberg.org",
                 "www.bing.com", "api.crossref.org", "api.openalex.org", "arxiv.org",
                 "docs.python.org", "pandas.pydata.org", "scikit-learn.org", "numpy.org",
                 "matplotlib.org", "docs.scipy.org", "learn.microsoft.com", "doi.org")
NATIVE = ("bilibili.com", "b23.tv", "biligame.com", "qq.com", "biliapi.net", "biliapi.com")
NO_ACTION = re.compile(r"(?i)(?:^|[/_.-])(?:auth|oauth|login|signin|signout|logout|register|callback|pay|"
                       r"unsubscribe|delete|approve|settings|account|verify|download|token|order|confirm|password)(?:$|[/_.-])")


def public_url(url):
    host = site(url).split(":", 1)[1]
    need(not any(host == x or host.endswith("." + x) for x in NATIVE), "native_channel_required")
    parts = urlsplit(url)
    # Avoid submitting raw query strings, playback tickets and profile URLs to other origins.
    path = unquote(parts.path or "/")
    need(not parts.query and not re.search(r"[\x00-\x1f\\?\x7f]|(?:^|/)\.{1,2}(?:$|/)", path)
         and not NO_ACTION.search(path) and not path.startswith("//"), "article_path_required")
    return urlunsplit(("https", host, quote(path, safe="/-._~():"), "", ""))


def public_addresses(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    need(addresses, "unresolved_site")
    for _, _, _, _, endpoint in addresses:
        address = ipaddress.ip_address(endpoint[0])
        if host in READING_SITES and address in PROXY_RANGE:
            continue
        need(address.is_global and not address.is_multicast and not address.is_reserved and
             not getattr(address, "ipv4_mapped", None) and not getattr(address, "sixtofour", None)
             and not getattr(address, "teredo", None), "non_public_address")
    return sorted(addresses, key=lambda row: row[0] != socket.AF_INET)


def _fetch_once(url, check, *, accept=("text/html",)):
    parsed = urlsplit(url)
    # Connect only to one of the addresses just checked. TLS still verifies the exact hostname.
    family, kind, proto, _, address = public_addresses(parsed.hostname)[0]
    connection = http.client.HTTPSConnection(parsed.hostname, timeout=5)
    try:
        with socket.socket(family, kind, proto) as sock:
            sock.settimeout(5)
            check()
            sock.connect(address)
            connection.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parsed.hostname)
            check()
            path = urlunsplit(("", "", parsed.path, parsed.query, ""))
            connection.request("GET", path, headers={"Accept":", ".join(accept), "Accept-Encoding":"identity",
                                                          "User-Agent":"DSH-Lanya-Reader/1.0"})
            with connection.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    return response.getheader("Location") or "", None
                need(response.status == 200 and response.headers.get_content_type() in accept and
                     response.getheader("Content-Encoding", "identity") == "identity" and
                     not response.getheader("Content-Disposition"), "article_unavailable")
                raw = response.read(MAX_BODY + 1)
                need(len(raw) <= MAX_BODY, "article_too_large")
                encoding = (response.headers.get_content_charset() or "utf-8").lower()
                need(encoding in ("utf-8", "utf8", "gbk", "gb2312", "gb18030", "iso-8859-1"), "article_encoding")
                return None, raw.decode(encoding, "replace")
    finally:
        connection.close()


def fetch(url, check, *, transport=_fetch_once):
    try:
        url = public_url(url)
        for _ in range(4):
            check()
            location, body = transport(url, check)
            if location is None:
                return url, body
            need(location, "invalid_redirect")
            next_url = public_url(urljoin(url, location))
            need(site(next_url) == site(url), "different_site_redirect")
            url = next_url
        raise LifeError("redirect_limit")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise LifeError("site_unreachable") from exc


class Article(HTMLParser):
    """Build an inert, bounded page. External strings remain text, never commands."""
    skip_tags = frozenset(("script","style","iframe","noscript","button","form","svg","template","canvas",
                           "textarea","audio","video","object","footer"))
    blocks = frozenset(("p","li","h1","h2","h3","h4","pre","br","div","article","section","main","tr"))

    def __init__(self, url, body):
        super().__init__(convert_charrefs=True)
        self.url, self.title = url, ""
        self.chunks, self.links = [], []
        self.skip, self.in_title, self.href = [], False, ""
        self.length = 0
        self.feed(body)
        self.close()
        self.title = safe_label(self.title, 88) or site(url)[4:]
        sections = [" ".join(x.split()) for x in "".join(self.chunks).split("\n") if x.strip()]
        need(sections, "article_unreadable")
        self.body = "\n".join(sections)[:18000]

    def handle_starttag(self, tag, attrs):
        if tag in self.skip_tags:
            self.skip.append(tag)
        elif not self.skip:
            if tag in self.blocks:
                self.chunks.append("\n")
            if tag == "title":
                self.in_title = True
            if tag == "a":
                self.href = dict(attrs).get("href") or ""

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip[-1] == tag:
                self.skip.pop()
        elif tag == "title":
            self.in_title = False
        elif tag == "a":
            self.href = ""
        elif tag in self.blocks:
            self.chunks.append("\n")

    def handle_data(self, value):
        if self.skip or not value.strip():
            return
        if self.in_title:
            self.title += value[:120]
            return
        if self.length < 24000:
            self.chunks.append(value[:4000] + " ")
            self.length += len(value)
        if self.href and not self.href.startswith("#") and len(self.links) < 20:
            try:
                link = public_url(urljoin(self.url, self.href))
            except (ValueError, LifeError):
                return
            label = safe_label(value, 46)
            if label and link != self.url and link not in [x["url"] for x in self.links]:
                self.links.append(dict(label=label, url=link, site=site(link)[4:]))

    def document(self):
        sections = "".join("<p>" + html.escape(x) + "</p>" for x in self.body.splitlines()[:300])
        return """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<style>body{background:#f7f6f2;color:#222b38;font:20px/1.64 system-ui,sans-serif;
margin:42px auto;max-width:84%;overflow-wrap:anywhere}small{color:#106653;letter-spacing:.07em}
h1{font-size:30px;line-height:1.32;letter-spacing:-.025em}p{margin:0 0 12px}</style>
<small>""" + html.escape(site(self.url)[4:]) + "</small><h1>" + html.escape(self.title) + "</h1>" + sections + "</html>"
