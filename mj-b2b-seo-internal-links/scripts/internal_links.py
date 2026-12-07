"""Plan contextual internal links, prepare an exact edit and verify rendered evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import cast
from urllib.parse import parse_qsl, urlsplit

from link_html import PageHTML, compact, phrase_pattern, wrap_phrase
from link_history import compare, cycle_summary, decisions, document, new_review_allowed, owner_catalog, summary_map
from site_scan import MAX_BYTES, Page, Reader, Reply, Scope, clean_link, crawl, header_robots, parse_reply, read_page, url

GENERIC = {"home", "products", "product", "solutions", "services", "resources", "blog", "news", "learn more",
           "read more", "click here", "about us", "contact us", "contact", "categories", "首页", "产品", "了解更多", "联系我们"}
STOP = {"the", "and", "for", "with", "from", "guide", "your", "our", "how", "what", "when", "which", "need",
        "manufacturer", "manufacturers", "supplier", "suppliers", "products", "services", "custom", "china", "choosing"}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def display(value: str) -> str:
    return re.sub(r"([\\\[\]*_\x60])", r"\\\1", escape(compact(value), quote=False))


def tokens(value: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", value.lower())) - STOP


def usable(phrase: str) -> bool:
    return (2 <= len(phrase) <= 105 and phrase.casefold() not in GENERIC and any(c.isalpha() for c in phrase))


def object_value(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError("需要 JSON 对象")
    return cast(dict[str, object], value)


def array(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError("需要 JSON 数组")
    return cast(list[object], value)


def string(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("缺少有效文本")
    return value


def location(scope: Scope, value: object) -> str:
    address = url(scope.home.rstrip("/") + "/", string(value))
    if not scope.page(address):
        raise ValueError("URL 超出指定站点或不属于支持的公开页面")
    return address


@dataclass
class Target:
    anchors: list[str]
    priority: bool


def read_targets(scope: Scope, path: Path | None) -> dict[str, Target]:
    targets: dict[str, Target] = {}
    if path:
        for item in array(json.loads(path.read_text(encoding="utf-8-sig"))):
            row = object_value(item)
            dest = location(scope, row.get("url"))
            priority = row.get("priority", True)
            if dest in targets or not isinstance(priority, bool):
                raise ValueError("目标 URL 重复或 priority 不是布尔值")
            targets[dest] = Target([compact(string(a)) for a in array(row.get("anchors", []))], priority)
    return targets


def read_snapshots(scope: Scope, path: Path, seeds: list[str], limit: int,
                   *, manifest: dict[str, object] | None = None) -> tuple[dict[str, Page], set[str]]:
    data = manifest if manifest is not None else document(path)
    if url("", string(data.get("site"))) != scope.home:
        raise ValueError("快照首页与本次站点不同")
    root = path.resolve().parent
    pages: dict[str, Page] = {}
    entries: dict[str, dict[str, object]] = {}
    for item in array(data.get("pages")):
        row = object_value(item)
        address = location(scope, row.get("url"))
        if address in entries:
            raise ValueError("快照含重复页面")
        entries[address] = row
    ordered = dict.fromkeys([scope.home, *seeds, *entries])
    known = set(ordered)
    for address in ordered:
        if address not in entries or len(pages) >= limit:
            continue
        row = entries[address]
        status = row.get("status")
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("快照需提供实际 HTTP 状态")
        reply = Reply(status=status, mime=string(row.get("content_type", "text/html")),
                      location=str(row.get("redirect", "")), robots=header_robots([str(row.get("x_robots_tag", ""))]),
                      canonical_headers=[string(c) for c in array(row.get("http_canonicals", []))])
        if status == 200 and reply.mime in {"text/html", "application/xhtml+xml"}:
            html = (root / string(row.get("html_file"))).resolve()
            if not html.is_relative_to(root) or html.stat().st_size > MAX_BYTES:
                raise ValueError("HTML 快照需位于清单目录内且不超过 4 MiB")
            reply.body = html.read_bytes()
        page = parse_reply(scope, address, reply)
        pages[address] = page
        known.update(e.dest for e in page.links)
        if page.redirect and scope.page(page.redirect):
            known.add(page.redirect)
    return pages, known - pages.keys()


def resolved(address: str, pages: dict[str, Page]) -> str:
    visited: set[str] = set()
    while address in pages and address not in visited:
        visited.add(address)
        page = pages[address]
        if page.redirect:
            address = page.redirect
        elif len(page.canonicals) == 1 and address not in page.canonicals:
            address = next(iter(page.canonicals))
        else:
            break
    return address


@dataclass
class Graph:
    incoming: dict[str, set[str]]
    body_in: dict[str, set[str]]
    body_out: dict[str, set[str]]
    depth: dict[str, int]


def graph(home: str, pages: dict[str, Page], preview: bool) -> Graph:
    incoming: defaultdict[str, set[str]] = defaultdict(set)
    body_in: defaultdict[str, set[str]] = defaultdict(set)
    body_out: defaultdict[str, set[str]] = defaultdict(set)
    neighbours: defaultdict[str, set[str]] = defaultdict(set)
    for source, page in pages.items():
        for edge in page.links:
            dest = resolved(edge.dest, pages)
            if dest == source:
                continue
            if edge.paragraph is not None:
                body_out[source].add(dest)
                if edge.follow and (preview or not page.nofollow):
                    body_in[dest].add(source)
            if edge.follow and (preview or not page.nofollow):
                incoming[dest].add(source)
                neighbours[source].add(dest)
    start = resolved(home, pages)
    depth = {start: 0}
    queue = deque([start])
    while queue:
        parent = queue.popleft()
        for child in neighbours[parent]:
            if child not in depth:
                depth[child] = depth[parent] + 1
                queue.append(child)
    return Graph(incoming, body_in, body_out, depth)


@dataclass
class Suggestion:
    id: str
    source: str
    target: str
    kind: str
    anchor: str
    context: str
    priority: bool
    body_sources: int
    language_known: bool
    context_sources: int


def opportunities(scope: Scope, pages: dict[str, Page], g: Graph, targets: dict[str, Target],
                  focus: set[str], preview: bool) -> tuple[list[Suggestion], dict[str, list[str]]]:
    aliases: dict[str, set[str]] = {}
    owners: defaultdict[str, set[str]] = defaultdict(set)
    eligible: dict[str, PageHTML] = {}
    for address, page in pages.items():
        dom = page.dom
        if not dom or not page.eligible(preview):
            continue
        eligible[address] = dom
        title = dom.heading or compact("".join(dom.title_parts))
        names = {a for a in [title, *targets.get(address, Target([], False)).anchors] if usable(a)}
        aliases[address] = names
        for name in names:
            owners[name.casefold()].add(address)
    context_sources = Counter(text for dom in eligible.values() for text in {para.text for para in dom.paragraphs})
    suggestions: list[Suggestion] = []
    conflicts: defaultdict[str, set[str]] = defaultdict(set)
    for source, dom in eligible.items():
        if (pages[source].nofollow and not preview) or (dom.base and not scope.same_origin(url(source, dom.base))):
            continue
        paragraph_counts = Counter(para.text for para in dom.paragraphs)
        for target, names in aliases.items():
            if source == target or target in g.body_out.get(source, set()) or (focus and not focus & {source, target}):
                continue
            lang = eligible[target].lang
            if dom.lang and lang and dom.lang != lang:
                continue
            best: tuple[int, str, str, str] | None = None
            for name in sorted(names, key=lambda v: (-len(v), v)):
                competing = {addr for addr in owners[name.casefold()]
                             if not dom.lang or not eligible[addr].lang or eligible[addr].lang == dom.lang}
                if len(competing) > 1:
                    conflicts[name.casefold()].update(competing)
                    continue
                pattern = phrase_pattern(name)
                keywords = tokens(name)
                for para in dom.paragraphs:
                    context = para.text
                    matches = [m for run, _offset in para.runs for m in pattern.finditer(run)]
                    if len(matches) == 1 and paragraph_counts[context] == 1:
                        score, anchor, kind = 1000 + len(name), compact(matches[0].group()), "existing-phrase"
                    elif matches:
                        score, anchor, kind = 100 + len(name), "", "editorial-review"
                    else:
                        shared = keywords & tokens(" ".join(run for run, _offset in para.runs))
                        if len(shared) < 2:
                            continue
                        score, anchor, kind = len(shared), "", "editorial-review"
                    if best is None or score > best[0]:
                        best = (score, anchor, context, kind)
            if best:
                _, anchor, context, kind = best
                key = digest(json.dumps([source, target, kind, anchor, context], ensure_ascii=False))[:16]
                suggestions.append(Suggestion(key, source, target, kind, anchor, context,
                                              targets.get(target, Target([], False)).priority,
                                              len(g.body_in.get(target, set())), bool(dom.lang and lang),
                                              context_sources[context]))
    suggestions.sort(key=lambda s: (s.kind != "existing-phrase", not s.priority, s.body_sources, s.target, s.source))
    return suggestions, {word: sorted(addrs) for word, addrs in conflicts.items()}


@dataclass
class InventoryRow:
    url: str
    title: str
    lang: str
    http: int
    problem: str
    noindex: bool
    nofollow: bool
    canonical: list[str]
    redirect: str
    incoming_sources: int
    paragraph_sources: int
    depth: int | None


def inventory(pages: dict[str, Page], g: Graph) -> list[InventoryRow]:
    return [InventoryRow(address, p.dom.heading if p.dom else "", p.dom.lang if p.dom else "", p.status, p.problem,
                         p.noindex, p.nofollow, sorted(p.canonicals), p.redirect, len(g.incoming.get(address, set())),
                         len(g.body_in.get(address, set())), g.depth.get(address)) for address, p in pages.items()]


ZONES = {"content": "内容区", "header": "页头", "navigation": "导航", "footer": "页脚", "breadcrumb": "面包屑",
         "listing": "列表／卡片", "aside": "侧栏", "other": "其他位置"}


def existing_for_focus(focus: set[str], pages: dict[str, Page]) -> list[str]:
    lines: list[str] = []
    for address in sorted(focus):
        links = [(p.address, e, resolved(e.dest, pages)) for p in pages.values() for e in p.links
                 if p.address == address or resolved(e.dest, pages) == address]
        incoming = [(src, e) for src, e, dest in links if dest == address and src != address]
        outgoing = [(dest, e) for src, e, dest in links if src == address and dest != address]
        lines.extend(["", "## 指定页面已有的链接", "", address, ""])
        for label, items in [("哪些页面已经链过来", incoming), ("该页已经链向哪里", outgoing)]:
            lines.extend([f"**{label}**", ""])
            unique = sorted({(other, "正文段落" if edge.paragraph is not None else ZONES[edge.zone], edge.text,
                              "（链接含 nofollow）" if not edge.follow else "") for other, edge in items},
                            key=lambda item: (item[1] != "正文段落", item))
            lines.extend(f"- {other} · {where} · 「{display(anchor) or '无可见文字'}」{note}"
                         for other, where, anchor, note in unique[:12])
            if not unique:
                lines.append("本次样本未发现。")
            elif len(unique) > 12:
                lines.append(f"另有 {len(unique) - 12} 项列在完整链接表。")
            lines.append("")
    return lines


def report_md(home: str, rows: list[InventoryRow], suggestions: list[Suggestion], unchecked: set[str],
              notes: list[str], conflicts: dict[str, list[str]], preview: bool, issues: list[dict[str, str]],
              focus_links: list[str]) -> str:
    lines = ["# 网站内链检查", "", f"首页 {home}", "",
             f"本轮检查 {len(rows)} 个地址，已发现但未检查 {len(unchecked)} 个。"
             f"找到 {sum(s.kind == 'existing-phrase' for s in suggestions)} 条现有措辞候选，"
             f"{sum(s.kind == 'editorial-review' for s in suggestions)} 条需要编辑判断的线索。"]
    if preview:
        lines += ["", "本轮按预览结构分析，单列页面级 noindex/nofollow，并按链接自身的 rel 计算深度与入链。正式实施前需核实目标的上线意图。"]
    lines += ["", "## 建议先看的正文位置", ""]
    shortlist = [item for item in suggestions if item.kind == "existing-phrase"][:3]
    if not shortlist:
        lines += ["没有可以直接包住现有措辞的候选，本轮可以零改动。", ""]
    for n, s in enumerate(shortlist, start=1):
        reason = "优先业务页，" if s.priority else ""
        action = f"可链接现有文字「{display(s.anchor)}」" if s.anchor else "相关词有重合，需要判断是否值得改写"
        language = "" if s.language_known else "。页面语言待核实"
        lines.extend([f"{n}. {action}。{reason}本轮从 {s.body_sources} 个其他页面的正文段落发现指向目标的链接{language}。",
                      "", f"   来源　{s.source}  ", f"   目标　{s.target}  ",
                      f"   原段落　{display(s.context[:420])}  ", f"   候选编号　{s.id}", ""])
        if s.context_sources > 1:
            lines.extend([f"   同一段文字见于本次样本的 {s.context_sources} 个页面，写前核对本页字段和共享模板。", ""])
    manual = [item for item in suggestions if item.kind == "editorial-review"]
    if manual:
        lines += ["## 仅供阅读原文的线索", "",
                  "这些段落可能只有词汇重合，或存在重复原句、重复锚文本。需对照双方内容和实际位置。以下最多展示三处。", ""]
        for s in manual[:3]:
            lines += [f"- {s.source} → {s.target} · {display(s.context[:260])} · `{s.id}`"]
        lines.append("")
    lines.extend(focus_links)
    lines += ["## 需要核查的页面", ""]
    gaps = [r for r in rows if r.url != home and r.http == 200 and not r.problem and not r.incoming_sources
            and (preview or not r.noindex)]
    lines += [f"有 {len(gaps)} 个可用页面在本次样本中没有观察到来自其他页面的可跟随链接。"]
    lines += [f"- {r.url}" for r in gaps[:15]]
    problems = [r for r in rows if r.problem]
    lines += ["", f"有 {len(problems)} 个地址遇到跳转、访问、格式或规范网址问题。"]
    lines += [f"- {r.url}（{r.problem}）" for r in problems[:15]]
    if issues:
        lines += ["", "需要复核的已有链接（完整明细在 audit.json 的 link_issues 中）", ""]
        lines += [f"- {i['source']} → {i['target']}，文字「{display(i['anchor'])}」，{i['reason']}" for i in issues[:12]]
    if conflicts:
        lines += ["", f"有 {len(conflicts)} 个锚文本对应多个目标，需结合语境选页。"]
    lines += ["", "## 检查范围", "",
              "首页点击深度按观察到的可跟随链接计算。Sitemap 和手动给定的地址只参与发现。"
              "正文统计按不同来源页面去重。完整地址、链接位置与候选编号保存在同目录 audit.json。"]
    lines += [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


def scan(args: argparse.Namespace) -> int:
    scope = Scope(args.home)
    if args.limit < 1:
        raise ValueError("limit 至少为 1")
    out: Path = args.out
    if out.exists():
        raise ValueError("扫描结果目录已存在，请用新目录保留前次快照")
    targets = read_targets(scope, args.targets)
    owners, owner_routes = owner_catalog(args.owners, scope)
    saved = decisions(args.decisions, scope, args.preview)
    prior = document(args.previous) if args.previous else None
    if prior is not None and (prior.get("schema") != 1 or prior.get("site") != scope.home
                              or prior.get("preview") is not args.preview):
        raise ValueError("只能比较同一站点、同一环境的盘点")
    focus = {location(scope, v) for v in args.focus}
    seeds = list(dict.fromkeys([*sorted(focus), *targets]))
    seeds.extend(address for address in owner_routes if scope.page(address))
    if args.inventory:
        seeds.extend(location(scope, line.strip()) for line in args.inventory.read_text(encoding="utf-8-sig").splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))
    observed_at: str | None = None
    if args.snapshots:
        manifest = document(args.snapshots)
        if manifest.get("captured_at") is not None:
            captured = datetime.fromisoformat(string(manifest["captured_at"]))
            if captured.utcoffset() is None:
                raise ValueError("captured_at 需要包含时区")
            observed_at = captured.astimezone(timezone.utc).isoformat(timespec="seconds")
        pages, unchecked = read_snapshots(scope, args.snapshots, seeds, args.limit, manifest=manifest)
        notes = ["使用提供的渲染快照，本轮未发起网络请求。"]
    else:
        reader = Reader(scope)
        pages, unchecked = crawl(reader, seeds, args.limit, args.preview)
        notes = reader.notes
        observed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    g = graph(scope.home, pages, args.preview)
    rows = inventory(pages, g)
    suggestions, conflicts = opportunities(scope, pages, g, targets, focus, args.preview)
    edges = [{"source": source, "target": edge.dest, "zone": edge.zone, "anchor": edge.text,
              "in_paragraph": edge.paragraph is not None, "link_follow": edge.follow, "follow": edge.follow and not page.nofollow,
              "paragraph_hash": digest(page.dom.paragraphs[edge.paragraph].text) if page.dom and edge.paragraph is not None else "",
              "tracking_variant": edge.tracking_variant}
             for source, page in pages.items() for edge in page.links]
    page_rows = [asdict(row) for row in rows]
    for row in page_rows:
        dom = pages[row["url"]].dom
        if dom:
            paragraphs = [p.text for p in dom.paragraphs]
            row["copy_hash"] = digest(json.dumps([dom.heading, dom.lang, *paragraphs], ensure_ascii=False))
            row["duplicate_paragraph_hashes"] = sorted(digest(p) for p, count in Counter(paragraphs).items()
                                                       if count > 1)
    parameter_links = []
    for source, page in pages.items():
        if not page.dom:
            continue
        base = url(source, page.dom.base) if page.dom.base else source
        for a in page.dom.anchors:
            absolute, _ = clean_link(url(base, a.href))
            if not absolute or not urlsplit(absolute).query or scope.page(absolute):
                continue
            parts = urlsplit(absolute)
            destination = parts._replace(query="", fragment="").geturl()
            if scope.page(destination):
                parameter_links.append({"source": source, "target_path": destination, "zone": a.zone,
                                        "parameters": sorted({k for k, _ in parse_qsl(parts.query, keep_blank_values=True)})})
    issues = []
    for source, page in pages.items():
        for edge in page.links:
            found = pages.get(edge.dest)
            reason = found.problem if found else ""
            if not reason and found and found.noindex and not args.preview:
                reason = "目标页 noindex，核实其业务用途"
            if not reason and edge.tracking_variant:
                reason = "站内链接带跟踪参数，已按去除跟踪参数后的地址归组"
            if reason:
                issues.append({"source": source, "target": edge.dest, "anchor": edge.text, "zone": edge.zone,
                               "reason": reason, "observed_redirect": found.redirect if found else ""})
    payload: dict[str, object] = {"schema": 1, "site": scope.home, "preview": args.preview, "notes": notes,
               "observed_at": observed_at, "analyzed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "focus": sorted(focus),
               "targets": {a: {"priority": t.priority, "anchors": sorted(t.anchors)} for a, t in targets.items()},
               "parameter_links": parameter_links,
               "capture": "snapshots" if args.snapshots else "http", "link_issues": issues,
               "unchecked": sorted(unchecked), "pages": page_rows, "edges": edges,
               "suggestions": [asdict(s) for s in suggestions], "ambiguous_anchors": conflicts}
    change = compare(prior, payload, saved) if prior is not None else None
    visible = [s for s in suggestions if new_review_allowed(saved.get(s.id))]
    if change:
        first = set(cast(list[str], change["new_candidates"]) + cast(list[str], change["previously_verified_reappeared"]))
        visible.sort(key=lambda s: s.id not in first)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        folder = Path(tmp) / "result"
        folder.mkdir()
        (folder / "audit.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report = report_md(scope.home, rows, visible, unchecked, notes, conflicts, args.preview, issues, existing_for_focus(focus, pages))
        if change:
            report = report.replace("# 网站内链检查\n", "# 网站内链检查\n\n本轮相对上次的变化、已有待办与失去的链接见 [本轮维护](cycle.md)。", 1)
            (folder / "cycle.json").write_text(json.dumps(change, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (folder / "cycle.md").write_text(cycle_summary(change, [asdict(s) for s in visible]), encoding="utf-8")
        if owners:
            (folder / "page-map.md").write_text(summary_map(owner_routes, page_rows, edges, owners), encoding="utf-8")
            report += "\n本次 WordPress 对象、模板与链接统计见 [逐页编辑入口](page-map.md)。\n"
        (folder / "report.md").write_text(report, encoding="utf-8")
        folder.rename(out)
    print(f"{out / 'report.md'}  |  {len(rows)} 个地址，{len(suggestions)} 条线索")
    return 0 if any(p.dom for p in pages.values()) else 2


def chosen(audit: Path, entry_id: str) -> tuple[Scope, bool, str, str, str, str]:
    data = object_value(json.loads(audit.read_text(encoding="utf-8")))
    if data.get("schema") != 1 or not isinstance(data.get("preview"), bool):
        raise ValueError("无法识别的盘点文件")
    scope = Scope(string(data.get("site")))
    rows = [r for item in array(data.get("suggestions")) if (r := object_value(item)).get("id") == entry_id]
    if len(rows) != 1 or rows[0].get("kind") != "existing-phrase":
        raise ValueError("需要唯一的现有措辞候选编号。改写线索请由编辑确认")
    row = rows[0]
    source, target = location(scope, row.get("source")), location(scope, row.get("target"))
    anchor, context = string(row.get("anchor")), string(row.get("context"))
    expected = digest(json.dumps([source, target, row["kind"], anchor, context], ensure_ascii=False))[:16]
    if entry_id != expected or source == target:
        raise ValueError("候选内容与盘点编号不一致，请重新盘点")
    return scope, data["preview"] is True, source, target, anchor, context


def prepare(args: argparse.Namespace) -> int:
    _, _, source, target, anchor, context = chosen(args.audit, args.id)
    field: Path = args.field
    patched: Path = args.out
    if field.resolve() == patched.resolve():
        raise ValueError("请为改后字段指定独立文件，保留原值")
    markup = field.read_bytes().decode("utf-8")
    raw = PageHTML(markup, fragment=True)
    if any(a.zone == "content" and clean_link(url(source, a.href))[0] == target for a in raw.anchors):
        raise ValueError("当前字段已有指向目标的链接，请核实现状，无需重复插入")
    parts = urlsplit(target)
    destination = parts.path + ("?" + parts.query if parts.query else "")
    if url(source, destination) != target:
        raise ValueError("目标路径无法无歧义地表示为同站链接")
    updated = wrap_phrase(markup, context, anchor, destination)
    if patched.exists():
        if patched.read_bytes() != updated.encode("utf-8"):
            raise ValueError("输出位置已有不同内容，请使用独立路径")
    else:
        with patched.open("xb") as output:
            output.write(updated.encode("utf-8"))
    print(json.dumps({"id": args.id, "state": "prepared", "before_sha256": digest(markup),
                      "after_sha256": digest(updated)}, ensure_ascii=False))
    return 0


def verify(args: argparse.Namespace) -> int:
    scope, preview, source, target, anchor, context = chosen(args.audit, args.id)
    reader = Reader(scope)
    src, dest = read_page(reader, source), read_page(reader, target)
    dom = src.dom
    paragraph_matches = sum(p.text == context for p in dom.paragraphs) if dom else 0
    matches = sum(1 for e in src.links if dom and e.paragraph is not None and e.follow and not e.tracking_variant and e.dest == target
                  and e.text == anchor and dom.paragraphs[e.paragraph].text == context)
    languages_match = not (dom and dest.dom and dom.lang and dest.dom.lang and dom.lang != dest.dom.lang)
    passed = bool(src.eligible(preview) and (preview or not src.nofollow) and dest.eligible(preview) and matches == 1
                  and paragraph_matches == 1 and languages_match)
    print(json.dumps({"id": args.id, "front_end_match": passed, "environment": "preview" if preview else "normal",
                      "matching_links_in_paragraph": matches, "matching_source_paragraphs": paragraph_matches,
                      "source_http": src.status, "target_http": dest.status,
                      "source_problem": src.problem, "target_problem": dest.problem, "target_noindex": dest.noindex,
                      "source_nofollow": src.nofollow},
                     ensure_ascii=False))
    return 0 if passed else 1


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    audit = modes.add_parser("scan", help="读取网站并生成候选")
    audit.add_argument("home")
    audit.add_argument("--out", type=Path, required=True)
    audit.add_argument("--limit", type=int, default=100)
    audit.add_argument("--inventory", type=Path, help="每行一个已知页面 URL")
    audit.add_argument("--snapshots", type=Path, help="从已有的渲染 HTML 与状态清单离线盘点")
    audit.add_argument("--owners", type=Path, help="从当前站点导出的 WordPress 公开对象与编辑入口 JSON")
    audit.add_argument("--previous", type=Path, help="上一次同站同环境的 audit.json")
    audit.add_argument("--decisions", type=Path, help="本站已记录的暂缓、跳过与已验证事项")
    audit.add_argument("--targets", type=Path, help="业务重点页及候选措辞 JSON")
    audit.add_argument("--focus", action="append", default=[], help="仅输出与此页面有关的入/出链候选，可重复")
    audit.add_argument("--preview", action="store_true", help="分析明确的 noindex 预览环境")
    patch = modes.add_parser("prepare", help="生成单个已核对原字段的改后副本")
    check = modes.add_parser("verify", help="重新读取来源与目标并核对正文链接")
    for sub in (patch, check):
        sub.add_argument("--audit", type=Path, required=True)
        sub.add_argument("--id", required=True)
    patch.add_argument("--field", type=Path, required=True)
    patch.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        if args.action == "scan":
            return scan(args)
        return prepare(args) if args.action == "prepare" else verify(args)
    except (ValueError, OSError) as exc:
        print(f"内链检查：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
