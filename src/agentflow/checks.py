"""Check a quote against the page it is said to come from, without asking a model.

An agent can misremember a quote or invent one. This opens the page and looks for the words.
It proves only that the words are there, not that they support the claim: the challenger judges
that. Statuses:

    found        the quote is on the page
    partial      nearly all of it is, and every number in it is
    not_found    the page opened and the quote is not on it
    unreachable  the page could not be read (blocked, gone, needs a browser or a login)
"""

from __future__ import annotations

import asyncio
import html
import io
import ipaddress
import re
import socket
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 20 * 1024 * 1024
USER_AGENT = "Mozilla/5.0 (compatible; agentflow-quote-check/0.1)"


class Unreachable(Exception):
    """The page could not be read; the message says why."""


def _check_public(url: str) -> None:
    """Agents pick these addresses, so never let one reach this computer or its network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Unreachable("not a web address")
    host = parts.hostname
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        # Behind a proxy the proxy looks names up, so not resolving here is normal.
        if urllib.request.getproxies().get(parts.scheme) and "." in host:
            return
        raise Unreachable("the site's address was not found") from None
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise Unreachable("the address is on a private network")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_text(url: str) -> str:
    """The readable text of a page or PDF."""
    try:
        _check_public(url)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.build_opener(_Redirects).open(request, timeout=30) as response:
            body = response.read(MAX_BYTES + 1)
            kind = response.headers.get_content_type()
            charset = response.headers.get_content_charset() or "utf-8"
    except Unreachable:
        raise
    except urllib.error.HTTPError as err:
        raise Unreachable(f"the site answered {err.code}") from None
    except (OSError, ValueError, UnicodeError, urllib.error.URLError) as err:
        raise Unreachable(f"could not connect ({type(err).__name__})") from None
    if len(body) > MAX_BYTES:
        raise Unreachable("the file is too large to check")
    if kind == "application/pdf" or body[:5] == b"%PDF-":
        return _pdf_text(body)
    try:
        page = body.decode(charset, "replace")
    except LookupError:
        page = body.decode("utf-8", "replace")
    return html_text(page)


def _pdf_text(body: bytes) -> str:
    from pypdf import PdfReader

    try:
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(body)).pages)
    except Exception as err:  # pypdf raises many kinds of error on damaged files
        raise Unreachable(f"the PDF could not be read ({type(err).__name__})") from None


def html_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1\s*>", " ", page)
    page = re.sub(r"(?s)<!--.*?-->", " ", page)
    # Inline tags sit inside words and sentences; every other tag ends one.
    page = re.sub(r"(?i)</?(a|abbr|b|em|font|i|mark|span|strong|sub|sup|u)\b[^>]*>", "", page)
    return html.unescape(re.sub(r"(?s)<[^>]+>", " ", page))


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).lower().replace("\u00ad", "")
    # Keep decimals and thousands together, so 1.5 never matches 15.
    return re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]+", text)


def match_quote(quote: str, page: str) -> str:
    """'found', 'partial' or 'not_found'."""
    pieces = [words(p) for p in re.split(r"\.\.\.|…|\[[^\]]*\]", quote)]
    pieces = [p for p in pieces if p]
    if sum(map(len, pieces)) < 4:
        return "not_found"  # too short to prove anything
    on_page = words(page)
    haystack = " " + " ".join(on_page) + " "
    at = 0
    for piece in pieces:
        hit = haystack.find(" " + " ".join(piece) + " ", at)
        if hit < 0:
            break
        at = hit + 1
    else:
        return "found"
    if all(" " + " ".join(piece) + " " in haystack for piece in pieces):
        return "not_found"  # the words are all there, spliced together in another order
    quoted = [w for p in pieces for w in p]
    if any(w[0].isdigit() and w not in on_page for w in quoted):
        return "not_found"
    runs = [p[i:i + 4] for p in pieces for i in range(max(1, len(p) - 3))]
    hits = sum(f" {' '.join(r)} " in haystack for r in runs)
    return "partial" if hits / len(runs) >= 0.8 else "not_found"


async def check_quote(url: str, quote: str, fetch=fetch_text) -> dict:
    try:
        page = await asyncio.to_thread(fetch, url)
    except Unreachable as err:
        return {"status": "unreachable", "note": str(err)}
    if len(words(page)) < 50:
        return {"status": "unreachable", "note": "the page has almost no text without a browser"}
    return {"status": match_quote(quote, page), "note": ""}
