# SEO Skytree Extraction Pipeline

The extraction pipeline turns websites into structured research observations.

## Pipeline Overview

1. Candidate discovery
2. Corpus qualification
3. Crawl planning
4. Fetch and render
5. Page classification
6. Feature extraction
7. Link graph construction
8. Quality assurance
9. Normalization into feature tables
10. Pattern mining input export

## 1. Candidate Discovery

Candidate sources:

- Search result samples across industry query sets.
- Public directories and awards lists, where available.
- Known high-performing niche sites.
- Institutional/government/education lists for structure benchmarks.
- Third-party visibility tools.
- Existing owned Search Console exports later, only for owned projects.

Each candidate receives a preliminary industry stratum and inclusion rationale.

## 2. Corpus Qualification

A domain is accepted into the success corpus only when it has at least two independent success evidence records.

Qualification checks:

- Not primarily spam, doorway, parasite SEO, or expired-domain abuse.
- Has meaningful organic visibility or institutional authority for its category.
- Can be crawled ethically and technically.
- Fits an underfilled stratum or cohort.
- Does not cause one parent company, CMS, or template family to dominate the sample.

## 3. Crawl Planning

Discovery order:

1. robots.txt
2. XML sitemaps listed in robots.txt
3. Common sitemap locations
4. Homepage links
5. Navigation links
6. Internal crawl expansion
7. Known page-type URL patterns

The crawler should respect robots directives, crawl delay when present, and conservative rate limits.

Per-domain crawl caps:

- Pilot: 50 pages per domain.
- Deep crawl: 500 pages per domain for selected sites.
- Large publisher/directory cap: sample by section and template instead of crawling every URL.

## 4. Fetch and Render

Capture both raw and rendered states:

- HTTP status and headers.
- Raw HTML.
- Rendered DOM after JavaScript.
- Screenshot for visual QA.
- Mobile and desktop render status for selected pages.
- Redirect chain.
- Canonical target.
- Indexability signals.

The rendered state matters for modern JavaScript sites, but raw HTML remains important for crawlability.

## 5. Page Classification

Classify pages into stable types:

- Homepage
- Service
- Product
- Category
- Subcategory
- Location
- Article
- Guide
- Comparison
- FAQ
- Directory listing
- Profile
- Author
- About
- Contact
- Pricing
- Legal/policy
- Search/results
- Pagination
- Unknown

Classification can begin rule-based and later use a supervised model trained from audited samples.

## 6. Feature Extraction

### Architecture

Extract:

- URL hierarchy and path depth.
- Click depth from homepage.
- Main nav, footer nav, sidebar nav.
- Breadcrumb presence and coverage.
- Taxonomy terms and section structure.
- Pagination patterns.
- Faceted navigation patterns.
- Internal link graph metrics.
- Orphan and near-orphan pages.

### Content

Extract:

- Homepage modules and ordering.
- Service/product page sections.
- Programmatic page templates.
- Blog/editorial strategy signals.
- Evergreen guide structure.
- Comparison page formats.
- FAQ blocks.
- Content freshness signals.
- Duplicate and thin content risk.

### Technical SEO

Extract:

- Canonicals.
- Robots meta and X-Robots-Tag.
- robots.txt.
- XML sitemaps.
- Schema and structured data.
- HTTP status chains.
- Rendering differences.
- Metadata.
- Image dimensions, alt text, lazy loading, and modern formats.
- Core Web Vitals from CrUX where available and lab Lighthouse where needed.

### Authority and Trust

Extract:

- About page.
- Contact page.
- Author/expert pages.
- Review and testimonial evidence.
- Citation or association references.
- External authority and citation proxies where available.
- Topical authority and entity authority signals.
- Business address, phone, and service area.
- Policies, editorial standards, privacy, terms.
- Ownership and authorship transparency.

### UX and Conversion

Extract:

- Primary CTAs.
- Forms.
- Quote/demo/contact flows.
- Pricing presence.
- Social proof.
- Trust badges.
- Navigation clarity.
- Mobile layout issues.
- Obstructive overlays.

### AI Search Readiness

Extract:

- Clear answer blocks.
- Concise entity summaries.
- FAQ and Q&A structures.
- Schema entities and relationships.
- Citation-friendly sections.
- llms.txt presence and parseability.
- Chunking and heading structure.
- Internal knowledge organization.
- Pages likely to answer factual, comparative, local, or transactional AI queries.

## 7. Link Graph Construction

Build directed graphs at domain level:

- Page nodes.
- Internal links as edges.
- Edge labels for nav, body, footer, breadcrumb, pagination, related content, canonical, hreflang.
- PageRank-like internal authority.
- Click-depth distribution.
- Section-level link density.
- Hubs, authorities, isolated pages, and dead ends.

## 8. Quality Assurance

QA checks:

- Manual audit sample of at least 5 percent of crawled domains in pilot waves.
- Extractor precision and recall checks for important features.
- Screenshot review for layout and rendering failures.
- HTML/rendered DOM diff review for JavaScript-heavy sites.
- Duplicate URL normalization checks.
- Robots and crawl ethics review.

Every feature should distinguish:

- Present
- Absent
- Not applicable
- Unknown
- Extraction failed

Absent and failed are not the same.

## 9. Normalization

All extractors should write to a generic feature observation table:

- entity_type
- entity_id
- feature_key
- feature_value
- feature_value_type
- extractor_name
- extractor_version
- confidence
- failure_mode

This lets pattern mining operate across heterogeneous feature types.

## 10. Export to Pattern Mining

Pattern mining datasets should be produced as:

- Domain-level feature matrix.
- Page-level feature matrix.
- Page-type-specific matrices.
- Industry-stratified matrices.
- Time-windowed matrices.
- Link graph metrics.
- Outcome/evidence tables.

Exports should be immutable and tied to a crawl wave.

## External Measurement Integrations

Recommended integrations when available:

- Chrome UX Report for real-user Core Web Vitals.
- Lighthouse for lab diagnostics.
- SERP APIs for query-set observations.
- Third-party visibility data for qualification only, not as sole truth.
- AI answer/citation tracking for fixed query sets, with volatility marked.
- Google Search Console only for owned projects in Phase 7.

## Ethical and Legal Guardrails

- Respect robots.txt and site terms where applicable.
- Use conservative crawl rates.
- Store only the data needed for research.
- Do not republish scraped content.
- Record source URLs for evidence without cloning competitor assets.
- Use aggregated pattern evidence, not copied page layouts.
