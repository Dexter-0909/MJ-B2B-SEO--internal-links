"""Bounded same-site discovery for public HTML and WordPress sitemaps."""

from __future__ import annotations

import gzip
import http.client
import io
import re
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

from link_html import PageHTML, robot_tokens

AGENT = "InternalLinkReview"
MAX_BYTES = 4 * 1024 * 1024
REDIRECT = {301, 302, 303, 307, 308}
ASSET = re.compile(r"\.(?:zip|xml|gz|pdf|jpe?g|png|gif|webp|avif|svg|ico|css|js|json|woff2?|mp[34]|xlsx?|docx?)$", re.I)
UTILITY = re.compile(r"/(?:wp-admin|wp-json|wp-content|wp-includes|wp-login\.php|wp-cron\.php|xmlrpc\.php|feed|"
                     r"cart|checkout|my-account|logout|search|thank-you)(?:/|$)", re.I)


def url(base: str, href: str) -> str:
    try:
        item = urlsplit(urljoin(base, href.strip()))
        if item.scheme not in {"http", "https"} or not item.hostname or item.username is not None or item.password:
            return ""
        if any(c.isspace() or ord(c) < 32 for c in item.netloc) or "\\" in item.netloc:
            return ""
        host = item.hostname.encode("idna").decode("ascii").lower()
        host = f"[{host}]" if ":" in host else host
        if item.port and item.port != (443 if item.scheme == "https" else 80):
            host += f":{item.port}"
        return urlunsplit((item.scheme, host, quote(item.path or "/", safe="/%:@!$&'()*+,;=-._~"),
                           quote(item.query, safe="=&/?%:@!$'()*+,;~-._"), ""))
    except (ValueError, UnicodeError):
        return ""


class Scope:
    def __init__(self, home: str) -> None:
        self.home = url("", home)
        if not self.home or urlsplit(self.home).query:
            raise ValueError("请提供实际站点首页的完整 HTTP(S) 地址")
        parts = urlsplit(self.home)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.prefix = parts.path.rstrip("/")

    def same_origin(self, absolute: str) -> bool:
        return bool(absolute) and absolute.startswith(self.origin + "/")

    def page(self, absolute: str) -> bool:
        if not self.within_site(absolute):
            return False
        parts = urlsplit(absolute)
        if UTILITY.search(parts.path) or ASSET.search(parts.path):
            return False
        if not parts.query:
            return True
        # Pretty URLs and native public ID permalinks. Facets, actions and tracking URLs are outside discovery.
        return bool(re.fullmatch(r"(?:p|page_id)=\d+", parts.query))

    def within_site(self, absolute: str) -> bool:
        path = urlsplit(absolute).path
        return self.same_origin(absolute) and (not self.prefix or path == self.prefix or path.startswith(self.prefix + "/"))


@dataclass
class Reply:
    status: int = 0
    body: bytes = b""
    mime: str = ""
    charset: str = "utf-8"
    location: str = ""
    robots: str = ""
    canonical_headers: list[str] = field(default_factory=list)
    error: str = ""


class RobotsAccess:
    def __init__(self, lines: list[str]) -> None:
        groups: list[tuple[list[str], list[tuple[str, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[str, str]] = []
        self.sitemaps: list[str] = []
        for line in lines:
            key, sep, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not sep:
                continue
            if key == "sitemap" and value:
                self.sitemaps.append(value)
            elif key == "user-agent":
                if rules:
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
            elif agents and key in {"allow", "disallow", "crawl-delay"}:
                rules.append((key, value))
        groups.append((agents, rules))
        ranked = [(max((len(a) if a != "*" else 0 for a in aa if a and (a == "*" or a in AGENT.lower())), default=-1), rr)
                  for aa, rr in groups]
        priority = max(rank for rank, _ in ranked)
        self.patterns: list[tuple[int, bool, re.Pattern[str]]] = []
        self.delay = 0.0
        for rank, entries in ranked:
            if rank != priority or rank < 0:
                continue
            for key, value in entries:
                if key == "crawl-delay":
                    if re.fullmatch(r"\d+(?:\.\d+)?", value):
                        self.delay = max(self.delay, float(value))
                elif value:
                    rule = quote(value, safe="/%:?&=+,$@!()*'-._~")
                    end = "$" if rule.endswith("$") else ""
                    body = rule[:-1] if end else rule
                    pattern = ".*".join(re.escape(part) for part in body.split("*"))
                    self.patterns.append((len(body.replace("*", "")), key == "allow", re.compile("^" + pattern + end)))

    def allows(self, address: str) -> bool:
        parsed = urlsplit(address)
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        return max(((length, allow) for length, allow, pattern in self.patterns if pattern.search(path)),
                   default=(0, True))[1]


def header_robots(lines: list[str]) -> str:
    relevant = []
    for line in lines:
        applies = True
        for part in line.lower().split(","):
            token = part.strip()
            if ":" in token:
                prefix, rest = token.split(":", 1)
                if prefix not in {"unavailable_after", "max-image-preview", "max-video-preview", "max-snippet"}:
                    applies, token = prefix.strip() in {"googlebot", "*"}, rest.strip()
            if applies:
                relevant.append(token)
    return ",".join(relevant)


class Reader:
    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.rules = RobotsAccess([])
        self.delay = 0.0
        self.last = 0.0
        self.notes: list[str] = []
        self.sitemaps: list[str] = []
        robots = self.resource(scope.origin + "/robots.txt", check_rules=False)
        if robots.status == 200 and not robots.error and robots.mime != "text/html":
            lines = robots.body.decode("utf-8-sig", errors="replace").splitlines()
            self.rules = RobotsAccess(lines)
            self.sitemaps = self.rules.sitemaps
            self.delay = self.rules.delay
        elif robots.status not in {404, 410}:
            raise ValueError(f"未能读取 robots.txt（{robots.error or robots.status}），请核对首页或提供可访问的预览")

    def fetch(self, address: str) -> Reply:
        parsed = urlsplit(address)
        connection = (http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection)(
            parsed.netloc, timeout=9)
        try:
            elapsed = time.monotonic() - self.last
            if elapsed < self.delay:
                time.sleep(self.delay - elapsed)
            self.last = time.monotonic()
            connection.request("GET", parsed.path + ("?" + parsed.query if parsed.query else ""),
                               headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
            res = connection.getresponse()
            canon_headers = [href for value in res.headers.get_all("Link", [])
                             for href in re.findall(r'<([^<>]+)>\s*;\s*rel\s*=\s*"?canonical\b', value, re.I)]
            reply = Reply(status=res.status, mime=res.headers.get_content_type(), charset=res.headers.get_content_charset()
                          or "utf-8", location=res.getheader("Location") or "",
                          robots=header_robots(res.headers.get_all("X-Robots-Tag", [])), canonical_headers=canon_headers)
            if res.status == 200:
                reply.body = res.read(MAX_BYTES + 1)
                if len(reply.body) > MAX_BYTES:
                    reply.error = "response-too-large"
                    reply.body = b""
            return reply
        except (OSError, ValueError, http.client.HTTPException) as exc:
            return Reply(error=type(exc).__name__)
        finally:
            connection.close()

    def resource(self, address: str, *, check_rules: bool = True) -> Reply:
        visited: set[str] = set()
        while self.scope.same_origin(address) and address not in visited and len(visited) < 6:
            visited.add(address)
            if check_rules and not self.rules.allows(address):
                return Reply(error="robots-disallow")
            result = self.fetch(address)
            if result.status not in REDIRECT or not result.location:
                return result
            address = url(address, result.location)
        return Reply(error="redirect-outside-or-loop")

    def sitemap_pages(self) -> Iterator[str]:
        scope = self.scope
        seeds = self.sitemaps or [url(scope.home.rstrip("/") + "/", path)
                                 for path in ("wp-sitemap.xml", "sitemap_index.xml", "sitemap.xml")]
        queue = deque(url(scope.origin, s) for s in seeds)
        tried: set[str] = set()
        accepted = 0
        while queue and len(tried) < 32:
            address = queue.popleft()
            if address in tried or not scope.same_origin(address):
                continue
            tried.add(address)
            r = self.resource(address)
            if r.status != 200 or r.error:
                if self.sitemaps or accepted:
                    self.notes.append(f"Sitemap 未读到 {urlsplit(address).path}（{r.error or r.status}）")
                continue
            try:
                data = r.body
                if data.startswith(b"\x1f\x8b"):
                    with gzip.GzipFile(fileobj=io.BytesIO(data)) as gzip_file:
                        data = gzip_file.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES or b"<!DOCTYPE" in data.upper():
                    raise ValueError("XML size/doctype")
                root = ElementTree.fromstring(data)
                kind = root.tag.rsplit("}", 1)[-1]
                if kind not in {"sitemapindex", "urlset"}:
                    raise ValueError("XML root")
                accepted += 1
                for child in root:
                    loc = child.find("{*}loc")
                    if loc is None or not loc.text:
                        continue
                    dest = url(address, loc.text)
                    if kind == "sitemapindex" and scope.same_origin(dest):
                        queue.append(dest)
                    elif kind == "urlset" and scope.page(dest):
                        yield dest
            except (OSError, EOFError, ElementTree.ParseError, ValueError):
                self.notes.append(f"Sitemap 格式无法解析 {urlsplit(address).path}")
        if queue:
            self.notes.append("Sitemap 文件数达到本轮上限 32")
        if not accepted:
            self.notes.append("未读到有效 Sitemap，发现范围取决于页面链接与给定清单")


@dataclass
class Edge:
    dest: str
    zone: str
    text: str
    paragraph: int | None
    follow: bool
    tracking_variant: bool = False


@dataclass
class Page:
    address: str
    status: int = 0
    problem: str = ""
    redirect: str = ""
    canonicals: set[str] = field(default_factory=set)
    noindex: bool = False
    nofollow: bool = False
    dom: PageHTML | None = None
    links: list[Edge] = field(default_factory=list)

    def eligible(self, preview: bool) -> bool:
        return self.dom is not None and not self.problem and (not self.noindex or preview)


def clean_link(address: str) -> tuple[str, bool]:
    if not address or not urlsplit(address).query:
        return address, False
    parts = urlsplit(address)
    params = parse_qsl(parts.query, keep_blank_values=True)
    retained = [(k, v) for k, v in params if not k.lower().startswith("utm_")
                and k.lower() not in {"gclid", "dclid", "fbclid", "msclkid", "gbraid", "wbraid"}]
    if len(retained) == len(params):
        return address, False
    return parts._replace(query=urlencode(retained)).geturl(), True


def read_page(reader: Reader, address: str) -> Page:
    if not reader.scope.page(address) or not reader.rules.allows(address):
        return Page(address, problem="out-of-scope-or-robots")
    return parse_reply(reader.scope, address, reader.fetch(address))


def parse_reply(scope: Scope, address: str, r: Reply) -> Page:
    page = Page(address, status=r.status)
    if r.status in REDIRECT:
        page.redirect = url(address, r.location) if r.location else ""
    if r.error or r.status != 200 or r.mime not in {"text/html", "application/xhtml+xml"}:
        page.problem = r.error or ("not-html" if r.status == 200 else f"HTTP-{r.status}")
        return page
    try:
        dom = PageHTML(r.body.decode(r.charset, errors="replace"))
    except LookupError:
        page.problem = "unknown-charset"
        return page
    page.dom = dom
    base = url(address, dom.base) if dom.base else address
    page.canonicals = {url(base, c) for c in dom.canonicals} | {url(address, c) for c in r.canonical_headers}
    if page.canonicals and page.canonicals != {address}:
        page.problem = "canonical-other-or-conflicting"
    directives = dom.robots | robot_tokens(r.robots)
    page.noindex = bool(directives & {"noindex", "none"})
    page.nofollow = bool(directives & {"nofollow", "none"})
    for link in dom.anchors:
        if link.href.startswith("#"):
            continue
        dest, tracking = clean_link(url(base, link.href))
        if dest != address and scope.page(dest):
            page.links.append(Edge(dest, link.zone, link.text, link.paragraph, link.follow, tracking))
    return page


def crawl(reader: Reader, seeds: list[str], limit: int, preview: bool) -> tuple[dict[str, Page], set[str]]:
    front = deque(dict.fromkeys([reader.scope.home, *seeds]))
    known = set(front)
    sitemap: deque[str] = deque()
    for dest in reader.sitemap_pages():
        if dest not in known:
            known.add(dest)
            sitemap.append(dest)
    pages: dict[str, Page] = {}
    initial = len(front)
    while (front or sitemap) and len(pages) < limit:
        if front and (not sitemap or len(pages) < initial or len(pages) % 2 == 0):
            address = front.popleft()
        else:
            address = sitemap.popleft()
        if address in pages:
            continue
        page = read_page(reader, address)
        pages[address] = page
        dests = [edge.dest for edge in page.links if edge.follow and (preview or not page.nofollow)]
        if page.redirect and reader.scope.page(page.redirect):
            dests.insert(0, page.redirect)
        for dest in dests:
            if dest not in known:
                known.add(dest)
                front.append(dest)
    return pages, known - pages.keys()
