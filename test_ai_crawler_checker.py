"""Tests for ai_crawler_checker. Run with:  python -m unittest -v"""
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ai_crawler_checker as ac


def allowed(robots, token, path="/"):
    rules, _ = ac.rules_for(ac.parse_robots(robots), token)
    return ac.is_allowed(rules, path)[0]


class RobotsTests(unittest.TestCase):
    def test_named_group_beats_star(self):
        txt = "User-agent: *\nDisallow: /\n\nUser-agent: GPTBot\nAllow: /\n"
        self.assertTrue(allowed(txt, "GPTBot"))
        self.assertFalse(allowed(txt, "ClaudeBot"))

    def test_case_insensitive_token(self):
        self.assertFalse(allowed("user-agent: gptbot\ndisallow: /", "GPTBot"))

    def test_consecutive_agents_share_rules(self):
        txt = "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n"
        self.assertFalse(allowed(txt, "GPTBot"))
        self.assertFalse(allowed(txt, "CCBot"))
        self.assertTrue(allowed(txt, "PerplexityBot"))

    def test_rules_after_new_agent_start_new_group(self):
        txt = "User-agent: GPTBot\nDisallow: /\nUser-agent: ClaudeBot\nDisallow: /private/\n"
        self.assertFalse(allowed(txt, "GPTBot", "/blog/"))
        self.assertTrue(allowed(txt, "ClaudeBot", "/blog/"))
        self.assertFalse(allowed(txt, "ClaudeBot", "/private/x"))

    def test_longest_match_and_tie(self):
        txt = "User-agent: *\nDisallow: /blog/\nAllow: /blog/public/\n"
        self.assertFalse(allowed(txt, "x", "/blog/secret"))
        self.assertTrue(allowed(txt, "x", "/blog/public/post"))
        tie = "User-agent: *\nDisallow: /page\nAllow: /page\n"
        self.assertTrue(allowed(tie, "x", "/page"))

    def test_wildcards_and_end_anchor(self):
        txt = "User-agent: *\nDisallow: /*.pdf$\nDisallow: /*?print=\n"
        self.assertFalse(allowed(txt, "x", "/files/report.pdf"))
        self.assertTrue(allowed(txt, "x", "/files/report.pdf.html"))
        self.assertFalse(allowed(txt, "x", "/post?print=1"))

    def test_empty_disallow_and_comments_and_bom(self):
        txt = "\ufeff# hello\nUser-agent: *  # all\nDisallow:\n"
        self.assertTrue(allowed(txt, "GPTBot"))

    def test_merged_groups_for_same_agent(self):
        txt = "User-agent: GPTBot\nDisallow: /a/\n\nUser-agent: GPTBot\nDisallow: /b/\n"
        self.assertFalse(allowed(txt, "GPTBot", "/a/1"))
        self.assertFalse(allowed(txt, "GPTBot", "/b/1"))

    def test_shared_training_preference_group(self):
        txt = "User-Agent: __usage_ai-training\nDisallow: /\n"
        self.assertFalse(allowed(txt, "__usage_ai-training"))
        self.assertTrue(allowed(txt, "GPTBot"))

    def test_robots_txt_itself_always_allowed(self):
        self.assertTrue(allowed("User-agent: *\nDisallow: /", "x", "/robots.txt"))


class SignalTests(unittest.TestCase):
    def test_meta_and_header_directives(self):
        html = ('<meta name="robots" content="max-snippet:0, noarchive">'
                '<meta name="Bingbot" content="ai-grounding:disallow">'
                '<meta name="description" content="noindex">')
        sig = ac.page_signals(html, {"x-robots-tag": ["bingbot: ai-training:disallow", "noindex"]})
        got = {(s["source"], s["applies_to"], s["directive"]) for s in sig}
        self.assertIn(("meta", "robots", "max-snippet:0"), got)
        self.assertIn(("meta", "robots", "noarchive"), got)
        self.assertIn(("meta", "bingbot", "ai-grounding:disallow"), got)
        self.assertIn(("X-Robots-Tag", "bingbot", "ai-training:disallow"), got)
        self.assertIn(("X-Robots-Tag", "all", "noindex"), got)
        self.assertFalse(any(s["applies_to"] == "description" for s in sig))

    def test_noai_is_flagged_as_non_standard(self):
        sig = ac.page_signals('<meta name="robots" content="noai, noimageai">', {})
        self.assertEqual(len(sig), 2)
        self.assertTrue(all("Not a recognised standard" in s["meaning"] for s in sig))


ROBOTS = "User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n\nUser-agent: PerplexityBot\nDisallow: /members/\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        ua = self.headers.get("User-Agent", "")
        if self.path == "/robots.txt":
            body, code, ctype = ROBOTS, 200, "text/plain"
        elif self.path == "/llms.txt":
            body, code, ctype = "# Example\n> A test site\n", 200, "text/plain"
        elif "GPTBot" in ua:
            body, code, ctype = "Forbidden", 403, "text/plain"
        else:
            body = '<html><head><meta name="robots" content="nosnippet"></head><body>Hi</body></html>'
            code, ctype = 200, "text/html; charset=utf-8"
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if self.path.startswith("/members/"):
            self.send_header("X-Robots-Tag", "noindex")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def bot(self, report, token):
        return next(b for b in report.bots if b.token == token)

    def test_full_check(self):
        r = ac.check_site(self.base + "/members/page", ua_test=True)
        self.assertEqual(r.robots_status, 200)
        self.assertFalse(self.bot(r, "GPTBot").allowed_page)
        self.assertEqual(self.bot(r, "GPTBot").matched, "token")
        self.assertTrue(self.bot(r, "ClaudeBot").allowed_page)
        self.assertEqual(self.bot(r, "ClaudeBot").matched, "*")
        perp = self.bot(r, "PerplexityBot")
        self.assertTrue(perp.allowed_site)
        self.assertFalse(perp.allowed_page)
        self.assertIn("Disallow: /members/", perp.rule)
        self.assertEqual(self.bot(r, "GPTBot").ua_status, 403)
        self.assertEqual(self.bot(r, "ClaudeBot").ua_status, 200)
        self.assertTrue(r.llms_txt)
        directives = {s["directive"] for s in r.signals}
        self.assertIn("nosnippet", directives)
        self.assertIn("noindex", directives)
        self.assertIn("PerplexityBot", r.blocked("ai-search"))

    def test_outputs_and_cli(self):
        r = ac.check_site(self.base + "/")
        buf = io.StringIO()
        ac.write_csv([r], buf)
        self.assertIn("GPTBot", buf.getvalue())
        buf = io.StringIO()
        ac.write_json([r], buf)
        self.assertEqual(json.loads(buf.getvalue())[0]["robots_status"], 200)
        out = io.StringIO()
        ac.print_report(r, ac.load_bots()["groups"], out)
        self.assertIn("Training opt-outs in place: GPTBot, CCBot", out.getvalue())
        self.assertEqual(ac.main([self.base + "/"]), 0)

    def test_bots_file_is_well_formed(self):
        data = ac.load_bots()
        tokens = [b["token"] for b in data["bots"]]
        self.assertEqual(len(tokens), len(set(tokens)))
        for b in data["bots"]:
            self.assertIn(b["group"], data["groups"])
            self.assertTrue(b["note"])


if __name__ == "__main__":
    unittest.main()
