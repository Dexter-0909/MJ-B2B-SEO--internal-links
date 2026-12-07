"""Join read-only CMS evidence and compare observations from successive site reviews."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import cast

from site_scan import Scope, url

Row = dict[str, object]
EdgeKey = tuple[str, str, str, str, bool]


def document(path: Path) -> Row:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 需要 JSON 对象")
    return cast(Row, value)


def rows(value: object) -> list[Row]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("清单需要对象数组")
    return cast(list[Row], value)


def checked_site(data: Row, scope: Scope) -> None:
    if url("", str(data.get("site", ""))) != scope.home:
        raise ValueError("输入文件属于另一个站点或目录")


def owner_catalog(path: Path | None, scope: Scope) -> tuple[Row, dict[str, list[Row]]]:
    if not path:
        return {}, {}
    raw = document(path)
    checked_site(raw, scope)
    if raw.get("schema") != "wp-link-owners/1":
        raise ValueError("无法识别的 WordPress 编辑入口清单")
    by_url: defaultdict[str, list[Row]] = defaultdict(list)
    for obj in rows(raw.get("objects")):
        address = url("", str(obj.get("url", "")))
        if scope.within_site(address):
            by_url[address].append(obj)
    return raw, dict(by_url)


def summary_map(owners: dict[str, list[Row]], page_rows: list[Row], edges: list[Row], catalog: Row) -> str:
    pages = {str(row['url']): row for row in page_rows}
    outgoing: defaultdict[str, set[str]] = defaultdict(set)
    for e in edges:
        outgoing[str(e["source"])].add(str(e["target"]))
    lines = ["# 每个页面的编辑入口和链接关系", "",
             "记录、分类与归档来自 WordPress。一个网址可能同时对应分类和内容记录。经典模板按当前主题文件解析，模块的最终输出还要对照实际模板。",
             "", "| 地址 | CMS 对象及 ID | 已分配模板 → 经典渲染候选 | 编辑入口线索 | 不同入链来源 / 正文来源 / 出链目标 |",
             "| --- | --- | --- | --- | --- |"]
    groups = cast(dict[str, Row], catalog.get("groups", {}))
    for address in sorted(owners.keys() | pages.keys()):
        objects = owners.get(address, [])
        instruments = [f"{o.get('type')} ({o['kind']}{' #' + str(o['id']) if 'id' in o else ''})" for o in objects]
        templates = [f"{o['template']} → {o.get('classic_candidate') or '需查实际渲染器'}" for o in objects
                     if o.get('kind') == 'post']
        fields: list[str] = []
        for obj in objects:
            if obj['kind'] == 'post':
                keys = cast(list[str], obj.get('field_groups', []))
                fields.extend(str(groups.get(key, {}).get('label', key)) for key in keys)
                if not keys:
                    fields.append('按模板核对原生正文、区块或模块')
            elif obj['kind'] == 'term':
                fields.append('分类关联及对应列表查询')
            elif obj['kind'] == 'archive':
                fields.append('归档查询及共享模板')
        page = pages.get(address)
        counts = (f"{page['incoming_sources']} / {page['paragraph_sources']} / {len(outgoing[address])}"
                  if page and page.get("http") == 200 and not page.get("problem") else "本轮无可比正文")
        lines.append(f"| {address} | {'、'.join(instruments) or '从前台发现，编辑入口待定位'} | "
                     f"{'、'.join(templates) or '按归档、查询或实际路由核对'} | {'、'.join(fields) or '待定位'} | {counts} |")
    if groups:
        lines.extend(["", "## 模板可用的编辑字段", "",
                      "在上表找到页面使用的字段组，再对照实际模板与当前原值，确认段落、独立按钮或相关产品各由哪个字段输出。"])
    for group in groups.values():
        fields = [f"`{f['path']}`（{f['type']}）" for f in rows(group.get("fields", []))
                  if f["type"] in {"wysiwyg", "link", "url", "relationship", "post_object", "page_link", "taxonomy"}]
        if fields:
            lines.extend(["", f"**{group['label']}**", "", "、".join(fields)])
    menus = cast(dict[str, int], catalog.get("menu_locations", {}))
    if menus:
        lines.extend(["", "## 已分配的菜单", "", "、".join(f"`{key}`（菜单 #{mid}）" for key, mid in menus.items())])
    return "\n".join(lines) + "\n"


def decisions(path: Path | None, scope: Scope, preview: bool) -> dict[str, Row]:
    if not path:
        return {}
    data = document(path)
    checked_site(data, scope)
    if data.get("preview") is not preview:
        raise ValueError("决策清单的预览／正式环境不同")
    result: dict[str, Row] = {}
    for item in rows(data.get("decisions")):
        key = str(item.get("id", ""))
        status = item.get("status")
        if not key or key in result or status not in ("defer", "skip", "verified"):
            raise ValueError("决策记录的编号或状态无效")
        if item.get("review_after"):
            date.fromisoformat(str(item["review_after"]))
        result[key] = item
    return result


def new_review_allowed(decision: Row | None) -> bool:
    if not decision:
        return True
    if decision["status"] == "defer" and decision.get("review_after"):
        return date.fromisoformat(str(decision["review_after"])) <= date.today()
    # If the source paragraph/target changes, the content-bound proposal ID changes too.
    return decision["status"] == "verified"


def good(page: Row) -> bool:
    return page.get("http") == 200 and not page.get("problem")


def edge_key(e: Row) -> EdgeKey:
    return (str(e["source"]), str(e["target"]), "paragraph" if e["in_paragraph"] else str(e["zone"]),
            str(e["anchor"]), e.get("link_follow", True) is True)


def grouped_changes(changes: set[EdgeKey]) -> list[Row]:
    by_target: defaultdict[tuple[str, str, str, bool], set[str]] = defaultdict(set)
    for src, dest, zone, anchor, follows in changes:
        by_target[(dest, zone, anchor, follows)].add(src)
    return [{"target": k[0], "position": k[1], "anchor": k[2], "link_follow": k[3], "sources": sorted(v)}
            for k, v in sorted(by_target.items())]


def compare(old: Row, new: Row, saved: dict[str, Row]) -> Row:
    if old.get("schema") != 1 or old.get("site") != new.get("site") or old.get("preview") is not new.get("preview"):
        raise ValueError("只能比较同一站点、同一环境的盘点")
    before = {str(p["url"]): p for p in rows(old["pages"])}
    after = {str(p["url"]): p for p in rows(new["pages"])}
    overlap = before.keys() & after.keys()
    common = {a for a in overlap if good(before[a]) and good(after[a])}
    previous = {edge_key(e) for e in rows(old["edges"]) if e["source"] in common}
    current_edges = rows(new["edges"])
    current = {edge_key(e) for e in current_edges if e["source"] in common}
    new_ids = {str(s["id"]): s for s in rows(new["suggestions"])}
    old_ids = {str(s["id"]): s for s in rows(old["suggestions"])}
    current_exact = Counter((str(e["source"]), str(e["target"]), str(e["anchor"]), str(e.get("paragraph_hash", "")))
                     for e in current_edges if e["in_paragraph"] and e.get("link_follow", True)
                     and not e.get("tracking_variant") and (new.get("preview") or e.get("follow")))
    verified: list[str] = []
    unknown: list[str] = []
    prior_changed: list[str] = []
    for key, s in old_ids.items():
        src, dst = str(s["source"]), str(s["target"])
        if src not in common or dst not in after or not good(after[dst]):
            unknown.append(key)
            continue
        context = hashlib.sha256(str(s["context"]).encode()).hexdigest()
        langs = (after[src].get("lang"), after[dst].get("lang"))
        if (s.get("kind") == "existing-phrase" and current_exact[src, dst, str(s["anchor"]), context] == 1
                and context not in cast(list[str], after[src].get("duplicate_paragraph_hashes", []))
                and (not all(langs) or langs[0] == langs[1])
                and (new.get("preview") or not after[src].get("noindex") and not after[dst].get("noindex"))):
            verified.append(key)
        elif key not in new_ids:
            prior_changed.append(key)
    eligible = {key for key in new_ids if new_review_allowed(saved.get(key))}
    reopened = {key for key in eligible if saved.get(key, {}).get("status") == "verified"}
    return {"before": old.get("observed_at"), "after": new.get("observed_at"), "comparable_sources": len(common),
            "focus_changed": old.get("focus", []) != new.get("focus", []),
            "targets_changed": (old.get("targets") != new.get("targets")
                                if "targets" in old and "targets" in new else None),
            "capture_changed": old.get("capture") != new.get("capture"), "first_observed": sorted(after.keys() - before.keys()),
            "not_rechecked": sorted(before.keys() - after.keys()),
            "unavailable_now": sorted(a for a in overlap if good(before[a]) and not good(after[a])),
            "status_changed": sorted(a for a in overlap if any(before[a].get(k) != after[a].get(k)
                                     for k in ("http", "problem", "noindex", "nofollow", "canonical", "redirect"))),
            "copy_changed": sorted(a for a in common if before[a].get("copy_hash") and after[a].get("copy_hash")
                                   and before[a]["copy_hash"] != after[a]["copy_hash"]),
            "without_prior_copy_hash": len([a for a in common if not before[a].get("copy_hash")]),
            "links_added": grouped_changes(current - previous), "links_lost": grouped_changes(previous - current),
            "new_candidates": sorted(eligible - old_ids.keys() - reopened),
            "backlog": sorted((eligible & old_ids.keys()) - reopened), "previously_verified_reappeared": sorted(reopened),
            "deferred_or_skipped": sorted(new_ids.keys() - eligible), "previous_now_observed_exact": verified,
            "previous_not_rechecked": unknown, "previous_no_longer_proposed_without_proof": prior_changed}


def cycle_summary(change: Row, suggestions: list[Row]) -> str:
    def count(key: str) -> int:
        v = change[key]
        return len(v) if isinstance(v, list) else 0
    lines = ["# 本轮内链维护", "", f"两次均读到有效 HTML 的来源页共 {change['comparable_sources']} 个。"
             f"首次观察到 {count('first_observed')} 个地址，{count('not_rechecked')} 个上轮地址本次未复查。",
             "", f"发现 {count('new_candidates')} 条新建议，{count('backlog')} 条仍在待办，"
             f"{count('deferred_or_skipped')} 条按既有决定暂缓或跳过。",
             f"有 {count('previous_now_observed_exact')} 条上轮候选在原段落出现了相同锚文本和直接链接。"
             f"另有 {count('previously_verified_reappeared')} 条曾验证的建议再次出现，需复核。",
             "", f"可比页面中，{count('copy_changed')} 页标题或正文段落有变化，"
             f"{count('status_changed')} 个地址的状态或索引信号有变化。"]
    if change["capture_changed"]:
        lines += ["", "两轮采集方式不同，观察到的变化需要用同一渲染方式复查。"]
    if change["focus_changed"] or change["targets_changed"]:
        lines += ["", "本轮更改了重点页或候选措辞，建议清单也会随之变化。"]
    if change["targets_changed"] is None:
        lines += ["", "旧清单没有记录目标页措辞设置，候选数量的比较需对照原输入。"]
    if change["without_prior_copy_hash"]:
        lines += ["", f"{change['without_prior_copy_hash']} 页的旧快照没有正文摘要，本轮开始积累正文对比。"]
    fresh = set(cast(list[str], change["new_candidates"]))
    reopened = set(cast(list[str], change["previously_verified_reappeared"]))
    backlog = set(cast(list[str], change["backlog"]))
    eligible = fresh | reopened | backlog
    exact = [s for s in suggestions if s["kind"] == "existing-phrase" and s["id"] in eligible]
    exact.sort(key=lambda s: (str(s["id"]) not in reopened, str(s["id"]) not in fresh))
    lines.extend(["", "## 本轮优先复核", ""])
    for s in exact[:3]:
        key = str(s["id"])
        state = "曾验证，现需复核" if key in reopened else "本轮新线索" if key in fresh else "上轮待办"
        lines.append(f"- {state} · {s['source']} → {s['target']} · 「{s['anchor']}」 · `{key}`")
    if not exact:
        lines.append("本轮没有可直接使用现成措辞的待办，可以记录为零改动。")
    for key, label in (("links_added", "新增"), ("links_lost", "失去")):
        group = rows(change[key])
        if not group:
            continue
        lines += ["", f"## {label}的链接关系", ""]
        for item in group[:20]:
            sources = cast(list[str], item["sources"])
            lines.append(f"- {sources[0]} → {item['target']}（{item['position']}，共 {len(sources)} 个来源）")
    lines += ["", "未查到、响应失败和已确认的链接变化单独统计。完整来源、候选编号与剩余待办见 cycle.json。"]
    return "\n".join(lines) + "\n"
