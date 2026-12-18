"""The web tool: search the web and fetch page content, free first, Exa as fallback.

Search uses DuckDuckGo HTML (free, no key) first, then Exa when it finds nothing or fails.
Fetch uses a plain GET + HTML strip (free) first, then Exa contents when the page is hard to read.
Exa is reached over its API with the key in EXA_API_KEY of the .env.
"""

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from core import config

from extensions.tools import Result, tool

EXA = "https://api.exa.ai"
UA = "a0lite-web/1.0"
TIMEOUT = 60
MAX_TEXT = 12000  # characters of page text the model gets


def key() -> str:
    """The Exa API key from the environment, or empty."""
    return config.resolve("$EXA_API_KEY")


def _post(url: str, body: dict) -> dict:
    """POST JSON to `url` with the Exa key, return the parsed reply."""
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if k := key():
        headers["Authorization"] = f"Bearer {k}"
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data, headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as reply:
        return json.load(reply)


def _get(url: str, headers: dict | None = None) -> str:
    """GET `url`, return the body as text."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as reply:
        return reply.read().decode(errors="replace")


def _strip(text: str, limit: int = MAX_TEXT) -> str:
    """Collapse whitespace and cut to `limit`."""
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _ddg(query: str, num: int) -> list[dict]:
    """Search DuckDuckGo HTML, return results as {title, url, snippet}."""
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    page = _get(url)
    results = []
    for block in re.findall(r'<div class="result[^"]*">(.*?)</div>\s*</div>', page, re.S)[:num]:
        link = re.search(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        href = html.unescape(link.group(1))
        if href.startswith("//duckduckgo.com/l/?uddg="):
            href = urllib.parse.unquote(href.split("uddg=", 1)[1].split("&", 1)[0])
        title = _strip(html.unescape(re.sub(r"<[^>]+>", "", link.group(2))))
        snippet = ""
        if snip := re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S):
            snippet = _strip(html.unescape(re.sub(r"<[^>]+>", "", snip.group(1))))
        results.append({"title": title, "url": href, "snippet": snippet})
    return results


def _exa_search(query: str, num: int) -> list[dict]:
    """Search through Exa, return results as {title, url, snippet}."""
    data = _post(f"{EXA}/search", {"query": query, "numResults": num})
    out = []
    for r in data.get("results", []):
        snippet = r.get("text", "")
        if not snippet and isinstance(r.get("highlights"), list):
            snippet = r.get("highlights", [""])[0]
        out.append({"title": r.get("title", ""), "url": r.get("url", ""), "snippet": _strip(snippet)})
    return out


def _exa_fetch(url: str, limit: int) -> str:
    """Fetch a page's readable text through Exa contents."""
    data = _post(f"{EXA}/contents", {"urls": [url], "text": {"maxCharacters": limit}})
    results = data.get("results", [])
    if not results:
        return ""
    text = results[0].get("text", "")
    title = results[0].get("title", "")
    return f"# {title}\n\n{_strip(text, limit)}" if title else _strip(text, limit)


def _plain_fetch(url: str, limit: int) -> str:
    """Fetch a page with a plain GET and strip the HTML."""
    page = _get(url)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return _strip(html.unescape(text), limit)


@tool("web_search", "Search the web for sources or answers. Returns ranked results with title, URL and snippet. Use for research, news, docs, forums.", {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "The search query."},
        "num_results": {"type": "integer", "description": "How many results, default 5, max 10."},
    },
    "required": ["query"],
})
async def web_search(query: str = "", num_results: int = 5) -> str | Result:
    """Search the web, free (DuckDuckGo) first, Exa as fallback."""
    num_results = max(1, min(int(num_results or 5), 10))
    if not query.strip():
        return Result("web_search needs a query.", False)
    results = []
    try:
        results = _ddg(query, num_results)
    except Exception as e:
        results = []
    if not results and key():
        try:
            results = _exa_search(query, num_results)
        except Exception as e:
            return Result(f"web_search failed: {e}", False)
    if not results:
        return Result("web_search found nothing.", False)
    lines = [f"{i+1}. {r['title']}\n   {r['url']}" + (f"\n   {r['snippet']}" if r.get("snippet") else "") for i, r in enumerate(results)]
    return "\n\n".join(lines)


@tool("web_fetch", "Fetch the readable text of a web page. Returns the page content as text. Use for reading articles, docs, blog posts.", {
    "type": "object",
    "properties": {
        "url": {"type": "string", "description": "The URL to fetch."},
        "max_chars": {"type": "integer", "description": "Max characters of text to return, default 12000."},
    },
    "required": ["url"],
})
async def web_fetch(url: str = "", max_chars: int = MAX_TEXT) -> str | Result:
    """Fetch a page's readable text, free (plain GET) first, Exa as fallback."""
    if not url.strip():
        return Result("web_fetch needs a url.", False)
    max_chars = max(500, min(int(max_chars or MAX_TEXT), 30000))
    try:
        return _plain_fetch(url, max_chars)
    except Exception:
        if key():
            try:
                return _exa_fetch(url, max_chars)
            except Exception as e:
                return Result(f"web_fetch failed: {e}", False)
        return Result("web_fetch failed: could not reach the page.", False)
