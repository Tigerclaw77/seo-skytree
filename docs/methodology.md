# SEO Skytree Research Methodology

## Research Question

What website patterns consistently appear across successful sites in modern organic search and AI-mediated search, across industries, without copying individual competitors?

SEO Skytree studies recurring patterns across a large balanced corpus. It looks for persistent relationships between site features and search success, while explicitly marking uncertainty.

## Definitions

### Website Success

A site can enter the success corpus only when at least two independent evidence sources support that it performs well for its role and industry.

Candidate evidence sources:

- Organic visibility across non-branded queries.
- Ranking persistence across multiple observation windows.
- Estimated organic traffic from third-party visibility tools.
- Page-level SERP presence across different intents.
- Referring domains or high-quality citation footprint.
- Brand/entity demand relative to niche size.
- Presence in AI answer citations for relevant factual or commercial queries.
- Public operational signals such as active content freshness, clear ownership, or known institutional authority.

The evidence source is recorded. The system does not assume any one tool has ground truth.

### Control and Benchmark Sites

Not every site in the corpus is a commercial success exemplar.

- Government and education sites are included primarily for structure, taxonomy, accessibility, and information architecture benchmarks.
- Weak or average sites are included in comparison cohorts so anti-patterns and effect direction can be measured.
- Known spam, parasite, expired-domain, and doorway patterns are excluded from the main success corpus unless explicitly studied as anti-pattern examples.

## Corpus Design

SEO Skytree uses stratified sampling to avoid overweighting any single industry.

Core strata:

- SaaS
- Healthcare
- Legal
- Home services
- Local businesses
- E-commerce
- Publishers
- Directories
- B2B services
- Financial
- Education
- Government
- High-performing niche sites

Recommended targets:

- Pilot corpus: 40 successful domains per stratum, 520 total domains.
- Stable corpus: 100 successful domains per stratum, 1,300 total domains.
- Comparison corpus: 25 to 50 weaker or average domains per stratum.
- Page sampling: up to 50 representative pages per domain, capped by page type.

Per-domain weighting prevents a large publisher or directory from dominating page-level results.

## Page Sampling

Each crawl should attempt to collect these page types when present:

- Homepage
- Primary navigation pages
- Service or product pages
- Location pages
- Category and subcategory pages
- Blog or editorial pages
- Evergreen guides
- Comparison pages
- FAQ pages
- About page
- Contact page
- Pricing page
- Reviews or testimonials page
- Author or expert profile pages
- Search, listing, pagination, and faceted pages where indexable

The system records absent page types because absence can itself be a signal.

## Observation Waves

Search changes over time. Corpus observations should be collected in waves.

- Pilot wave: one crawl and one SERP/AI visibility snapshot.
- Validation wave: repeat after 30 days.
- Stable wave: repeat quarterly.
- Model refresh: recompute pattern frequencies after every major crawl wave.

Patterns can be marked emerging, stable, declining, or deprecated only after multiple waves.

## Measurement Levels

SEO Skytree records evidence at four levels:

- Domain level: industry, authority proxies, corpus membership, overall architecture.
- Section level: blog, product, services, locations, resources, directory, docs.
- Page level: templates, metadata, schema, content structure, conversion elements.
- Element level: headings, nav links, CTAs, forms, breadcrumbs, schema nodes, answer blocks.

This prevents page-level observations from being mistaken for whole-site patterns.

## Bias Controls

Required controls:

- Balance by industry stratum.
- Balance by site size buckets.
- Balance by business model where possible.
- Separate national, local, marketplace, editorial, and institutional sites.
- Track extractor failures separately from feature absence.
- Distinguish correlation from causation.
- Record confidence intervals for prevalence.
- Version every crawl, extractor, pattern library, and scoring run.

## Pattern Confidence

Confidence is based on evidence quality, not enthusiasm.

High confidence:

- Observed across at least 300 successful domains.
- Present across at least 8 strata or clearly concentrated in a justified stratum.
- Wilson confidence interval half-width is 5 percentage points or less for the relevant cohort.
- Extractor precision has been manually audited.
- Direction is stable across at least two observation waves.

Medium confidence:

- Observed across at least 100 successful domains.
- Present across multiple strata or one large specialized stratum.
- Confidence interval is useful but wider.
- Extractor is plausible but not fully audited.

Low confidence:

- Small sample, volatile result, emerging behavior, or manual interpretation required.
- Kept in the library only as provisional evidence.

## What the System Must Not Do

- It must not infer a ranking factor solely from correlation.
- It must not copy competitor page structures as prescriptions.
- It must not let one vertical define the universal pattern set.
- It must not treat AI-generated summaries as stable ground truth.
- It must not score owned projects until the pattern library and scoring model are defined.

## Research Outputs

Each research cycle should produce:

- Corpus manifest.
- Crawl manifest.
- Feature dataset.
- Pattern frequency report.
- Pattern library update.
- Anti-pattern update.
- Scoring model version.
- Research notes with uncertainty and open questions.
