"""Extract observable anchors and preserve source offsets for small editorial edits."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import escape, unescape
from html.parser import HTMLParser


def compact(value: str) -> str:
    return " ".join(value.split())


def phrase_pattern(phrase: str) -> re.Pattern[str]:
    # ASCII word boundaries avoid pump/pumpkin while allowing continuous CJK text.
    start = r"(?<![^\W_])" if re.match(r"[A-Za-z0-9]", phrase) else ""
    end = r"(?![^\W_])" if re.search(r"[A-Za-z0-9]$", phrase) else ""
    return re.compile(start + r"\s+".join(re.escape(s) for s in phrase.split()) + end, re.IGNORECASE)


@dataclass
class Paragraph:
    parts: list[str] = field(default_factory=list)
    runs: list[tuple[str, int]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return compact("".join(self.parts))


@dataclass
class Anchor:
    href: str
    zone: str
    paragraph: int | None
    follow: bool
    parts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return compact("".join(self.parts))


@dataclass
class Frame:
    tag: str
    zone: str
    hidden: bool = False
    literal: bool = False
    paragraph: int | None = None
    anchor: Anchor | None = None
    heading: bool = False
    title: bool = False


VOID = set("area base br col embed hr img input link meta param source track wbr".split())
HIDDEN = {"script", "style", "template", "noscript", "svg", "dialog", "form"}
LITERAL = {"code", "pre", "kbd", "textarea", "button", "label", "select"}
EXCLUDED_ZONES = {"navigation", "footer", "aside", "breadcrumb", "header", "listing"}
CLASS_ZONES = {
    "site-header": "header", "site-footer": "footer", "wp-block-navigation": "navigation",
    "main-navigation": "navigation", "sidebar": "aside", "wp-block-query": "listing",
    "wp-block-post-template": "listing", "products": "listing", "product-card": "listing",
    "card": "listing", "blog-card": "listing", "home-range-card": "listing", "home-application-card": "listing",
    "article-card": "listing", "article-grid": "listing", "product-grid": "listing",
    "article-related": "listing", "related-section": "listing",
    "entry-content": "content", "post-content": "content", "wp-block-post-content": "content",
}


def zone_for(tag: str, attrs: dict[str, str], parent: str) -> str:
    classes = attrs.get("class", "").lower().split()
    if "breadcrumb" in " ".join([*classes, attrs.get("aria-label", "").lower()]):
        return "breadcrumb"
    role = attrs.get("role", "").lower()
    if parent == "breadcrumb":
        return parent
    if tag == "nav" or role == "navigation" or "wp-block-navigation" in classes:
        return "navigation"
    if parent in EXCLUDED_ZONES:
        return parent
    if role in {"navigation", "banner", "contentinfo", "complementary"}:
        return {"banner": "header", "contentinfo": "footer", "complementary": "aside"}.get(role, role)
    if tag in {"header", "footer", "aside", "nav"}:
        return "navigation" if tag == "nav" else tag
    for token in classes:
        if token in CLASS_ZONES:
            return CLASS_ZONES[token]
    return "content" if tag in {"main", "article"} or role == "main" else parent


def robot_tokens(value: str) -> set[str]:
    return set(re.findall(r"[\w-]+", value.lower()))


class PageHTML(HTMLParser):
    def __init__(self, markup: str, *, fragment: bool = False) -> None:
        super().__init__(convert_charrefs=False)
        self.stack = [Frame("", "content" if fragment else "other")]
        self.paragraphs: list[Paragraph] = []
        self.root_text: list[tuple[str, int]] = []
        self.anchors: list[Anchor] = []
        self.headings: list[list[str]] = []
        self.title_parts: list[str] = []
        self.canonicals: list[str] = []
        self.base = ""
        self.lang = ""
        self.robots: set[str] = set()
        self.lines = [0, *(m.end() for m in re.finditer("\n", markup))]
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "p" and self.stack[-1].paragraph is not None:
            self.handle_endtag("p")
        parent = self.stack[-1]
        zone = zone_for(tag, a, parent.zone)
        hidden = (parent.hidden or tag in HIDDEN or "hidden" in a or a.get("aria-hidden", "").lower() == "true"
                  or bool(re.search(r"(display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style", ""), re.I)))
        frame = Frame(tag, zone, hidden, parent.literal or tag in LITERAL,
                      parent.paragraph, parent.anchor, parent.heading, parent.title or tag == "title")
        if not hidden:
            if tag == "html":
                self.lang = a.get("lang", "").strip().lower().replace("_", "-")
            if tag == "base" and not self.base:
                self.base = a.get("href", "")
            if tag == "link" and "canonical" in a.get("rel", "").lower().split() and a.get("href"):
                self.canonicals.append(a["href"])
            if tag == "meta" and a.get("name", "").lower() in {"robots", "googlebot"}:
                self.robots.update(robot_tokens(a.get("content", "")))
            if tag == "h1":
                self.headings.append([])
                frame.heading = True
            if tag == "p" and zone == "content" and not frame.literal:
                frame.paragraph = len(self.paragraphs)
                self.paragraphs.append(Paragraph())
            if tag == "a" and a.get("href", "").strip():
                frame.anchor = Anchor(a["href"].strip(), zone, frame.paragraph,
                                      "nofollow" not in a.get("rel", "").lower().split())
                self.anchors.append(frame.anchor)
            if tag == "img" and frame.anchor and a.get("alt"):
                frame.anchor.parts.append(a["alt"])
            if tag == "br" and frame.paragraph is not None:
                self.paragraphs[frame.paragraph].parts.append(" ")
        if tag not in VOID:
            self.stack.append(frame)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def collect(self, value: str, *, literal_source: bool) -> None:
        frame = self.stack[-1]
        if frame.hidden:
            return
        if frame.title:
            self.title_parts.append(value)
        if frame.heading:
            self.headings[-1].append(value)
        if frame.anchor:
            frame.anchor.parts.append(value)
        if frame.paragraph is not None:
            para = self.paragraphs[frame.paragraph]
            para.parts.append(value)
            if literal_source and not frame.anchor and not frame.literal and frame.zone == "content":
                line, column = self.getpos()
                para.runs.append((value, self.lines[line - 1] + column))

    def handle_data(self, data: str) -> None:
        if len(self.stack) == 1 and self.stack[0].zone == "content" and data.strip():
            line, column = self.getpos()
            self.root_text.append((data, self.lines[line - 1] + column))
        self.collect(data, literal_source=True)

    def handle_entityref(self, name: str) -> None:
        self.collect(unescape(f"&{name};"), literal_source=False)

    def handle_charref(self, name: str) -> None:
        self.collect(unescape(f"&#{name};"), literal_source=False)

    @property
    def heading(self) -> str:
        return next((compact("".join(h)) for h in self.headings if compact("".join(h))), "")


BLOCK_COMMENT = re.compile(r"<!--\s*(/?)wp:([\w-]+(?:/[\w-]+)?)(?=\s|/|-->)\s*(.*?)-->", re.S)


def check_block_owner(markup: str, offset: int) -> None:
    if not BLOCK_COMMENT.search(markup):
        return
    stack: list[tuple[str, str]] = []
    for comment in BLOCK_COMMENT.finditer(markup, 0, offset):
        closing, name, attributes = comment.groups()
        name = name.removeprefix("core/")
        if closing:
            if not stack or stack.pop()[0] != name:
                raise ValueError("区块边界不匹配，请在原编辑器定位")
        elif not attributes.rstrip().endswith("/"):
            stack.append((name, attributes))
    static_parents = {"group", "columns", "column", "cover", "media-text"}
    if (not stack or stack[-1][0] != "paragraph" or any(n not in static_parents for n, _ in stack[:-1])
            or any('"bindings"' in attrs or '"lock"' in attrs for _, attrs in stack)):
        raise ValueError("目标属于动态、受控或无法确认的区块，请用原编辑器定位")


def classic_paragraphs(markup: str, dom: PageHTML) -> list[Paragraph]:
    """Match complete, unwrapped Classic/ACF prose between headings or explicit paragraphs."""
    if BLOCK_COMMENT.search(markup) or re.search(r"\[/?[A-Za-z][\w-]*(?:\s[^\]]*)?/?\]", markup):
        return []
    result: list[Paragraph] = []
    close = ("</p>", *(f"</h{n}>" for n in range(1, 7)))
    opening = re.compile(r"<(?:h[1-6]|p)(?=[\s>])", re.I)
    for raw, start in dom.root_text:
        end = start + len(raw)
        if start and not markup[max(0, start - 5):start].lower().endswith(close):
            continue
        if end < len(markup) and not opening.match(markup, end):
            continue
        for block in re.finditer(r"\S(?:[^\n]|\n(?![ \t\r]*\n))*", raw):
            result.append(Paragraph([block.group()], [(block.group(), start + block.start())]))
    return result


def wrap_phrase(markup: str, context: str, anchor: str, target: str) -> str:
    """Edit one exact unlinked text run, retaining the originals of all other bytes."""
    if not anchor.strip() or not context.strip():
        raise ValueError("缺少锚文本或原段落")
    if "[" in context and re.search(r"\[/?[A-Za-z][\w-]*(?:\s[^\]]*)?/?\]", context):
        raise ValueError("段落含短代码，请在原编辑器定位")
    dom = PageHTML(markup, fragment=True)
    candidates = [p for p in [*dom.paragraphs, *classic_paragraphs(markup, dom)] if p.text == context]
    if len(candidates) != 1:
        raise ValueError("原字段中未找到唯一的相同段落，请重新读取字段或在编辑器定位")
    pattern = phrase_pattern(anchor)
    spans = [(offset + m.start(), offset + m.end()) for run, offset in candidates[0].runs
             for m in pattern.finditer(run) if compact(m.group()) == anchor]
    if len(spans) != 1:
        raise ValueError("原段落中的可编辑锚文本不唯一，或已经加链，请重新盘点")
    start, end = spans[0]
    check_block_owner(markup, start)
    raw = markup[start:end]
    if compact(raw) != anchor:
        raise ValueError("原字符位置发生变化")
    return markup[:start] + '<a href="' + escape(target, quote=True) + '">' + raw + "</a>" + markup[end:]
