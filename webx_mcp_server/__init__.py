"""webx-mcp-server: Web Extraction MCP Server v0.1.0

Provides web content extraction via MCP protocol:
- Fetch clean text from any URL
- Extract links with anchor text
- Extract data by CSS selector
- Search the web via DuckDuckGo
"""

import json
import os
import re
import tempfile
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("webx-mcp-server")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# ─── Helpers ───────────────────────────────────────────────────────────

def _fetch(url: str, timeout: int = 15) -> str:
    """Fetch a URL and return raw HTML."""
    parsed = urlparse(url)
    if not parsed.scheme:
        url = "https://" + url
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
    )
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def _clean_text(soup: BeautifulSoup) -> str:
    """Extract readable text from a BeautifulSoup object."""
    # Remove non-content elements
    for tag in soup.find_all(["script", "style", "nav", "footer", "header",
                               "aside", "noscript", "iframe", "form"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)
    # Collapse multiple newlines
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _title(soup: BeautifulSoup) -> str:
    t = soup.find("title")
    return t.get_text(strip=True) if t else ""


def _get_base_url(html: str, fallback: str) -> str:
    """Extract <base> href or fall back to the URL itself."""
    soup = _soup(html)
    base = soup.find("base")
    if base and base.get("href"):
        return base["href"]
    # Fallback: use the scheme + hostname of the fallback URL
    parsed = urlparse(fallback)
    return f"{parsed.scheme}://{parsed.netloc}"


# ─── MCP Tools ─────────────────────────────────────────────────────────


@mcp.tool()
def fetch_clean_text(
    url: str,
    max_chars: int = 10000,
    timeout: int = 15,
) -> str:
    """Fetch a web page and extract clean readable text.

    Args:
        url: The URL to fetch
        max_chars: Maximum characters to return (default 10000, max 50000)
        timeout: Request timeout in seconds (default 15)
    """
    max_chars = min(max_chars, 50000)
    try:
        html = _fetch(url, timeout=timeout)
        soup = _soup(html)
        title = _title(soup)
        text = _clean_text(soup)

        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars] + "\n\n[... truncated ...]"

        return json.dumps({
            "success": True,
            "title": title,
            "url": url,
            "content_length": len(text),
            "truncated": truncated,
            "content": text,
        })
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


@mcp.tool()
def extract_links(
    url: str,
    filter_domain: bool = False,
    timeout: int = 15,
    max_links: int = 50,
) -> str:
    """Extract all links from a web page.

    Args:
        url: The URL to fetch
        filter_domain: If True, only return links to the same domain
        timeout: Request timeout in seconds
        max_links: Maximum links to return (default 50, max 200)
    """
    max_links = min(max_links, 200)
    try:
        html = _fetch(url, timeout=timeout)
        base_url = _get_base_url(html, url)
        soup = _soup(html)

        links = []
        seen = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            text = a.get_text(strip=True)[:120]

            # Resolve relative URLs
            full_url = urljoin(base_url, href)
            parsed = urlparse(full_url)

            if not parsed.scheme.startswith("http"):
                continue

            # Skip anchors, javascript, mailto
            if href.startswith(("#", "javascript:", "mailto:")):
                continue

            # Normalize: remove fragment
            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            if parsed.query:
                clean_url += f"?{parsed.query}"

            if clean_url in seen:
                continue
            seen.add(clean_url)

            if filter_domain:
                target_domain = urlparse(url).netloc
                if parsed.netloc != target_domain:
                    continue

            links.append({"url": clean_url, "text": text or "[no text]"}),
            if len(links) >= max_links:
                break

        return json.dumps({
            "success": True,
            "url": url,
            "total_links": len(links),
            "links": links,
        })
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


@mcp.tool()
def extract_by_selector(
    url: str,
    css_selector: str,
    attribute: str = "text",
    timeout: int = 15,
    max_results: int = 50,
) -> str:
    """Extract content from a web page using CSS selectors.

    Args:
        url: The URL to fetch
        css_selector: CSS selector (e.g. 'h1', '.article', '#main p')
        attribute: What to extract: 'text' (inner text), 'html' (inner HTML),
                   or an attribute name like 'href', 'src', 'alt'
        timeout: Request timeout in seconds
        max_results: Maximum results to return (default 50, max 200)
    """
    max_results = min(max_results, 200)
    try:
        html = _fetch(url, timeout=timeout)
        soup = _soup(html)

        elements = soup.select(css_selector)
        results = []
        for el in elements[:max_results]:
            if attribute == "text":
                val = el.get_text(strip=True)
            elif attribute == "html":
                val = str(el)
            else:
                val = el.get(attribute, "")

            if val:
                results.append(val[:1000])  # cap each value

        return json.dumps({
            "success": True,
            "url": url,
            "selector": css_selector,
            "attribute": attribute,
            "total_matches": len(elements),
            "results_count": len(results),
            "results": results,
        })
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


@mcp.tool()
def search_web(
    query: str,
    max_results: int = 5,
    timeout: int = 10,
) -> str:
    """Search the web using DuckDuckGo HTML search.

    Args:
        query: Search query
        max_results: Number of results to return (default 5, max 20)
        timeout: Request timeout in seconds
    """
    max_results = min(max_results, 20)
    try:
        url = f"https://html.duckduckgo.com/html/?q={requests.utils.quote(query)}"
        html = _fetch(url, timeout=timeout)
        soup = _soup(html)

        results = []
        for result in soup.select(".result")[:max_results]:
            link = result.select_one(".result__a")
            snippet = result.select_one(".result__snippet")

            if link:
                href = link.get("href", "")
                # DuckDuckGo redirect URLs
                if "uddg=" in href:
                    from urllib.parse import parse_qs
                    parsed = urlparse(href)
                    qs = parse_qs(parsed.query)
                    href = qs.get("uddg", [href])[0]

                title = link.get_text(strip=True)
                snippet_text = snippet.get_text(strip=True) if snippet else ""

                results.append({
                    "title": title,
                    "url": href,
                    "snippet": snippet_text,
                })

        return json.dumps({
            "success": True,
            "query": query,
            "total_results": len(results),
            "results": results,
        })
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


# ─── Entry Point ───────────────────────────────────────────────────────


def main():
    mcp.run()


if __name__ == "__main__":
    main()
