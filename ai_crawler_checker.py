#!/usr/bin/env python3
"""AI crawler checker.

Shows which AI crawlers (GPTBot, ClaudeBot, PerplexityBot, Google-Extended and
more) can access a site, by reading robots.txt the way RFC 9309 describes and by
checking the page for robots meta tags and X-Robots-Tag headers that limit AI use.

    python ai_crawler_checker.py https://example.com/
    python ai_crawler_checker.py https://example.com/blog/post/ --ua-test
    python ai_crawler_checker.py --input sites.txt -o report.csv

https://github.com/syedbaqarrizvi/ai-crawler-checker
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit

import requests

__version__ = "1.0.0"

USER_AGENT = (
    "Mozilla/5.0 (compatible; AICrawlerChecker/%s; "
    "+https://baqarrizvi.net/tools/ai-crawler-checker/)" % __version__
)
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
BOTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bots.json")


def load_bots(path: str = BOTS_PATH) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ---------- robots.txt (RFC 9309) ----------

@dataclass
class Rule:
    allow: bool
    path: str
    line: int

    def text(self) -> str:
        return f"{'Allow' if self.allow else 'Disallow'}: {self.path} (line {self.line})"


@dataclass
class Group:
    agents: list[str]
    rules: list[Rule] = field(default_factory=list)


def parse_robots(text: str) -> list[Group]:
    """Split robots.txt into groups. Consecutive user-agent lines share one group."""
    groups: list[Group] = []
    current: Group | None = None
    last_was_agent = False
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if current is None or not last_was_agent:
                current = Group(agents=[])
                groups.append(current)
            current.agents.append(value.lower())
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if current is None:
                continue
            if key == "disallow" and value == "":
                continue  # "Disallow:" with no path allows everything
            current.rules.append(Rule(key == "allow", value, n))
        else:
            last_was_agent = False if key not in ("sitemap",) else last_was_agent
    return groups


def rules_for(groups: list[Group], token: str) -> tuple[list[Rule], str | None]:
    """Rules that apply to a crawler token, and which group matched ('token', '*' or None)."""
    t = token.lower()
    named = [g for g in groups if any(a.split("/")[0].strip() == t for a in g.agents)]
    if named:
        return [r for g in named for r in g.rules], "token"
    star = [g for g in groups if "*" in g.agents]
    if star:
        return [r for g in star for r in g.rules], "*"
    return [], None


def _pattern(path: str) -> re.Pattern:
    anchored = path.endswith("$")
    body = path[:-1] if anchored else path
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""))


def is_allowed(rules: list[Rule], path: str) -> tuple[bool, Rule | None]:
    """Longest matching rule wins; on a tie, Allow wins. No match means allowed."""
    best: Rule | None = None
    for r in rules:
        if r.path and _pattern(r.path).match(path):
            if best is None or len(r.path) > len(best.path) or (len(r.path) == len(best.path) and r.allow and not best.allow):
                best = r
    if path == "/robots.txt":
        return True, None
    return (best.allow if best else True), best


# ---------- page signals ----------

DIRECTIVE_KEYS = {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after",
                  "ai-training", "ai-grounding"}
MEANINGS = {
    "noindex": "Keeps the page out of search results, and so out of AI answers built on search, such as AI Overviews.",
    "none": "Same as noindex, nofollow: the page is kept out of search and search-based AI answers.",
    "nosnippet": "Google will not use the page's text in snippets, AI Overviews or AI Mode.",
    "max-snippet:0": "Same effect as nosnippet for Google's snippets and AI features.",
    "noarchive": "Bing currently treats this as limiting use in AI answers; its new AI preferences replace it from 1 March 2027.",
    "nocache": "Bing currently treats this as limiting use in AI answers; its new AI preferences replace it from 1 March 2027.",
    "noai": "Not a recognised standard: the major AI providers do not document support for it.",
    "noimageai": "Not a recognised standard: the major AI providers do not document support for it.",
    "ai-training:disallow": "Bing: content must not be used to train generative AI models.",
    "ai-grounding:disallow": "Bing: content must not be used to ground AI answers such as Copilot.",
    "ai-grounding:disallowextended": "Bing: grounding allowed in Microsoft's own products only, not third-party services.",
}


class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.metas: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if a.get("name") and "content" in a:
            self.metas.append((a["name"].strip().lower(), a["content"]))


def _split_directives(value: str) -> list[str]:
    return [d.strip().lower().replace(" ", "") for d in value.split(",") if d.strip()]


def page_signals(html: str, headers: dict) -> list[dict]:
    """Robots directives that affect search or AI use, from meta tags and X-Robots-Tag."""
    found: list[dict] = []
    known_agents = {"robots", "googlebot", "bingbot", "gptbot", "claudebot", "perplexitybot", "google-extended",
                    "oai-searchbot", "applebot", "ccbot"}

    def add(source: str, agent: str, directive: str) -> None:
        base = directive if directive in MEANINGS else directive.split(":")[0]
        meaning = MEANINGS.get(directive) or MEANINGS.get(base)
        if meaning:
            found.append({"source": source, "applies_to": agent, "directive": directive, "meaning": meaning})

    p = _MetaParser()
    p.feed(html or "")
    for name, content in p.metas:
        if name in known_agents:
            for d in _split_directives(content):
                add("meta", name, d)
    values = headers.get("x-robots-tag", [])
    for value in values if isinstance(values, list) else [values]:
        agent = "all"
        head = value.split(":", 1)
        if len(head) == 2 and head[0].strip().lower() not in DIRECTIVE_KEYS and " " not in head[0].strip() and "," not in head[0]:
            agent, value = head[0].strip().lower(), head[1]
        for d in _split_directives(value):
            add("X-Robots-Tag", agent, d)
    return found


# ---------- checking a site ----------

@dataclass
class BotResult:
    token: str
    company: str
    group: str
    allowed_site: bool
    allowed_page: bool
    matched: str | None
    rule: str | None
    note: str
    ua_status: int | None = None


@dataclass
class Report:
    url: str
    robots_url: str = ""
    robots_status: int | None = None
    robots_note: str = ""
    bots: list[BotResult] = field(default_factory=list)
    signals: list[dict] = field(default_factory=list)
    page_status: int | None = None
    llms_txt: bool | None = None
    browser_status: int | None = None
    error: str | None = None

    def blocked(self, group: str) -> list[str]:
        return [b.token for b in self.bots if b.group == group and not b.allowed_page]


def _origin(url: str) -> tuple[str, str]:
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return urlunsplit((parts.scheme, parts.netloc, "", "", "")), path


def check_site(url: str, session: requests.Session | None = None, bots: dict | None = None,
               ua_test: bool = False, timeout: float = 15.0) -> Report:
    session = session or new_session()
    bots = bots or load_bots()
    origin, path = _origin(url)
    report = Report(url=origin + path, robots_url=origin + "/robots.txt")

    try:
        r = session.get(report.robots_url, timeout=timeout)
        report.robots_status = r.status_code
        if r.status_code >= 500:
            groups = [Group(agents=["*"], rules=[Rule(False, "/", 0)])]
            report.robots_note = "robots.txt returned a server error. Crawlers such as Googlebot treat this as 'do not crawl anything' until it is fixed."
        elif r.status_code >= 400:
            groups = []
            report.robots_note = "No robots.txt found, so every crawler is allowed."
        else:
            groups = parse_robots(r.text)
    except requests.RequestException as exc:
        report.error = f"Could not fetch robots.txt ({type(exc).__name__})"
        return report

    for b in bots["bots"]:
        rules, matched = rules_for(groups, b["token"])
        site_ok, _ = is_allowed(rules, "/")
        page_ok, rule = is_allowed(rules, path)
        report.bots.append(BotResult(b["token"], b["company"], b["group"], site_ok, page_ok,
                                     matched, rule.text() if rule else None, b["note"]))

    try:
        page = session.get(report.url, timeout=timeout, headers={"User-Agent": BROWSER_UA})
        report.page_status = page.status_code
        report.browser_status = page.status_code
        xrt = page.raw.headers.getlist("X-Robots-Tag") if hasattr(page.raw.headers, "getlist") else \
            ([page.headers["X-Robots-Tag"]] if "X-Robots-Tag" in page.headers else [])
        report.signals = page_signals(page.text if "html" in page.headers.get("Content-Type", "") else "",
                                      {"x-robots-tag": xrt})
    except requests.RequestException:
        pass

    try:
        lt = session.get(origin + "/llms.txt", timeout=timeout)
        report.llms_txt = lt.status_code == 200 and "<html" not in lt.text[:500].lower()
    except requests.RequestException:
        report.llms_txt = None

    if ua_test:
        for res, b in zip(report.bots, bots["bots"]):
            if b.get("ua"):
                try:
                    res.ua_status = session.get(report.url, timeout=timeout, headers={"User-Agent": b["ua"]},
                                                allow_redirects=True).status_code
                except requests.RequestException:
                    res.ua_status = 0
    return report


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


# ---------- output ----------

def print_report(r: Report, groups: dict, fh=sys.stdout) -> None:
    print(f"\n{r.url}", file=fh)
    if r.error:
        print(f"  {r.error}", file=fh)
        return
    print(f"  robots.txt: HTTP {r.robots_status}" + (f"  ({r.robots_note})" if r.robots_note else ""), file=fh)
    for g, label in groups.items():
        rows = [b for b in r.bots if b.group == g]
        if not rows:
            continue
        print(f"\n  {label}", file=fh)
        for b in rows:
            state = "allowed" if b.allowed_page else "BLOCKED"
            if b.allowed_page and not b.allowed_site:
                state = "allowed here (blocked at /)"
            how = b.rule or ("no matching rule" if b.matched else "no rules for this crawler")
            via = {"token": "own group", "*": "User-agent: *", None: "default"}[b.matched]
            extra = ""
            if b.ua_status is not None and r.browser_status and b.ua_status != r.browser_status:
                extra = f"  [server answered HTTP {b.ua_status} to this crawler's user agent vs {r.browser_status} for a browser]"
            print(f"    {b.token:<20} {b.company:<14} {state:<9} via {via}: {how}{extra}", file=fh)
    if r.signals:
        print("\n  Page-level signals", file=fh)
        for s in r.signals:
            print(f"    {s['source']} ({s['applies_to']}): {s['directive']} - {s['meaning']}", file=fh)
    print(f"\n  llms.txt: {'found' if r.llms_txt else 'not found'}", file=fh)
    ai_search = r.blocked("ai-search") + r.blocked("user")
    if r.blocked("search"):
        print(f"  WARNING: search engine crawlers blocked: {', '.join(r.blocked('search'))}", file=fh)
    if ai_search:
        print(f"  GEO: blocked AI search/answer crawlers ({', '.join(ai_search)}) reduce your chance of being cited in AI answers.", file=fh)
    if r.blocked("training"):
        print(f"  Training opt-outs in place: {', '.join(r.blocked('training'))}", file=fh)


def write_csv(reports: list[Report], fh) -> None:
    w = csv.writer(fh)
    w.writerow(["url", "robots_status", "crawler", "company", "group", "allowed", "matched_group", "rule", "ua_status"])
    for r in reports:
        if r.error:
            w.writerow([r.url, "", "", "", "", "", "", r.error, ""])
        for b in r.bots:
            w.writerow([r.url, r.robots_status, b.token, b.company, b.group, "yes" if b.allowed_page else "no",
                        b.matched or "", b.rule or "", b.ua_status if b.ua_status is not None else ""])


def write_json(reports: list[Report], fh) -> None:
    json.dump([{
        "url": r.url, "robots_status": r.robots_status, "robots_note": r.robots_note, "error": r.error,
        "page_status": r.page_status, "llms_txt": r.llms_txt, "signals": r.signals,
        "crawlers": [b.__dict__ for b in r.bots],
    } for r in reports], fh, indent=2)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check which AI crawlers can access a site (robots.txt, meta tags, X-Robots-Tag).")
    p.add_argument("urls", nargs="*", help="site or page URLs")
    p.add_argument("-i", "--input", help="text file with one URL per line")
    p.add_argument("-o", "--output", help="save results as .csv or .json")
    p.add_argument("--ua-test", action="store_true",
                   help="also request the page with each crawler's user agent to spot server or CDN blocking")
    p.add_argument("--timeout", type=float, default=15.0)
    p.add_argument("--version", action="version", version=__version__)
    args = p.parse_args(argv)

    urls = list(args.urls)
    if args.input:
        with open(args.input, encoding="utf-8") as fh:
            urls += [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    if not urls:
        p.error("give at least one URL or --input")

    bots = load_bots()
    session = new_session()
    reports = [check_site(u, session, bots, args.ua_test, args.timeout) for u in dict.fromkeys(urls)]
    if args.output:
        with open(args.output, "w", newline="", encoding="utf-8") as fh:
            (write_json if args.output.lower().endswith(".json") else write_csv)(reports, fh)
        print(f"Saved {len(reports)} sites to {args.output}", file=sys.stderr)
    for r in reports:
        print_report(r, bots["groups"], sys.stdout if not args.output else sys.stderr)
    return 1 if any(r.error or r.blocked("search") for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
