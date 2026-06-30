from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse


WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'-]+")


@dataclass
class LinkObservation:
    href: str
    text: str
    in_nav: bool
    in_footer: bool
    in_breadcrumb: bool


class PageHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[LinkObservation] = []
        self.meta: list[dict[str, str]] = []
        self.link_tags: list[dict[str, str]] = []
        self.headings: list[tuple[str, str]] = []
        self.jsonld_blocks: list[str] = []
        self.microdata_types: list[str] = []
        self.forms_count = 0
        self.schema_breadcrumb_hint = False
        self.class_breadcrumb_hint = False

        self._tag_stack: list[tuple[str, bool, bool, bool]] = []
        self._nav_depth = 0
        self._footer_depth = 0
        self._breadcrumb_depth = 0
        self._in_title = False
        self._current_link: dict[str, Any] | None = None
        self._current_heading: tuple[str, list[str]] | None = None
        self._in_jsonld = False
        self._jsonld_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs}
        attr_text = " ".join(
            [
                attr.get("class", ""),
                attr.get("id", ""),
                attr.get("aria-label", ""),
                attr.get("role", ""),
                attr.get("data-testid", ""),
            ]
        ).lower()
        itemtype = attr.get("itemtype", "").lower()
        itemprop = attr.get("itemprop", "").lower()

        nav_flag = tag == "nav"
        footer_flag = tag == "footer"
        breadcrumb_flag = "breadcrumb" in attr_text
        if "breadcrumblist" in itemtype or "itemlistelement" in itemprop:
            breadcrumb_flag = True
            self.schema_breadcrumb_hint = True
        if breadcrumb_flag:
            self.class_breadcrumb_hint = True

        self._tag_stack.append((tag, nav_flag, footer_flag, breadcrumb_flag))
        if nav_flag:
            self._nav_depth += 1
        if footer_flag:
            self._footer_depth += 1
        if breadcrumb_flag:
            self._breadcrumb_depth += 1

        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            self.meta.append(attr)
        elif tag == "link":
            self.link_tags.append(attr)
        elif tag == "a" and attr.get("href"):
            self._current_link = {
                "href": attr["href"],
                "text": [],
                "in_nav": self._nav_depth > 0,
                "in_footer": self._footer_depth > 0,
                "in_breadcrumb": self._breadcrumb_depth > 0,
            }
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._current_heading = (tag, [])
        elif tag == "script" and "ld+json" in attr.get("type", "").lower():
            self._in_jsonld = True
            self._jsonld_parts = []
        elif tag == "form":
            self.forms_count += 1

        if itemtype:
            self.microdata_types.append(itemtype)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._current_link is not None:
            self.links.append(
                LinkObservation(
                    href=self._current_link["href"],
                    text=" ".join(self._current_link["text"]).strip(),
                    in_nav=bool(self._current_link["in_nav"]),
                    in_footer=bool(self._current_link["in_footer"]),
                    in_breadcrumb=bool(self._current_link["in_breadcrumb"]),
                )
            )
            self._current_link = None
        elif self._current_heading and tag == self._current_heading[0]:
            heading_tag, parts = self._current_heading
            self.headings.append((heading_tag, " ".join(parts).strip()))
            self._current_heading = None
        elif tag == "script" and self._in_jsonld:
            block = "".join(self._jsonld_parts).strip()
            if block:
                self.jsonld_blocks.append(block)
            self._in_jsonld = False
            self._jsonld_parts = []

        self._pop_tag(tag)

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._in_jsonld:
            self._jsonld_parts.append(data)
            return
        text = data.strip()
        if not text:
            return
        if self._in_title:
            self.title_parts.append(text)
        if self._current_link is not None:
            self._current_link["text"].append(text)
        if self._current_heading is not None:
            self._current_heading[1].append(text)
        self.text_parts.append(text)

    def _pop_tag(self, tag: str) -> None:
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[idx][0] == tag:
                popped = self._tag_stack[idx:]
                self._tag_stack = self._tag_stack[:idx]
                for _, nav_flag, footer_flag, breadcrumb_flag in popped:
                    if nav_flag:
                        self._nav_depth = max(0, self._nav_depth - 1)
                    if footer_flag:
                        self._footer_depth = max(0, self._footer_depth - 1)
                    if breadcrumb_flag:
                        self._breadcrumb_depth = max(0, self._breadcrumb_depth - 1)
                return


def analyze_html(raw_html: str, page_url: str, root_url: str) -> dict[str, Any]:
    parser = PageHTMLParser()
    parser.feed(raw_html)

    title = html.unescape(" ".join(parser.title_parts)).strip()
    body_text = " ".join(parser.text_parts)
    words = WORD_RE.findall(body_text)
    meta_description = _first_meta(parser.meta, "description")
    meta_robots = _first_meta(parser.meta, "robots")
    x_ua_compatible = _first_meta(parser.meta, "x-ua-compatible")
    canonical = _first_link(parser.link_tags, "canonical")
    hreflangs = [
        item
        for item in parser.link_tags
        if "alternate" in item.get("rel", "").lower() and item.get("hreflang")
    ]
    schema_types, valid_jsonld_count, invalid_jsonld_count = _jsonld_summary(parser.jsonld_blocks)
    schema_types = sorted(set(schema_types + _microdata_types(parser.microdata_types)))
    og_tags = _meta_prefix(parser.meta, "og:")
    twitter_cards = _meta_prefix(parser.meta, "twitter:")
    robots_directives = _robots_directives(meta_robots)

    normalized_links = [_normalize_link(link, page_url) for link in parser.links]
    normalized_links = [link for link in normalized_links if link is not None]
    internal_links = [
        link for link in normalized_links if _same_site(link["url"], root_url)
    ]
    nav_links = [link for link in internal_links if link["in_nav"]]
    breadcrumb_links = [link for link in internal_links if link["in_breadcrumb"]]
    breadcrumb_present = bool(
        breadcrumb_links
        or parser.schema_breadcrumb_hint
        or parser.class_breadcrumb_hint
        or any("breadcrumb" in value.lower() for value in schema_types)
        or re.search(r"aria-label=['\"]breadcrumb|class=['\"][^'\"]*breadcrumb|BreadcrumbList", raw_html, re.I)
    )

    heading_text = [text for _, text in parser.headings if text]

    return {
        "title": title,
        "meta_description": meta_description,
        "meta_robots": meta_robots,
        "robots_directives": robots_directives,
        "x_ua_compatible": x_ua_compatible,
        "canonical": urljoin(page_url, canonical) if canonical else None,
        "hreflangs": hreflangs,
        "hreflang_values": sorted({item.get("hreflang", "").strip() for item in hreflangs if item.get("hreflang")}),
        "schema_types": schema_types,
        "schema_block_count": len(parser.jsonld_blocks) + len(parser.microdata_types),
        "jsonld_valid_block_count": valid_jsonld_count,
        "jsonld_invalid_block_count": invalid_jsonld_count,
        "open_graph_tags": og_tags,
        "twitter_card_tags": twitter_cards,
        "headings": parser.headings,
        "h1_count": len([tag for tag, _ in parser.headings if tag == "h1"]),
        "heading_text": heading_text[:20],
        "links": normalized_links,
        "internal_links": internal_links,
        "nav_links": nav_links,
        "breadcrumb_present": breadcrumb_present,
        "breadcrumb_link_count": len(breadcrumb_links),
        "forms_count": parser.forms_count,
        "word_count": len(words),
        "page_type": classify_page_type(page_url, title, heading_text),
        "url_depth": url_depth(page_url),
        "text": body_text,
        "soft_block": detect_soft_block(raw_html, body_text, title),
        "cloudflare_challenge": detect_cloudflare_challenge(raw_html, title),
        "js_heavy": detect_js_heavy(raw_html, body_text),
    }


def classify_page_type(url: str, title: str, headings: list[str]) -> str:
    parsed = urlparse(url)
    path = parsed.path.strip("/").lower()
    text = " ".join([path, title.lower(), " ".join(headings[:3]).lower()])
    if not path:
        return "homepage"
    checks = [
        ("about", ["about", "company", "who-we-are"]),
        ("contact", ["contact", "support"]),
        ("pricing", ["pricing", "plans"]),
        ("service", ["service", "services", "solutions"]),
        ("product", ["product", "products"]),
        ("category", ["category", "categories", "collections", "shop", "catalog"]),
        ("location", ["locations", "near-me", "find-a", "store-locator"]),
        ("blog_article", ["blog", "news", "insights", "article", "stories"]),
        ("guide", ["guide", "learn", "resources", "docs", "documentation"]),
        ("comparison", ["compare", "versus", " vs ", "-vs-"]),
        ("faq", ["faq", "frequently-asked"]),
        ("reviews", ["reviews", "testimonials"]),
        ("directory", ["directory", "find", "browse"]),
        ("legal_policy", ["privacy", "terms", "cookie"]),
    ]
    for page_type, needles in checks:
        if any(needle in text for needle in needles):
            return page_type
    if re.search(r"/\d{4}/\d{2}/|/\d{4}/", "/" + path + "/"):
        return "article"
    if len([part for part in path.split("/") if part]) >= 3:
        return "deep_page"
    return "unknown"


def url_depth(url: str) -> int:
    path = urlparse(url).path.strip("/")
    if not path:
        return 0
    return len([part for part in path.split("/") if part])


def _first_meta(meta: list[dict[str, str]], name: str) -> str | None:
    for item in meta:
        if item.get("name", "").lower() == name or item.get("property", "").lower() == name:
            content = item.get("content", "").strip()
            return content or None
    return None


def _meta_prefix(meta: list[dict[str, str]], prefix: str) -> dict[str, str]:
    found: dict[str, str] = {}
    prefix = prefix.lower()
    for item in meta:
        key = item.get("property", "") or item.get("name", "")
        key = key.lower()
        if key.startswith(prefix):
            found[key] = item.get("content", "").strip()
    return found


def _robots_directives(meta_robots: str | None) -> list[str]:
    if not meta_robots:
        return []
    return sorted(
        {
            directive.strip().lower()
            for directive in meta_robots.split(",")
            if directive.strip()
        }
    )


def _first_link(links: list[dict[str, str]], rel: str) -> str | None:
    for item in links:
        rel_value = item.get("rel", "").lower()
        if rel in rel_value and item.get("href"):
            return item["href"].strip()
    return None


def _normalize_link(link: LinkObservation, page_url: str) -> dict[str, Any] | None:
    href = link.href.strip()
    if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
        return None
    absolute = urljoin(page_url, href)
    parsed = urlparse(absolute)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    clean = parsed._replace(fragment="").geturl()
    return {
        "url": clean,
        "text": link.text[:300],
        "in_nav": link.in_nav,
        "in_footer": link.in_footer,
        "in_breadcrumb": link.in_breadcrumb,
    }


def _same_site(url: str, root_url: str) -> bool:
    url_host = urlparse(url).netloc.lower().split(":")[0]
    root_host = urlparse(root_url).netloc.lower().split(":")[0]
    return _strip_www(url_host) == _strip_www(root_host)


def _strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def _jsonld_summary(blocks: list[str]) -> tuple[list[str], int, int]:
    types: list[str] = []
    valid = 0
    invalid = 0
    for block in blocks:
        clean = block.strip()
        try:
            payload = json.loads(clean)
            types.extend(_walk_jsonld_types(payload))
            valid += 1
        except json.JSONDecodeError:
            types.extend(re.findall(r'"@type"\s*:\s*"?([A-Za-z0-9_ -]+)"?', clean))
            invalid += 1
    return [str(item).strip() for item in types if str(item).strip()], valid, invalid


def _walk_jsonld_types(payload: Any) -> list[str]:
    found: list[str] = []
    if isinstance(payload, dict):
        item_type = payload.get("@type")
        if isinstance(item_type, list):
            found.extend(str(item) for item in item_type)
        elif item_type:
            found.append(str(item_type))
        graph = payload.get("@graph")
        if graph:
            found.extend(_walk_jsonld_types(graph))
        for value in payload.values():
            if isinstance(value, (dict, list)):
                found.extend(_walk_jsonld_types(value))
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_walk_jsonld_types(item))
    return found


def _microdata_types(types: list[str]) -> list[str]:
    cleaned: list[str] = []
    for item in types:
        parsed = urlparse(item)
        if parsed.path:
            cleaned.append(parsed.path.rstrip("/").split("/")[-1])
        elif item:
            cleaned.append(item)
    return cleaned


def detect_cloudflare_challenge(raw_html: str, title: str) -> bool:
    haystack = " ".join([title, raw_html[:20000]]).lower()
    needles = [
        "cf-browser-verification",
        "cf-challenge",
        "checking your browser",
        "just a moment",
        "cloudflare ray id",
        "/cdn-cgi/challenge-platform/",
        "turnstile",
    ]
    return any(needle in haystack for needle in needles)


def detect_soft_block(raw_html: str, body_text: str, title: str) -> bool:
    haystack = " ".join([title, body_text[:5000], raw_html[:10000]]).lower()
    block_needles = [
        "access denied",
        "request blocked",
        "unusual traffic",
        "verify you are human",
        "are you a robot",
        "enable cookies",
        "captcha",
        "temporarily unavailable",
        "automated access",
    ]
    if any(needle in haystack for needle in block_needles):
        return True
    if len(WORD_RE.findall(body_text)) < 25 and re.search(r"403|forbidden|denied|blocked", haystack):
        return True
    return False


def detect_js_heavy(raw_html: str, body_text: str) -> bool:
    script_count = len(re.findall(r"<script\b", raw_html, flags=re.I))
    link_count = len(re.findall(r"<a\b", raw_html, flags=re.I))
    word_count = len(WORD_RE.findall(body_text))
    root_markers = bool(re.search(r'id=["\'](__next|root|app)["\']', raw_html, re.I))
    return (script_count >= 20 and word_count < 120) or (root_markers and link_count < 8)
