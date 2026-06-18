"""HTML → clean markdown for embedding.

Keeps headings, paragraphs, lists, code blocks, link text. Drops nav,
footer, scripts, ads, and other boilerplate.
"""

from __future__ import annotations

import hashlib
import re

from bs4 import BeautifulSoup, Tag
from markdownify import markdownify as md

BOILERPLATE_CLASS_PATTERNS = (
    "navbar",
    "sidebar",
    "breadcrumb",
    "cookie",
    "subscribe",
    "newsletter",
    "social",
    "share",
    "comments",
)

REMOVE_TAGS = (
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "iframe",
)

_MULTI_BLANK_LINES = re.compile(r"\n{3,}")


def _extract_title(soup: BeautifulSoup) -> str:
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(strip=True)
    return ""


def _pick_main_container(soup: BeautifulSoup) -> Tag:
    for selector in ("main", "article"):
        node = soup.find(selector)
        if node:
            return node
    node = soup.find(attrs={"role": "main"})
    if node:
        return node
    return soup.body or soup


def _looks_like_boilerplate(tag: Tag) -> bool:
    # Decomposed tags have ``attrs is None``; treat them as non-boilerplate.
    if not getattr(tag, "attrs", None):
        return False
    classes = tag.get("class") or []
    if not classes:
        return False
    joined = " ".join(classes).lower()
    return any(pat in joined for pat in BOILERPLATE_CLASS_PATTERNS)


def _strip_noise(container: Tag) -> None:
    for tag_name in REMOVE_TAGS:
        for node in container.find_all(tag_name):
            node.decompose()
    for node in list(container.find_all(True)):
        # A previous iteration may have decomposed this node as part of an
        # ancestor's subtree; decomposed tags have ``attrs is None``.
        if node._decomposed:
            continue
        if _looks_like_boilerplate(node):
            node.decompose()


def clean_html(raw_html: str) -> tuple[str, str]:
    """Return ``(page_title, clean_markdown)``. Title may be empty."""
    soup = BeautifulSoup(raw_html, "lxml")
    title = _extract_title(soup)

    container = _pick_main_container(soup)
    _strip_noise(container)

    markdown = md(str(container), heading_style="ATX")
    markdown = _MULTI_BLANK_LINES.sub("\n\n", markdown).strip()

    return title, markdown


def compute_text_hash(text: str) -> str:
    """SHA256 hex of the cleaned text. Used for change detection."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
