"""Regression checks for link attribution, narrow edits and partial site inventories."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from internal_links import Target, graph, opportunities, read_snapshots  # noqa: E402
from link_html import PageHTML, wrap_phrase  # noqa: E402
from link_history import compare, decisions, document, new_review_allowed, rows  # noqa: E402
from site_scan import Reply, RobotsAccess, Scope, clean_link, header_robots, parse_reply  # noqa: E402


def html(title: str, body: str, *, lang: str = "en", head: str = "") -> str:
    return f'<html lang="{lang}"><head>{head}</head><body><main><h1>{title}</h1>{body}</main></body></html>'


class InternalLinkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = Scope("https://example.test/")
        self.target = self.site.home + "precision-honing/"
        self.source = self.site.home + "bore-guide/"

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPTS / "internal_links.py"), *args],
                              cwd=self.root, capture_output=True, encoding="utf-8", timeout=20)

    def test_incremental_report_exact_patch_and_rescan(self) -> None:
        copy = "Choose precision honing for a tight bore tolerance."
        field = "<p class='intro'>" + copy + "</p>\r\n"
        nav = '<nav><a href="/precision-honing/">Honing</a></nav>'
        files = [("home", "/", html("Home", '<a href="/bore-guide/">Guide</a>')),
                 ("source", self.source, html("Bore guide", nav + field)),
                 ("target", self.target, html("Precision honing", "<p>Available abrasive grades.</p>")),
                 ("remote", "/sitemap-only/", html("Materials library", "<p>Alloy specifications.</p>"))]
        for name, _, body in files:
            (self.root / (name + ".html")).write_bytes(body.encode())
        manifest = {"site": self.site.home, "pages": [{"url": url, "status": 200, "html_file": n + ".html"}
                                                       for n, url, _ in files]}
        (self.root / "capture.json").write_text(json.dumps(manifest))
        scan = ("scan", self.site.home, "--snapshots", "capture.json", "--focus", self.target)
        result = self.cli(*scan, "--out", "before")
        self.assertEqual(result.returncode, 0, result.stderr)
        audit = document(self.root / "before/audit.json")
        rows = {p["url"]: p for p in audit["pages"]}
        self.assertEqual((rows[self.target]["incoming_sources"], rows[self.target]["paragraph_sources"],
                          rows[self.target]["depth"]), (1, 0, 2))
        self.assertIsNone(rows[self.site.home + "sitemap-only/"]["depth"])
        self.assertEqual(len(audit["suggestions"]), 1)
        rec = audit["suggestions"][0]
        report = (self.root / "before/report.md").read_text(encoding="utf-8")
        self.assertIn(rec["id"], report)
        self.assertIn(f"{self.source} · 导航", report)
        self.assertEqual((rec["source"], rec["target"], rec["anchor"], rec["context"]),
                         (self.source, self.target, "precision honing", copy))
        before = self.root / "field.html"
        before.write_bytes(field.encode())
        prepare = ("prepare", "--audit", "before/audit.json", "--id", rec["id"])
        self.assertEqual(self.cli(*prepare, "--field", "field.html", "--out", "next.html").returncode, 0)
        changed = (self.root / "next.html").read_bytes().decode()
        self.assertEqual(changed, field.replace("precision honing", '<a href="/precision-honing/">precision honing</a>'))
        self.assertEqual(before.read_bytes(), field.encode())
        self.assertNotEqual(self.cli(*prepare, "--field", "next.html", "--out", "repeat.html").returncode, 0)
        self.assertFalse((self.root / "repeat.html").exists())
        (self.root / "source.html").write_bytes(html("Bore guide", nav + changed).encode())
        self.assertEqual(self.cli(*scan, "--out", "after").returncode, 0)
        fresh = document(self.root / "after/audit.json")
        self.assertFalse(fresh["suggestions"])
        self.assertEqual(next(p for p in fresh["pages"] if p["url"] == self.target)["paragraph_sources"], 1)

    def test_discovery_scope_and_existing_alias(self) -> None:
        sc = Scope("https://example.test/en/")
        self.assertTrue(sc.page("https://example.test/en/?p=123"))
        self.assertFalse(sc.page("https://example.test/en-us/a/"))
        self.assertFalse(sc.page("https://example.test/en/?add-to-cart=3"))
        self.assertFalse(sc.page("https://example.test.evil/en/products/"))
        self.assertEqual(clean_link(self.target + "?utm_source=menu"), (self.target, True))
        both = self.site.home + "?page_id=4&gclid=example"
        self.assertEqual(clean_link(both), (self.site.home + "?page_id=4", True))
        source_html = html("Buyer guide", '<p>Compare precision honing. <a href="/old/">See finishes</a></p>')
        old = self.site.home + "old/"
        pages = {self.source: parse_reply(self.site, self.source, Reply(200, source_html.encode(), "text/html")),
                 old: parse_reply(self.site, old, Reply(status=301, location=self.target)),
                 self.target: parse_reply(self.site, self.target, Reply(200, html("Precision honing", "").encode(), "text/html"))}
        g = graph(self.site.home, pages, False)
        self.assertIn(self.target, g.body_out[self.source])
        self.assertFalse(opportunities(self.site, pages, g, {}, {self.target}, False)[0])

    def test_scope_language_preview_and_ambiguity(self) -> None:
        text = "<p>Compare precision honing for tight bores.</p>"
        alt = self.target + "alternative/"
        cases = {self.source: html("Guide", text, head='<meta name="robots" content="noindex,nofollow">'),
                 self.target: html("Precision honing", ""),
                 self.site.home + "fr/": html("Guide de choix", text, lang="fr"),
                 self.site.home + "removed/": html("Precision honing", "", head='<link rel="canonical" href="/else/">')}
        pages = {u: parse_reply(self.site, u, Reply(200, body.encode(), "text/html")) for u, body in cases.items()}
        g = graph(self.site.home, pages, False)
        self.assertFalse(opportunities(self.site, pages, g, {}, {self.target}, False)[0])
        preview, _ = opportunities(self.site, pages, g, {}, {self.target}, True)
        self.assertEqual([(s.source, s.target) for s in preview], [(self.source, self.target)])
        pages[alt] = parse_reply(self.site, alt, Reply(200, html("Bore finishing", "").encode(), "text/html"))
        found, conflicts = opportunities(self.site, pages, g, {alt: Target(["precision honing"], True)}, {self.target}, True)
        self.assertFalse(found)
        self.assertEqual(set(conflicts["precision honing"]), {self.target, alt})

    def test_duplicate_context_and_markup_preservation(self) -> None:
        raw = '<p>R&amp;D prefers <em>精密珩磨</em>加工。</p>'
        after = wrap_phrase(raw, "R&D prefers 精密珩磨加工。", "精密珩磨", "/finish/")
        self.assertEqual(after, raw.replace("精密珩磨", '<a href="/finish/">精密珩磨</a>'))
        with self.assertRaises(ValueError):
            wrap_phrase(raw + raw, "R&D prefers 精密珩磨加工。", "精密珩磨", "/finish/")
        with self.assertRaises(ValueError):
            wrap_phrase("<p>Select a pump or pump.</p>", "Select a pump or pump.", "pump", "/p/")
        plain = "Intro only.\r\n\r\nChoose precision honing here.\r\n"
        self.assertEqual(wrap_phrase(plain, "Choose precision honing here.", "precision honing", "/p/"),
                         plain.replace("precision honing", '<a href="/p/">precision honing</a>'))

    def test_classic_field_with_paragraphs_added_on_render(self) -> None:
        sentence = "Choose the wearing structure before ordering."
        raw = "<h2>Fit</h2>\r\n" + sentence + "\r\n<h3>Color</h3>\r\nDiscuss the color."
        result = wrap_phrase(raw, sentence, "wearing structure", "/fit/")
        self.assertEqual(result, raw.replace("wearing structure", '<a href="/fit/">wearing structure</a>'))
        for ambiguous in [raw + "<p>" + sentence + "</p>", "<b>Prefix</b>" + sentence,
                          sentence + "<em> changes the meaning</em>", "<pre>" + sentence + "</pre>",
                          "[dynamic]\n\n" + sentence + "\n\n[/dynamic]"]:
            with self.subTest(ambiguous=ambiguous), self.assertRaises(ValueError):
                wrap_phrase(ambiguous, sentence, "wearing structure", "/fit/")

    def test_identical_copy_on_distinct_products_counts_each_source_once(self) -> None:
        sentence = "<p>Choose precision honing here.</p>"
        second = self.site.home + "second-product/"
        contents = {self.source: html("First product", sentence + sentence),
                    second: html("Second product", sentence), self.target: html("Precision honing", "")}
        pages = {u: parse_reply(self.site, u, Reply(200, body.encode(), "text/html")) for u, body in contents.items()}
        options, _ = opportunities(self.site, pages, graph(self.site.home, pages, False), {}, {self.source}, False)
        self.assertEqual([(s.source, s.target, s.context_sources) for s in options], [(self.source, self.target, 2)])
        self.assertEqual(options[0].kind, "editorial-review")
        unique, _ = opportunities(self.site, pages, graph(self.site.home, pages, False), {}, {second}, False)
        self.assertEqual([(s.source, s.kind) for s in unique], [(second, "existing-phrase")])

    def test_repeated_anchor_in_one_paragraph_requires_editorial_review(self) -> None:
        markup = html("Guide", "<p>Compare precision honing and <em>precision honing</em> again.</p>")
        pages = {self.source: parse_reply(self.site, self.source, Reply(200, markup.encode(), "text/html")),
                 self.target: parse_reply(self.site, self.target, Reply(200, html("Precision honing", "").encode(), "text/html"))}
        options, _ = opportunities(self.site, pages, graph(self.site.home, pages, False), {}, {self.target}, False)
        self.assertEqual([(s.kind, s.anchor) for s in options], [("editorial-review", "")])

    def test_markup_zone_and_hidden_text(self) -> None:
        dom = PageHTML(html("Guide", '<nav><p>navigation</p></nav><div aria-label="Breadcrumb"><a href="/b">b</a></div>'
                            '<article class="card"><p>catalogue</p></article><div class="product-card"><p>card</p></div>'
                            '<p>A <code>forbidden</code> '
                            '<a href="/a"><img alt="Photo of parts"></a> part<span hidden>private</span>.</p>'
                            '<footer><p>footer</p></footer>'))
        self.assertEqual([(a.zone, a.text) for a in dom.anchors], [("breadcrumb", "b"), ("content", "Photo of parts")])
        self.assertEqual(len(dom.paragraphs), 1)
        self.assertNotIn("forbidden", "".join(run for run, _ in dom.paragraphs[0].runs))
        self.assertNotIn("private", dom.paragraphs[0].text)

    def test_editable_paragraph_in_mixed_blocks_preserves_other_owners(self) -> None:
        heading = '<!-- wp:heading --><h2>Original heading</h2><!-- /wp:heading -->\n'
        text = "Compare bore finishes."
        para = "<!-- wp:paragraph --><p>" + text + "</p><!-- /wp:paragraph -->"
        raw = heading + para + "\n<!-- wp:query /-->"
        self.assertEqual(wrap_phrase(raw, text, "bore finishes", "/f/"),
                         raw.replace("bore finishes", '<a href="/f/">bore finishes</a>'))
        with self.assertRaises(ValueError):
            wrap_phrase("<!-- wp:query -->" + para + "<!-- /wp:query -->", text, "bore finishes", "/f/")
        bound = para.replace("wp:paragraph -->", 'wp:paragraph {"metadata":{"bindings":{}}} -->', 1)
        with self.assertRaises(ValueError):
            wrap_phrase(bound, text, "bore finishes", "/f/")

    def test_robots_and_agent_specific_directives(self) -> None:
        rules = RobotsAccess(["User-agent: *", "Disallow: /", "User-agent: InternalLinkReview",
                              "Disallow: /secret*", "Allow: /secret/public$", "Crawl-delay: 0.5"])
        self.assertFalse(rules.allows(self.site.home + "secret/other"))
        self.assertTrue(rules.allows(self.site.home + "secret/public"))
        self.assertFalse(rules.allows(self.site.home + "secret/public/"))
        self.assertTrue(rules.allows(self.site.home + "public"))
        self.assertEqual(rules.delay, 0.5)
        self.assertEqual(header_robots(["bingbot: noindex, nofollow", "googlebot: nofollow"]), "nofollow")

    def test_incomplete_snapshots_preserve_unknown(self) -> None:
        (self.root / "source.html").write_text(html("Home", '<a href="/missing/">Unseen</a>'))
        capture = self.root / "capture.json"
        capture.write_text(json.dumps({"site": self.site.home, "pages": [
            {"url": "/", "status": 200, "html_file": "source.html"}, {"url": "/gone/", "status": 404}]}))
        pages, unvisited = read_snapshots(self.site, capture, [self.target], 1)
        self.assertEqual(list(pages), [self.site.home])
        self.assertEqual(unvisited, {self.target, self.site.home + "missing/", self.site.home + "gone/"})

    def cycle_fixture(self) -> str:
        (self.root / "source.html").write_text(html("Bore guide", "<p>Choose precision honing for this bore.</p>"))
        (self.root / "target.html").write_text(html("Precision honing", "<p>Abrasive grades.</p>"))
        (self.root / "other.html").write_text(html("Materials", '<nav><a href="/bore-guide/">Guide</a></nav>'))
        manifest = {"site": self.site.home, "captured_at": "2026-01-01T08:00:00+08:00", "pages": [
            {"url": self.source, "status": 200, "html_file": "source.html"},
            {"url": self.target, "status": 200, "html_file": "target.html"},
            {"url": "/materials/", "status": 200, "html_file": "other.html"}]}
        (self.root / "capture.json").write_text(json.dumps(manifest))
        result = self.cli("scan", self.site.home, "--snapshots", "capture.json", "--out", "round1")
        self.assertEqual(result.returncode, 0, result.stderr)
        audit = document(self.root / "round1/audit.json")
        self.assertEqual(audit["observed_at"], "2026-01-01T00:00:00+00:00")
        return str(rows(audit["suggestions"])[0]["id"])

    def test_partial_cycles_verify_and_restore_one_link(self) -> None:
        entry = self.cycle_fixture()
        path = self.root / "capture.json"
        data = document(path)
        data["pages"] = rows(data["pages"])[:2]
        del data["captured_at"]
        path.write_text(json.dumps(data))
        src = self.root / "source.html"
        original = src.read_text()
        src.write_text(original.replace("precision honing", '<a href="/precision-honing/">precision honing</a>'))
        cmd = ("scan", self.site.home, "--snapshots", "capture.json", "--focus", self.target)
        result = self.cli(*cmd, "--previous", "round1/audit.json", "--out", "round2")
        self.assertEqual(result.returncode, 0, result.stderr)
        cycle = document(self.root / "round2/cycle.json")
        self.assertEqual(cycle["not_rechecked"], [self.site.home + "materials/"])
        self.assertEqual(cycle["previous_now_observed_exact"], [entry])
        self.assertEqual(cycle["links_lost"], [])
        self.assertEqual(rows(cycle["links_added"])[0]["position"], "paragraph")
        self.assertIsNone(cycle["after"])
        self.assertTrue(cycle["focus_changed"])
        src.write_text(original)
        (self.root / "ledger.json").write_text(json.dumps({"site": self.site.home, "preview": False,
                                             "decisions": [{"id": entry, "status": "verified"}]}))
        result = self.cli(*cmd, "--previous", "round2/audit.json", "--decisions", "ledger.json", "--out", "round3")
        self.assertEqual(result.returncode, 0, result.stderr)
        after = document(self.root / "round3/cycle.json")
        self.assertEqual(after["previously_verified_reappeared"], [entry])
        self.assertEqual(rows(after["links_lost"])[0]["sources"], [self.source])
        self.assertIn(entry, (self.root / "round3/cycle.md").read_text(encoding="utf-8"))

    def test_disappearing_candidates_are_not_proof(self) -> None:
        entry = self.cycle_fixture()
        templates = [
            '<p><a href="/precision-honing/">precision honing</a> is in another sentence.</p>',
            '<p>Choose <a href="/precision-honing/?utm_source=demo">precision honing</a> for this bore.</p>',
            '<p>Choose <a href="/precision-honing/" rel="nofollow">precision honing</a> for this bore.</p>',
            '<p>Choose <a href="/precision-honing/">precision honing</a> for this bore.</p>' * 2,
            '<p>Choose <a href="/precision-honing/">precision honing</a> for this bore.</p>'
            '<p>Choose precision honing for this bore.</p>',
        ]
        for i, markup in enumerate(templates):
            with self.subTest(i=i):
                (self.root / "source.html").write_text(html("Bore guide", markup))
                result = self.cli("scan", self.site.home, "--snapshots", "capture.json",
                                  "--previous", "round1/audit.json", "--out", f"round2-{i}")
                self.assertEqual(result.returncode, 0, result.stderr)
                cycle = document(self.root / f"round2-{i}/cycle.json")
                self.assertFalse(cycle["previous_now_observed_exact"])
                self.assertEqual(cycle["previous_no_longer_proposed_without_proof"], [entry])

    def test_http_scan_prepare_and_verify_unique_paragraph(self) -> None:
        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=self.root))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        origin = f"http://127.0.0.1:{server.server_port}"
        paragraph = "<p>Choose precision honing for this bore.</p>"
        source = self.root / "index.html"
        target = self.root / "honing.html"
        field = self.root / "field.html"
        field.write_text(paragraph, encoding="utf-8")
        source.write_text(html("Bore guide", paragraph), encoding="utf-8")
        target.write_text(html("Precision honing", "<p>Abrasive grades.</p>"), encoding="utf-8")
        (self.root / "robots.txt").write_text(f"User-agent: *\nSitemap: {origin}/sitemap.xml\n", encoding="utf-8")
        (self.root / "sitemap.xml").write_text(f"<urlset><url><loc>{origin}/honing.html</loc></url></urlset>", encoding="utf-8")
        scanned = self.cli("scan", origin + "/", "--out", "before")
        self.assertEqual(scanned.returncode, 0, scanned.stderr)
        audit_path = self.root / "before/audit.json"
        options = rows(document(audit_path)["suggestions"])
        self.assertEqual([(s["target"], s["kind"]) for s in options], [(origin + "/honing.html", "existing-phrase")])
        selection = ("--audit", str(audit_path), "--id", str(options[0]["id"]))

        prepared = self.cli("prepare", *selection, "--field", "field.html", "--out", "changed.html")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        changed = (self.root / "changed.html").read_text(encoding="utf-8")
        source.write_text(html("Bore guide", changed), encoding="utf-8")
        verified = self.cli("verify", *selection)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertTrue(json.loads(verified.stdout)["front_end_match"])

        source.write_text(html("Bore guide", changed + paragraph), encoding="utf-8")
        ambiguous = self.cli("verify", *selection)
        self.assertEqual(ambiguous.returncode, 1, ambiguous.stderr)
        self.assertEqual(json.loads(ambiguous.stdout)["matching_source_paragraphs"], 2)

    def test_decisions_and_old_baselines(self) -> None:
        entry = self.cycle_fixture()
        data = document(self.root / "round1/audit.json")
        old = {**data}
        old["pages"] = [{k: v for k, v in p.items() if k not in {"copy_hash", "duplicate_paragraph_hashes"}}
                        for p in rows(data["pages"])]
        del old["targets"]
        for status in ("defer", "skip"):
            result = compare(old, data, {entry: {"status": status}})
            self.assertEqual(result["deferred_or_skipped"], [entry])
            self.assertEqual(result["backlog"], [])
            self.assertEqual(result["without_prior_copy_hash"], 3)
            self.assertIsNone(result["targets_changed"])
        self.assertEqual(compare(data, data, {})["backlog"], [entry])
        self.assertTrue(new_review_allowed({"status": "defer", "review_after": "2000-01-01"}))
        self.assertFalse(new_review_allowed({"status": "defer", "review_after": "2999-01-01"}))
        for bad in ({**data, "site": "https://other.test/"}, {**data, "preview": True}):
            with self.assertRaises(ValueError):
                compare(bad, data, {})
        ledger = self.root / "ledger.json"
        ledger.write_text(json.dumps({"site": self.site.home, "preview": True, "decisions": []}))
        with self.assertRaises(ValueError):
            decisions(ledger, self.site, False)

    def test_owner_alias_and_parameterized_actions(self) -> None:
        self.cycle_fixture()
        (self.root / "other.html").write_text(html("Materials", '<div class="article-grid"><article>'
            '<a href="/bore-guide/"><p>Read bore guide</p></a></article></div>'
            '<a href="/quote/?model=private-value&amp;intent=sample">Ask about this model</a>'))
        data = {"schema": "wp-link-owners/1", "site": self.site.home, "menu_locations": {"primary": 7},
                "objects": [{"url": self.target, "kind": "post", "type": "starter_category", "id": 3,
                             "template": "default", "field_groups": ["group_content"]},
                            {"url": self.target, "kind": "term", "type": "product_collection", "id": 4}],
                "groups": {"group_content": {"label": "Guide", "fields": [{"path": "detail.body", "type": "wysiwyg"}]}}}
        (self.root / "owners.json").write_text(json.dumps(data))
        result = self.cli("scan", self.site.home, "--snapshots", "capture.json", "--owners", "owners.json", "--out", "owners")
        self.assertEqual(result.returncode, 0, result.stderr)
        audit = document(self.root / "owners/audit.json")
        self.assertEqual(rows(audit["parameter_links"])[0]["parameters"], ["intent", "model"])
        self.assertNotIn("private-value", json.dumps(audit))
        self.assertEqual(rows(audit["edges"])[0]["zone"], "listing")
        mapping = (self.root / "owners/page-map.md").read_text(encoding="utf-8")
        for token in ("#3", "#4", "detail.body", "primary", "Guide"):
            self.assertIn(token, mapping)


if __name__ == "__main__":
    unittest.main()
