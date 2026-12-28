"""Bounded web research and task-planning helpers for NEXUS-01.

Search is read-only, time-bounded, and fail-open. Search pages are untrusted
evidence and never treated as instructions.
"""
import asyncio
import html
import os
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, quote_plus, urlparse
from urllib.request import Request, urlopen


class _DuckDuckGoParser(HTMLParser):
    """Tolerant parser for DuckDuckGo HTML and Lite result markup."""
    def __init__(self) -> None:
        super().__init__()
        self.results: List[Dict[str, str]] = []
        self._title_depth = 0
        self._snippet_depth = 0
        self._buffer: List[str] = []
        self._current: Dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs) -> None:
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "a" and classes.intersection({"result__a", "result-link"}):
            if self._current.get("title"):
                self.results.append(self._current)
            self._current = {"title": "", "url": attrs.get("href", ""), "snippet": ""}
            self._title_depth = 1
            self._buffer = []
        elif classes.intersection({"result__snippet", "result-snippet"}):
            self._snippet_depth = 1
            self._buffer = []
        elif self._title_depth:
            self._title_depth += 1
        elif self._snippet_depth:
            self._snippet_depth += 1

    def handle_data(self, data: str) -> None:
        if self._title_depth or self._snippet_depth:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._title_depth:
            self._title_depth -= 1
            if self._title_depth == 0:
                self._current["title"] = " ".join("".join(self._buffer).split())
                self._buffer = []
        elif self._snippet_depth:
            self._snippet_depth -= 1
            if self._snippet_depth == 0:
                self._current["snippet"] = " ".join("".join(self._buffer).split())
                self._buffer = []
                if self._current.get("title"):
                    self.results.append(self._current)
                    self._current = {}

    def close(self) -> None:
        super().close()
        if self._current.get("title"):
            self.results.append(self._current)


def _clean_result_url(raw_url: str) -> str:
    raw_url = html.unescape((raw_url or "").strip())
    parsed = urlparse(raw_url)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        raw_url = parse_qs(parsed.query).get("uddg", [""])[0]
        parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    if parsed.username or parsed.password:
        return ""
    return raw_url[:1000]


def build_task_plan(prompt: str, language: str = "en") -> List[str]:
    """Return a concise, user-visible approach (not private chain-of-thought)."""
    text = (prompt or "").lower()
    if re.search(r"\\b(code|bug|error|debug|api|python|javascript|repo|github)\\b", text):
        steps = ["Inspect the relevant code and existing behavior", "Identify the smallest safe change and likely edge cases", "Implement or explain the change, then verify it with tests"]
    elif re.search(r"\\b(compare|versus|\\bvs\\b|best|choose|decision)\\b", text):
        steps = ["Define the decision criteria", "Compare credible evidence and trade-offs", "Recommend an option and explain when the alternative is better"]
    elif re.search(r"\\b(latest|today|current|recent|news|price|202[5-9])\\b", text):
        steps = ["Check current sources on the web", "Cross-check dates and important claims", "Summarize what is confirmed and what remains uncertain"]
    else:
        steps = ["Clarify the goal and relevant context", "Gather useful evidence from memory and, when relevant, the web", "Synthesize an answer, practical recommendation, and next step"]
    return steps


def should_search_web(prompt: str) -> bool:
    """Skip small talk and deterministic arithmetic; search ordinary questions."""
    text = (prompt or "").strip()
    if len(text) < 4:
        return False
    lower = text.lower()
    if re.fullmatch(r"[\\d\\s+\\-*/().%^×÷=,?]+", text):
        return False
    if re.match(r"^(what is|calculate|compute|solve|kitna hai|hisab)\\s+[\\d\\s+\\-*/().%^×÷=,?]+$", lower):
        return False
    skip_patterns = (
        r"^(hi|hello|hey|namaste|namaskar|thanks|thank you|shukriya|how are you|kaise ho)\\b",
        r"\\b(who are you|what can you do|system status|health check|generation status)\\b",
    )
    return not any(re.search(pattern, lower) for pattern in skip_patterns)


def _parse_search_page(payload: str, limit: int) -> List[Dict[str, Any]]:
    parser = _DuckDuckGoParser()
    parser.feed(payload)
    parser.close()
    output: List[Dict[str, Any]] = []
    seen = set()
    for item in parser.results:
        result_url = _clean_result_url(item.get("url", ""))
        title = " ".join(item.get("title", "").split())[:240]
        snippet = " ".join(item.get("snippet", "").split())[:600]
        if not result_url or not title or result_url in seen:
            continue
        seen.add(result_url)
        output.append({"title": title, "url": result_url, "snippet": snippet})
        if len(output) >= limit:
            break
    return output


def _search_sync(query: str, limit: int) -> List[Dict[str, Any]]:
    """Try DDG's standard endpoint, then its Lite endpoint."""
    endpoints = (
        "https://html.duckduckgo.com/html/?q=",
        "https://lite.duckduckgo.com/lite/?q=",
    )
    last_error: Optional[Exception] = None
    for endpoint in endpoints:
        try:
            request = Request(
                endpoint + quote_plus(query[:300]),
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; NEXUS-01/1.0; +https://github.com/)",
                    "Accept": "text/html,application/xhtml+xml",
                },
            )
            with urlopen(request, timeout=7.0) as response:
                payload = response.read(1_500_000).decode("utf-8", errors="replace")
            results = _parse_search_page(payload, limit)
            if results:
                return results
        except Exception as exc:
            last_error = exc
    if last_error:
        raise last_error
    return []


async def search_web(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Perform optional public-web search; return [] on network/provider failure."""
    if os.getenv("NEXUS_WEB_SEARCH_ENABLED", "true").strip().lower() in {"0", "false", "no", "off"}:
        return []
    clean_query = " ".join((query or "").split())
    if not clean_query:
        return []
    try:
        bounded_limit = max(1, min(5, limit))
        return await asyncio.wait_for(
            asyncio.to_thread(_search_sync, clean_query, bounded_limit),
            timeout=16.0,
        )
    except (Exception, asyncio.TimeoutError):
        return []


def verify_reply(reply: str, web_sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Basic deterministic output checks; never claims semantic certainty."""
    clean = (reply or "").strip()
    checks = {
        "non_empty": bool(clean),
        "web_citations_present": not web_sources or all(f"[{i}]" in clean for i in range(1, min(len(web_sources), 3) + 1)),
        "bounded_length": len(clean) <= 20000,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "note": "Automated structural checks only; factual correctness still depends on source quality and review.",
    }
