from __future__ import annotations

import gzip
import hashlib
import re
import socket
import ssl
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from . import db
from .html_extract import analyze_html, classify_page_type
from .renderer import render_url


USER_AGENT = f"SEO-Skytree-Research/{__version__} (+local research crawler)"
MAX_BYTES = 2_500_000
TRANSIENT_FAILURES = {"timeout", "http_429", "http_500", "http_502", "http_503", "http_504", "connection"}
PAGE_TYPE_TARGETS = [
    "homepage",
    "service",
    "product",
    "category",
    "comparison",
    "blog_article",
    "location",
    "about",
    "contact",
    "pricing",
    "faq",
]
REPRESENTATIVE_HINTS = [
    "about",
    "contact",
    "service",
    "services",
    "solution",
    "product",
    "products",
    "pricing",
    "compare",
    "comparison",
    "blog",
    "article",
    "news",
    "resources",
    "guide",
    "locations",
    "reviews",
    "faq",
    "category",
    "collections",
]


@dataclass
class FetchResult:
    url: str
    final_url: str | None
    status_code: int | None
    content_type: str | None
    text: str
    error: str | None
    failure_reason: str | None
    attempts: int = 1
    fetch_method: str = "http"
    rendered: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.status_code and 200 <= self.status_code < 400 and self.text.strip() and not self.error)


class CrawlEngine:
    def __init__(
        self,
        db_path: str | Path = db.DEFAULT_DB_PATH,
        raw_dir: str | Path = "data/raw",
        max_pages: int = 6,
        timeout: int = 8,
        delay_seconds: float = 0.15,
        use_playwright: bool = True,
        dataset_role: str = "unverified",
    ) -> None:
        self.db_path = Path(db_path)
        self.raw_dir = Path(raw_dir)
        self.max_pages = max_pages
        self.timeout = timeout
        self.delay_seconds = delay_seconds
        self.use_playwright = use_playwright
        self.dataset_role = dataset_role
        self.rendered_pages = 0
        self.failure_counts: dict[str, int] = {}

    def crawl_domain(self, domain: str, industry: str) -> dict[str, Any]:
        conn = db.connect(self.db_path)
        db.init_db(conn)

        root_url = normalize_root_url(domain)
        canonical_domain = canonical_host(root_url)
        site_id = db.get_or_create_site(conn, canonical_domain, root_url, industry)
        if self.dataset_role == "candidate":
            db.mark_observatory_candidate(conn, site_id)
        db.enqueue_site(conn, canonical_domain, industry)
        run_id = db.start_run(conn, site_id, self.max_pages, __version__, self.dataset_role)
        db.update_queue_status(conn, canonical_domain, industry, "running", run_id=run_id)
        errors: list[str] = []
        pages_crawled = 0
        page_ids: list[int] = []
        sitemap_urls: list[str] = []
        discovered_links: list[dict[str, Any]] = []
        self.rendered_pages = 0
        self.failure_counts = {}

        try:
            robot_parser, robot_sitemaps = self._collect_robots(
                conn, run_id, site_id, root_url, errors
            )
            sitemap_urls = self._collect_sitemaps(
                conn, run_id, site_id, root_url, robot_sitemaps, errors
            )
            self._collect_llms(conn, run_id, site_id, root_url, errors)

            homepage_result = self._fetch_page(root_url, root_url, robot_parser)
            if not homepage_result.ok:
                errors.append(f"homepage_fetch:{homepage_result.failure_reason}:{homepage_result.error or ''}")
                self._record_fetch_failure(
                    conn, run_id, site_id, None, "homepage_fetch_error", root_url, homepage_result
                )
            else:
                page_id, analysis = self._store_and_observe_page(
                    conn, run_id, site_id, root_url, root_url, homepage_result
                )
                pages_crawled += 1
                page_ids.append(page_id)
                discovered_links.extend(analysis["internal_links"])

            candidates = select_representative_urls(
                root_url,
                discovered_links,
                sitemap_urls,
                self.max_pages,
            )
            for url in candidates:
                if pages_crawled >= self.max_pages:
                    break
                if same_url(url, root_url):
                    continue
                if robot_parser and not robot_parser.can_fetch(USER_AGENT, url):
                    result = FetchResult(url, None, None, None, "", "robots disallowed", "robots_disallowed")
                    self._record_fetch_failure(
                        conn, run_id, site_id, None, "robots_disallowed", url, result
                    )
                    db.add_observation(
                        conn,
                        run_id,
                        site_id,
                        None,
                        "robots_allows_candidate_url",
                        False,
                        url,
                        "robots_txt:can_fetch",
                        "robots.txt disallowed candidate URL",
                        0.95,
                        1.0,
                        0.95,
                    )
                    continue
                result = self._fetch_page(url, root_url, robot_parser)
                time.sleep(self.delay_seconds)
                if not result.ok:
                    errors.append(f"page_fetch:{url}:{result.failure_reason}:{result.error or ''}")
                    self._record_fetch_failure(
                        conn, run_id, site_id, None, "page_fetch_error", url, result
                    )
                    continue
                page_id, analysis = self._store_and_observe_page(
                    conn, run_id, site_id, root_url, url, result
                )
                discovered_links.extend(analysis["internal_links"])
                page_ids.append(page_id)
                pages_crawled += 1

            self._record_site_rollups(
                conn, run_id, site_id, root_url, page_ids, sitemap_urls
            )
            status = "completed" if pages_crawled else "failed"
        except Exception as exc:
            detail = traceback.format_exc(limit=8)
            errors.append(f"unhandled:{type(exc).__name__}:{exc}")
            self._bump_failure("unhandled")
            db.add_failure(
                conn,
                run_id,
                site_id,
                None,
                root_url,
                "unhandled",
                "unhandled",
                None,
                detail,
            )
            status = "failed"
        finally:
            primary_failure = primary_failure_reason(self.failure_counts)
            db.finish_run(
                conn,
                run_id,
                status,
                pages_crawled,
                errors,
                primary_failure,
                self.failure_counts,
                self.rendered_pages,
            )
            db.update_queue_status(
                conn,
                canonical_domain,
                industry,
                "completed" if status == "completed" else "failed",
                run_id=run_id,
                last_error=errors[0] if errors else None,
            )
            conn.close()

        firstvault_sync: dict[str, Any] = {"status": "skipped", "reason": "crawl_not_completed"}
        if status == "completed":
            try:
                from .firstvault_exporter import export_completed_crawl

                firstvault_sync = export_completed_crawl(self.db_path, run_id)
            except Exception as exc:
                firstvault_sync = {
                    "status": "failed",
                    "last_error": f"{type(exc).__name__}: {exc}",
                }

        return {
            "run_id": run_id,
            "domain": canonical_domain,
            "industry": industry,
            "status": status,
            "pages_crawled": pages_crawled,
            "rendered_pages": self.rendered_pages,
            "failure_counts": self.failure_counts,
            "errors": errors,
            "firstvault_sync": firstvault_sync,
        }

    def _collect_robots(
        self,
        conn,
        run_id: str,
        site_id: int,
        root_url: str,
        errors: list[str],
    ) -> tuple[urllib.robotparser.RobotFileParser | None, list[str]]:
        robots_url = urllib.parse.urljoin(root_url, "/robots.txt")
        result = self._fetch_resource_with_fallback(root_url, "/robots.txt")
        robots_url = result.final_url or robots_url
        present = bool(result.status_code and 200 <= result.status_code < 300 and result.text.strip())
        sitemap_urls = extract_sitemap_urls_from_robots(result.text, root_url) if present else []
        db.add_observation(
            conn,
            run_id,
            site_id,
            None,
            "site_robots_txt_present",
            present,
            robots_url,
            "http_fetch:robots_txt",
            f"status={result.status_code}; sitemaps={len(sitemap_urls)}; failure={result.failure_reason or ''}",
            0.95 if result.status_code else 0.55,
            1.0 if result.status_code else 0.65,
            0.95 if result.status_code else 0.65,
        )
        db.add_observation(
            conn,
            run_id,
            site_id,
            None,
            "site_robots_sitemap_count",
            len(sitemap_urls),
            robots_url,
            "robots_txt:sitemap_directives",
            f"sitemap directives={len(sitemap_urls)}",
            0.95 if present else 0.55,
            1.0 if present else 0.65,
            0.95 if present else 0.65,
        )
        if result.failure_reason and result.failure_reason not in {"http_404"}:
            errors.append(f"robots:{result.failure_reason}:{result.error or ''}")
            self._record_fetch_failure(conn, run_id, site_id, None, "robots_fetch_error", robots_url, result)

        parser = urllib.robotparser.RobotFileParser()
        if present:
            parser.set_url(robots_url)
            parser.parse(result.text.splitlines())
        return parser if present else None, sitemap_urls

    def _collect_sitemaps(
        self,
        conn,
        run_id: str,
        site_id: int,
        root_url: str,
        robot_sitemaps: list[str],
        errors: list[str],
    ) -> list[str]:
        candidate_sitemaps = list(
            dict.fromkeys(
                robot_sitemaps
                + [
                    urllib.parse.urljoin(root_url, "/sitemap.xml"),
                    urllib.parse.urljoin(root_url, "/sitemap_index.xml"),
                    urllib.parse.urljoin(root_url, "/sitemap-index.xml"),
                    urllib.parse.urljoin(root_url, "/wp-sitemap.xml"),
                ]
            )
        )
        discovered_urls: list[str] = []
        fetched_sitemaps = 0
        queue = candidate_sitemaps[:3]
        seen: set[str] = set()
        while queue and len(seen) < 6:
            sitemap_url = queue.pop(0)
            if sitemap_url in seen:
                continue
            seen.add(sitemap_url)
            result = fetch_url(sitemap_url, self.timeout)
            if result.status_code and 200 <= result.status_code < 300 and result.text.strip():
                fetched_sitemaps += 1
                urls, nested = parse_sitemap(result.text)
                discovered_urls.extend([url for url in urls if same_site(url, root_url)])
                queue.extend([url for url in nested if url not in seen][:3])
            elif result.failure_reason and result.failure_reason not in {"http_404"}:
                errors.append(f"sitemap:{sitemap_url}:{result.failure_reason}:{result.error or ''}")
                self._record_fetch_failure(
                    conn, run_id, site_id, None, "sitemap_fetch_error", sitemap_url, result
                )
        unique_urls = list(dict.fromkeys(discovered_urls))
        db.add_observation(
            conn,
            run_id,
            site_id,
            None,
            "site_sitemap_present",
            fetched_sitemaps > 0,
            root_url,
            "http_fetch:sitemap_discovery",
            f"candidate_sitemaps={len(candidate_sitemaps)}; fetched_sitemaps={fetched_sitemaps}",
            0.92,
            0.95 if fetched_sitemaps else 0.7,
            0.9,
        )
        db.add_observation(
            conn,
            run_id,
            site_id,
            None,
            "site_sitemap_url_count_estimate",
            len(unique_urls),
            root_url,
            "xml_sitemap:loc_count",
            f"unique URLs discovered from sitemap samples: {len(unique_urls)}",
            0.88 if fetched_sitemaps else 0.5,
            1.0 if fetched_sitemaps else 0.55,
            0.92 if fetched_sitemaps else 0.55,
        )
        return unique_urls

    def _collect_llms(
        self,
        conn,
        run_id: str,
        site_id: int,
        root_url: str,
        errors: list[str],
    ) -> None:
        llms_url = urllib.parse.urljoin(root_url, "/llms.txt")
        result = self._fetch_resource_with_fallback(root_url, "/llms.txt")
        llms_url = result.final_url or llms_url
        validation = validate_llms_txt(result.text, result.content_type, result.status_code)
        if result.failure_reason and result.failure_reason not in {"http_403", "http_404"}:
            errors.append(f"llms:{result.failure_reason}:{result.error or ''}")
            self._record_fetch_failure(conn, run_id, site_id, None, "llms_fetch_error", llms_url, result)
        db.add_observation(
            conn,
            run_id,
            site_id,
            None,
            "site_llms_txt_present",
            validation["present"],
            llms_url,
            "http_fetch:llms_txt",
            f"status={result.status_code}; bytes={len(result.text.encode('utf-8')) if result.text else 0}; reason={validation['reason']}",
            0.92 if result.status_code else 0.55,
            validation["completeness"],
            validation["evidence_quality"],
        )
        db.add_observation(
            conn,
            run_id,
            site_id,
            None,
            "site_llms_txt_valid",
            validation["valid"],
            llms_url,
            "llms_txt:format_validation",
            validation["reason"],
            validation["confidence"],
            validation["completeness"],
            validation["evidence_quality"],
        )

    def _fetch_page(
        self,
        url: str,
        root_url: str,
        robot_parser: urllib.robotparser.RobotFileParser | None,
    ) -> FetchResult:
        if robot_parser and not robot_parser.can_fetch(USER_AGENT, url):
            return FetchResult(url, None, None, None, "", "robots disallowed", "robots_disallowed")
        result = fetch_url(url, self.timeout)
        if should_try_render(result):
            rendered = self._render_if_allowed(url)
            if rendered.ok and render_improves(result, rendered):
                self.rendered_pages += 1
                return rendered
        if result.ok:
            analysis = analyze_html(result.text, result.final_url or url, root_url)
            if analysis["js_heavy"] and self.use_playwright:
                rendered = self._render_if_allowed(result.final_url or url)
                if rendered.ok and render_improves(result, rendered):
                    self.rendered_pages += 1
                    return rendered
        return result

    def _render_if_allowed(self, url: str) -> FetchResult:
        if not self.use_playwright:
            return FetchResult(url, None, None, None, "", "playwright disabled", "playwright_disabled")
        rendered = render_url(url, self.timeout, USER_AGENT)
        if not rendered.ok:
            return FetchResult(
                url,
                rendered.final_url,
                rendered.status_code,
                rendered.content_type,
                "",
                rendered.error,
                classify_error(rendered.error or "render_failed", rendered.status_code),
                fetch_method="playwright",
                rendered=True,
            )
        return FetchResult(
            url,
            rendered.final_url,
            rendered.status_code,
            rendered.content_type,
            rendered.html,
            None,
            None,
            fetch_method="playwright",
            rendered=True,
        )

    def _fetch_with_fallback(self, root_url: str) -> FetchResult:
        candidates = root_variants(root_url)
        return fetch_first_working(candidates, self.timeout)

    def _fetch_resource_with_fallback(self, root_url: str, path: str) -> FetchResult:
        candidates = [urllib.parse.urljoin(root, path) for root in root_variants(root_url)]
        return fetch_first_working(candidates, self.timeout)

    def _store_and_observe_page(
        self,
        conn,
        run_id: str,
        site_id: int,
        root_url: str,
        requested_url: str,
        result: FetchResult,
    ) -> tuple[int, dict[str, Any]]:
        analysis = analyze_html(result.text, result.final_url or requested_url, root_url)
        html_hash = hashlib.sha256(result.text.encode("utf-8", errors="ignore")).hexdigest()
        text_hash = hashlib.sha256(analysis["text"].encode("utf-8", errors="ignore")).hexdigest()
        raw_path = self._write_raw_html(run_id, site_id, html_hash, result.text)
        failure_reason = None
        if analysis["cloudflare_challenge"]:
            failure_reason = "cloudflare_challenge"
            self._bump_failure(failure_reason)
        elif analysis["soft_block"]:
            failure_reason = "soft_block"
            self._bump_failure(failure_reason)
        page_id = db.insert_page(
            conn,
            run_id,
            site_id,
            requested_url,
            result.final_url,
            result.status_code,
            result.content_type,
            analysis["page_type"],
            analysis["title"],
            analysis["canonical"],
            str(raw_path),
            html_hash,
            text_hash,
            analysis["word_count"],
            result.fetch_method,
            failure_reason,
            analysis["cloudflare_challenge"],
            analysis["soft_block"],
            result.rendered,
        )

        source_url = result.final_url or requested_url
        self._page_observations(conn, run_id, site_id, page_id, source_url, analysis, result)
        if failure_reason:
            db.add_failure(
                conn,
                run_id,
                site_id,
                page_id,
                source_url,
                "page_extract",
                failure_reason,
                result.status_code,
                "Fetched page appears to be an access challenge or soft block.",
            )
        return page_id, analysis

    def _write_raw_html(self, run_id: str, site_id: int, html_hash: str, text: str) -> Path:
        directory = self.raw_dir / run_id / str(site_id)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{html_hash[:16]}.html"
        path.write_text(text, encoding="utf-8", errors="ignore")
        return path

    def _page_observations(
        self,
        conn,
        run_id: str,
        site_id: int,
        page_id: int,
        source_url: str,
        analysis: dict[str, Any],
        result: FetchResult,
    ) -> None:
        observations = [
            ("page_type", analysis["page_type"], "url_path_title_heading:classifier", f"classified as {analysis['page_type']}", 0.76, 0.82, 0.7),
            ("architecture_url_depth", analysis["url_depth"], "url_path:depth", f"path depth={analysis['url_depth']}", 0.97, 1.0, 0.95),
            ("page_title_present", bool(analysis["title"]), "html:title", analysis["title"] or "no title found", 0.96, 1.0, 0.96),
            ("page_meta_description_present", bool(analysis["meta_description"]), "html:meta_description", analysis["meta_description"] or "no meta description found", 0.94, 0.95, 0.93),
            ("page_meta_robots_directives", analysis["robots_directives"], "html:meta_robots", ", ".join(analysis["robots_directives"]) or "no meta robots directives", 0.93, 0.95, 0.9),
            ("page_robots_noindex", "noindex" in analysis["robots_directives"], "html:meta_robots_noindex", ", ".join(analysis["robots_directives"]) or "no meta robots directives", 0.93, 0.95, 0.9),
            ("page_canonical_present", bool(analysis["canonical"]), "html:link_rel_canonical", analysis["canonical"] or "no canonical link found", 0.96, 1.0, 0.96),
            ("page_canonical_url", analysis["canonical"], "html:link_rel_canonical_url", analysis["canonical"] or "no canonical link found", 0.95, 1.0, 0.96),
            ("page_hreflang_count", len(analysis["hreflangs"]), "html:link_rel_alternate_hreflang", f"hreflang tags={len(analysis['hreflangs'])}", 0.92, 0.95, 0.9),
            ("page_hreflang_values", analysis["hreflang_values"], "html:hreflang_values", ", ".join(analysis["hreflang_values"]) or "[]", 0.9, 0.95, 0.88),
            ("page_schema_present", bool(analysis["schema_types"]), "html:structured_data_types", ", ".join(analysis["schema_types"]) or "no schema types found", 0.9, 0.92, 0.88),
            ("page_schema_types", analysis["schema_types"], "html:jsonld_microdata_type_extraction", ", ".join(analysis["schema_types"]) or "[]", 0.86, 0.9, 0.86),
            ("page_jsonld_valid_block_count", analysis["jsonld_valid_block_count"], "html:jsonld_parse", f"valid JSON-LD blocks={analysis['jsonld_valid_block_count']}", 0.92, 0.95, 0.9),
            ("page_jsonld_invalid_block_count", analysis["jsonld_invalid_block_count"], "html:jsonld_parse_errors", f"invalid JSON-LD blocks={analysis['jsonld_invalid_block_count']}", 0.88, 0.9, 0.84),
            ("page_breadcrumbs_present", bool(analysis["breadcrumb_present"]), "html:breadcrumb_detection", f"breadcrumb_links={analysis['breadcrumb_link_count']}", 0.84, 0.88, 0.8),
            ("page_internal_link_count", len(analysis["internal_links"]), "html:a_href_internal_links", f"internal links={len(analysis['internal_links'])}", 0.9, 0.92, 0.88),
            ("page_navigation_link_count", len(analysis["nav_links"]), "html:nav_a_href_links", f"navigation links={len(analysis['nav_links'])}", 0.88, 0.9, 0.84),
            ("page_h1_count", analysis["h1_count"], "html:h1_count", f"h1 count={analysis['h1_count']}", 0.92, 0.94, 0.9),
            ("page_word_count", analysis["word_count"], "html:visible_text_word_count", f"word count={analysis['word_count']}", 0.8, 0.86, 0.78),
            ("page_open_graph_present", bool(analysis["open_graph_tags"]), "html:open_graph_meta", f"Open Graph tags={len(analysis['open_graph_tags'])}", 0.94, 0.96, 0.92),
            ("page_open_graph_tags", analysis["open_graph_tags"], "html:open_graph_meta", str(sorted(analysis["open_graph_tags"].keys())), 0.9, 0.95, 0.9),
            ("page_twitter_card_present", bool(analysis["twitter_card_tags"]), "html:twitter_card_meta", f"Twitter card tags={len(analysis['twitter_card_tags'])}", 0.94, 0.96, 0.92),
            ("page_forms_count", analysis["forms_count"], "html:form_count", f"forms={analysis['forms_count']}", 0.88, 0.9, 0.84),
            ("page_cloudflare_challenge_detected", analysis["cloudflare_challenge"], "html:challenge_detection", "Cloudflare/challenge markers detected" if analysis["cloudflare_challenge"] else "no challenge markers detected", 0.86, 0.88, 0.82),
            ("page_soft_block_detected", analysis["soft_block"], "html:soft_block_detection", "soft-block markers detected" if analysis["soft_block"] else "no soft-block markers detected", 0.82, 0.86, 0.78),
            ("page_js_heavy_detected", analysis["js_heavy"], "html:js_heavy_detection", "JavaScript-heavy page heuristics" if analysis["js_heavy"] else "no JS-heavy heuristics", 0.76, 0.8, 0.72),
            ("page_rendered_with_playwright", result.rendered, "fetch:method", result.fetch_method, 0.98, 1.0, 0.98),
        ]
        for feature_key, value, method, evidence, confidence, completeness, quality in observations:
            db.add_observation(
                conn,
                run_id,
                site_id,
                page_id,
                feature_key,
                value,
                source_url,
                method,
                evidence,
                confidence,
                completeness,
                quality,
            )

    def _record_fetch_failure(
        self,
        conn,
        run_id: str,
        site_id: int,
        page_id: int | None,
        feature_key: str,
        source_url: str,
        result: FetchResult,
    ) -> None:
        reason = result.failure_reason or classify_error(result.error or "", result.status_code)
        self._bump_failure(reason)
        detail = result.error or f"status={result.status_code}" or reason
        db.add_failure(
            conn,
            run_id,
            site_id,
            page_id,
            source_url,
            feature_key,
            reason,
            result.status_code,
            detail,
        )
        db.add_observation(
            conn,
            run_id,
            site_id,
            page_id,
            feature_key,
            True,
            source_url,
            "fetch:error_capture",
            detail,
            0.96,
            1.0,
            0.92,
        )
        db.add_observation(
            conn,
            run_id,
            site_id,
            page_id,
            f"{feature_key}_reason",
            reason,
            source_url,
            "fetch:failure_classifier",
            detail,
            0.92,
            1.0,
            0.88,
        )

    def _record_site_rollups(
        self,
        conn,
        run_id: str,
        site_id: int,
        root_url: str,
        page_ids: list[int],
        sitemap_urls: list[str],
    ) -> None:
        rows = conn.execute(
            """
            SELECT page_id, feature_key, feature_value
            FROM observations
            WHERE run_id = ? AND site_id = ?
            """,
            (run_id, site_id),
        ).fetchall()
        depths = [
            int(db.deserialize_value(row["feature_value"]))
            for row in rows
            if row["feature_key"] == "architecture_url_depth"
        ]
        internal_counts = [
            int(db.deserialize_value(row["feature_value"]))
            for row in rows
            if row["feature_key"] == "page_internal_link_count"
        ]
        nav_counts = [
            int(db.deserialize_value(row["feature_value"]))
            for row in rows
            if row["feature_key"] == "page_navigation_link_count"
        ]
        schema_pages = len(
            [
                row
                for row in rows
                if row["feature_key"] == "page_schema_present"
                and bool(db.deserialize_value(row["feature_value"]))
            ]
        )
        breadcrumb_pages = len(
            [
                row
                for row in rows
                if row["feature_key"] == "page_breadcrumbs_present"
                and bool(db.deserialize_value(row["feature_value"]))
            ]
        )
        rendered_pages = len(
            [
                row
                for row in rows
                if row["feature_key"] == "page_rendered_with_playwright"
                and bool(db.deserialize_value(row["feature_value"]))
            ]
        )
        page_count_estimate = max(len(sitemap_urls), len(page_ids), sum(internal_counts) if internal_counts else 0)
        rollups = [
            ("site_pages_crawled", len(page_ids), "crawl_run:page_count", f"pages crawled={len(page_ids)}", 0.97, 1.0, 0.95),
            ("site_page_count_estimate", page_count_estimate, "sitemap_or_internal_link_estimate", f"sitemap_urls={len(sitemap_urls)}; internal_link_refs={sum(internal_counts) if internal_counts else 0}", 0.66 if not sitemap_urls else 0.84, 0.7 if not sitemap_urls else 0.92, 0.65 if not sitemap_urls else 0.86),
            ("site_navigation_present", any(count > 0 for count in nav_counts), "page_rollup:nav_link_counts", f"nav link counts={nav_counts[:10]}", 0.84, 0.86, 0.82),
            ("site_avg_url_depth", round(sum(depths) / len(depths), 2) if depths else 0, "page_rollup:url_depth", f"url depths={depths[:20]}", 0.92 if depths else 0.35, 0.9 if depths else 0.4, 0.9 if depths else 0.4),
            ("site_max_url_depth", max(depths) if depths else 0, "page_rollup:url_depth", f"url depths={depths[:20]}", 0.92 if depths else 0.35, 0.9 if depths else 0.4, 0.9 if depths else 0.4),
            ("site_schema_page_coverage", round(schema_pages / len(page_ids), 3) if page_ids else 0, "page_rollup:schema_present", f"schema pages={schema_pages}; pages={len(page_ids)}", 0.8, 0.84, 0.8),
            ("site_breadcrumb_page_coverage", round(breadcrumb_pages / len(page_ids), 3) if page_ids else 0, "page_rollup:breadcrumbs_present", f"breadcrumb pages={breadcrumb_pages}; pages={len(page_ids)}", 0.76, 0.78, 0.74),
            ("site_rendered_page_count", rendered_pages, "page_rollup:playwright_rendered", f"rendered pages={rendered_pages}", 0.98, 1.0, 0.98),
            ("site_failure_category_counts", self.failure_counts, "crawl_run:failure_categories", str(self.failure_counts), 0.96, 1.0, 0.92),
        ]
        for feature_key, value, method, evidence, confidence, completeness, quality in rollups:
            db.add_observation(
                conn,
                run_id,
                site_id,
                None,
                feature_key,
                value,
                root_url,
                method,
                evidence,
                confidence,
                completeness,
                quality,
            )

    def _bump_failure(self, reason: str) -> None:
        self.failure_counts[reason] = self.failure_counts.get(reason, 0) + 1


def fetch_url(url: str, timeout: int = 8, retries: int = 1) -> FetchResult:
    last: FetchResult | None = None
    for attempt in range(1, retries + 2):
        result = fetch_once(url, timeout)
        result.attempts = attempt
        last = result
        if result.ok:
            return result
        if result.failure_reason not in TRANSIENT_FAILURES:
            return result
        time.sleep(min(2.0, 0.35 * attempt))
    return last or FetchResult(url, None, None, None, "", "unattempted", "unknown")


def fetch_once(url: str, timeout: int = 8) -> FetchResult:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml,text/plain;q=0.8,*/*;q=0.5",
            "Accept-Encoding": "identity",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_BYTES)
            content_type = response.headers.get("Content-Type", "")
            text = decode_body(body, content_type, response.geturl())
            status = getattr(response, "status", None)
            return FetchResult(
                url=url,
                final_url=response.geturl(),
                status_code=status,
                content_type=content_type,
                text=text,
                error=None,
                failure_reason=None,
            )
    except urllib.error.HTTPError as exc:
        body = exc.read(min(MAX_BYTES, 250_000))
        content_type = exc.headers.get("Content-Type", "")
        return FetchResult(
            url=url,
            final_url=exc.geturl(),
            status_code=exc.code,
            content_type=content_type,
            text=decode_body(body, content_type, exc.geturl()) if body else "",
            error=f"HTTP {exc.code}",
            failure_reason=classify_error(f"HTTP {exc.code}", exc.code),
        )
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ssl.SSLError) as exc:
        return FetchResult(
            url=url,
            final_url=None,
            status_code=None,
            content_type=None,
            text="",
            error=str(exc),
            failure_reason=classify_error(str(exc), None),
        )


def fetch_first_working(urls: list[str], timeout: int = 8) -> FetchResult:
    last_result: FetchResult | None = None
    for url in urls:
        result = fetch_url(url, timeout)
        last_result = result
        if result.ok:
            return result
        if result.status_code in {401, 403, 404, 405, 429} or result.status_code is None:
            continue
        if result.text.strip() and not result.error:
            return result
    return last_result or FetchResult(url=urls[0], final_url=None, status_code=None, content_type=None, text="", error="no candidates", failure_reason="unknown")


def should_try_render(result: FetchResult) -> bool:
    if result.rendered:
        return False
    if result.failure_reason in {"soft_block", "cloudflare_challenge"}:
        return True
    if result.failure_reason == "http_403" and re.search(
        r"cloudflare|cf-challenge|checking your browser|verify you are human|captcha",
        result.text[:20000],
        re.I,
    ):
        return True
    if result.ok and len(result.text) < 15000 and re.search(r"id=['\"](__next|root|app)['\"]|window\.__|<noscript", result.text, re.I):
        return True
    return False


def render_improves(raw: FetchResult, rendered: FetchResult) -> bool:
    if not rendered.ok:
        return False
    if not raw.ok:
        return True
    return len(rendered.text) > len(raw.text) * 1.15


def decode_body(body: bytes, content_type: str | None, url: str) -> str:
    raw = body
    if url.lower().endswith(".gz") or "gzip" in (content_type or "").lower():
        try:
            raw = gzip.decompress(body)
        except OSError:
            raw = body
    charset = guess_charset(raw, content_type)
    return raw.decode(charset, errors="replace")


def classify_error(error: str, status_code: int | None) -> str:
    lower = (error or "").lower()
    if status_code:
        if status_code == 403:
            return "http_403"
        if status_code == 404:
            return "http_404"
        if status_code == 429:
            return "http_429"
        if status_code == 405:
            return "http_405"
        if 500 <= status_code <= 599:
            return f"http_{status_code}"
        return f"http_{status_code}"
    if "timed out" in lower or "timeout" in lower:
        return "timeout"
    if "certificate" in lower or "ssl" in lower or "tls" in lower:
        return "ssl"
    if "getaddrinfo failed" in lower or "name or service" in lower or "nodename" in lower:
        return "dns"
    if "cloudflare" in lower or "challenge" in lower:
        return "cloudflare_challenge"
    if "playwright_unavailable" in lower:
        return "playwright_unavailable"
    if "connection" in lower or "forcibly closed" in lower or "reset" in lower:
        return "connection"
    return "unknown"


def normalize_root_url(domain_or_url: str) -> str:
    value = domain_or_url.strip()
    if not value.startswith(("http://", "https://")):
        value = "https://" + value
    parsed = urllib.parse.urlparse(value)
    host = parsed.netloc or parsed.path
    return f"{parsed.scheme}://{host.strip('/')}/"


def root_variants(root_url: str) -> list[str]:
    parsed = urllib.parse.urlparse(root_url)
    host = parsed.netloc.lower().split(":")[0]
    bare = host[4:] if host.startswith("www.") else host
    variants = [
        f"https://{host}/",
        f"https://www.{bare}/",
        f"http://{host}/",
        f"http://www.{bare}/",
    ]
    return list(dict.fromkeys(variants))


def canonical_host(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def same_site(url: str, root_url: str) -> bool:
    return canonical_host(url) == canonical_host(root_url)


def same_url(url_a: str, url_b: str) -> bool:
    parsed_a = urllib.parse.urlparse(url_a)._replace(fragment="")
    parsed_b = urllib.parse.urlparse(url_b)._replace(fragment="")
    return parsed_a.geturl().rstrip("/") == parsed_b.geturl().rstrip("/")


def guess_charset(body: bytes, content_type: str | None = None) -> str:
    if content_type:
        match = re.search(r"charset=([A-Za-z0-9_-]+)", content_type, flags=re.I)
        if match:
            return match.group(1)
    head = body[:2048].decode("ascii", errors="ignore")
    match = re.search(r"charset=['\"]?([A-Za-z0-9_-]+)", head, flags=re.I)
    return match.group(1) if match else "utf-8"


def extract_sitemap_urls_from_robots(text: str, root_url: str) -> list[str]:
    urls: list[str] = []
    for line in text.splitlines():
        if line.lower().startswith("sitemap:"):
            _, value = line.split(":", 1)
            urls.append(urllib.parse.urljoin(root_url, value.strip()))
    return urls


def parse_sitemap(text: str) -> tuple[list[str], list[str]]:
    urls: list[str] = []
    nested_sitemaps: list[str] = []
    try:
        root = ET.fromstring(text.encode("utf-8", errors="ignore"))
        root_tag = strip_xml_ns(root.tag).lower()
        for loc in root.iter():
            if strip_xml_ns(loc.tag).lower() == "loc" and loc.text:
                value = loc.text.strip()
                if root_tag == "sitemapindex":
                    nested_sitemaps.append(value)
                else:
                    urls.append(value)
    except ET.ParseError:
        values = re.findall(r"<loc>\s*([^<]+)\s*</loc>", text, flags=re.I)
        for value in values:
            cleaned = value.strip()
            if cleaned.lower().endswith((".xml", ".xml.gz")) or "sitemap" in cleaned.lower():
                nested_sitemaps.append(cleaned)
            else:
                urls.append(cleaned)
    return urls, nested_sitemaps


def strip_xml_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def select_representative_urls(
    root_url: str,
    homepage_links: list[dict[str, Any]],
    sitemap_urls: list[str],
    max_pages: int,
) -> list[str]:
    selected = [root_url]
    candidates = [
        url
        for url in list(dict.fromkeys([link["url"] for link in homepage_links] + sitemap_urls))
        if same_site(url, root_url)
    ]
    by_type: dict[str, list[str]] = {page_type: [] for page_type in PAGE_TYPE_TARGETS}
    for url in candidates:
        page_type = classify_page_type(url, "", [])
        if page_type in by_type:
            by_type[page_type].append(url)
    for page_type in PAGE_TYPE_TARGETS:
        if len(selected) >= max_pages:
            return selected[:max_pages]
        for url in by_type.get(page_type, []):
            if url not in selected:
                selected.append(url)
                break
    lower_map = {url: urllib.parse.urlparse(url).path.lower() for url in candidates}
    for hint in REPRESENTATIVE_HINTS:
        if len(selected) >= max_pages:
            return selected[:max_pages]
        for url, path in lower_map.items():
            if hint in path and url not in selected:
                selected.append(url)
                break
    for url in candidates:
        if url not in selected:
            selected.append(url)
        if len(selected) >= max_pages:
            break
    return selected[:max_pages]


def validate_llms_txt(text: str, content_type: str | None, status_code: int | None) -> dict[str, Any]:
    if not status_code or not (200 <= status_code < 300) or not text.strip():
        return {
            "present": False,
            "valid": False,
            "reason": f"not fetched as text; status={status_code}",
            "confidence": 0.9 if status_code else 0.55,
            "completeness": 1.0 if status_code else 0.6,
            "evidence_quality": 0.9 if status_code else 0.55,
        }
    stripped = text.strip()
    lower = stripped[:5000].lower()
    if "<html" in lower or "<!doctype html" in lower:
        return {
            "present": False,
            "valid": False,
            "reason": "HTML returned at /llms.txt, likely soft 404 or route fallback",
            "confidence": 0.92,
            "completeness": 0.8,
            "evidence_quality": 0.86,
        }
    has_markdown_heading = stripped.startswith("#") or "\n#" in stripped[:1000]
    has_markdown_links = bool(re.search(r"\[[^\]]+\]\(https?://", stripped))
    has_section = bool(re.search(r"^##?\s+\w+", stripped, flags=re.M))
    valid = has_markdown_heading and (has_markdown_links or has_section)
    return {
        "present": True,
        "valid": valid,
        "reason": "valid markdown-like llms.txt" if valid else "text fetched but does not match expected markdown-like llms.txt structure",
        "confidence": 0.88 if valid else 0.72,
        "completeness": 0.95 if valid else 0.75,
        "evidence_quality": 0.9 if valid else 0.68,
    }


def primary_failure_reason(counts: dict[str, int]) -> str | None:
    if not counts:
        return None
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]
