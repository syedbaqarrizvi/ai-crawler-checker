# AI Crawler Checker

**A free Python script that shows which AI crawlers can access your site: GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot, Google-Extended, Applebot-Extended, CCBot and more.** It reads robots.txt the way the official standard (RFC 9309) describes, checks the page for robots meta tags and `X-Robots-Tag` headers that limit AI use, and can test whether your server or CDN blocks AI crawlers before robots.txt even matters.

Built for generative engine optimisation (GEO): to be cited in ChatGPT, Claude, Perplexity or Google's AI features, the right crawlers have to be able to read your pages.

**Try it in your browser first:** [AI Crawler Checker on baqarrizvi.net](https://baqarrizvi.net/tools/ai-crawler-checker/)

```
$ python ai_crawler_checker.py https://example.com/blog/post/ --ua-test

https://example.com/blog/post/
  robots.txt: HTTP 200

  AI model training
    GPTBot               OpenAI         BLOCKED   via own group: Disallow: / (line 5)
    ClaudeBot            Anthropic      allowed   via User-agent: *: no matching rule
  AI search and answers
    OAI-SearchBot        OpenAI         allowed   via User-agent: *: no matching rule
    PerplexityBot        Perplexity     allowed   via User-agent: *: no matching rule  [server answered HTTP 403 to this crawler's user agent vs 200 for a browser]
  ...
  GEO: blocked AI search/answer crawlers (...) reduce your chance of being cited in AI answers.
```

## Why this matters

AI crawlers do different jobs, and blocking the wrong one has very different results:

| Group | Examples | If you block it |
|---|---|---|
| AI model training | GPTBot, ClaudeBot, Google-Extended, Applebot-Extended, CCBot | Your content is not used to train that company's models. Usually no effect on AI search visibility |
| AI search and answers | OAI-SearchBot, Claude-SearchBot, PerplexityBot, DuckAssistBot | You can disappear from that AI's search answers and citations |
| Fetches a user asked for | ChatGPT-User, Claude-User, Perplexity-User | The assistant may not be able to open your page when someone asks about it. Some providers say these fetches may not follow robots.txt |
| Search engines | Googlebot, Bingbot, Applebot | You drop out of search, including Google's AI Overviews and AI Mode and Bing's Copilot answers |

A common mistake is blocking everything AI-related "to be safe", which also removes the site from AI answers. Another is a CDN or firewall rule that blocks AI crawlers even though robots.txt allows them. This script finds both.

The full list, with each provider's own description and documentation link, is in [`bots.json`](bots.json).

## What it checks

- **robots.txt, per crawler.** Uses each crawler's own group when there is one, otherwise `User-agent: *`, with longest-match rule priority, `*` and `$` wildcards, and merged groups, as RFC 9309 describes. It shows the exact rule and line that decided each result, both for the whole site and for the page you gave.
- **Shared AI training preference.** The new `User-agent: __usage_ai-training` group from the IETF AI Preferences draft.
- **Page-level signals.** `noindex`, `nosnippet` and `max-snippet:0` (which Google applies to AI Overviews and AI Mode), Bing's `noarchive`/`nocache` and its new `ai-training` and `ai-grounding` preferences, and non-standard tags such as `noai`, flagged as not recognised by the major providers.
- **llms.txt.** Whether the site has one.
- **Server or CDN blocking** (`--ua-test`). Requests the page with each crawler's user agent and compares the response with a normal browser request. A 403 for one crawler usually means a firewall or bot-protection rule. Some CDNs also check crawler IP addresses, so treat this as a strong hint rather than proof.

## Install

Python 3.10 or newer.

```bash
git clone https://github.com/syedbaqarrizvi/ai-crawler-checker.git
cd ai-crawler-checker
pip install -r requirements.txt
```

## Usage

```bash
# A site or a specific page
python ai_crawler_checker.py https://example.com/
python ai_crawler_checker.py https://example.com/blog/post/

# Also test for server or CDN blocking
python ai_crawler_checker.py https://example.com/ --ua-test

# Several sites, saved as CSV (one row per crawler) or JSON
python ai_crawler_checker.py --input sites.txt -o ai-crawlers.csv
```

The script exits with code `1` if robots.txt could not be fetched or a search engine crawler is blocked.

## Keeping the list current

AI companies add and rename crawlers regularly. Each entry in `bots.json` links to the provider's own documentation; pull requests that add a crawler should include that link.

## Run the tests

```bash
python -m unittest -v
```

## Need help with GEO?

I'm Baqar Rizvi, a Senior SEO & GEO Manager in Dubai. I help brands get found and cited in ChatGPT, Gemini, Perplexity and Google's AI search. See my [GEO services](https://baqarrizvi.net/geo-manager-dubai/) or the rest of [my free SEO and GEO tools](https://baqarrizvi.net/tools/).

## Licence

MIT. See [LICENSE](LICENSE).
