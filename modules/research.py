"""Zero-key quick web research helper using DuckDuckGo Instant Answer & Wikipedia summary."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


def quick_search(query: str, timeout: int = 8) -> str:
    q = (query or "").strip()
    if not q:
        return "Search query khaali hai, Boss."

    # 1. DuckDuckGo Instant Answer
    ddg_url = f"https://api.duckduckgo.com/?q={urllib.parse.quote_plus(q)}&format=json&no_html=1&skip_disambig=1"
    try:
        req = urllib.request.Request(ddg_url, headers={"User-Agent": "ULTRON-Termux/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        abstract = (data.get("AbstractText") or "").strip()
        if abstract:
            return abstract[:420]
        answer = (data.get("Answer") or "").strip()
        if answer:
            return answer[:420]
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError):
        pass

    # 2. Wikipedia REST summary fallback
    slug = urllib.parse.quote(q.replace(" ", "_"))
    wiki_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    try:
        req = urllib.request.Request(wiki_url, headers={"User-Agent": "ULTRON-Termux/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        extract = (data.get("extract") or "").strip()
        if extract:
            return extract[:420]
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError):
        pass

    return f"'{q}' ke liye direct summary nahi mili. Browser search khol sakta hoon."
