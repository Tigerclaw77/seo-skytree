# SEO Skytree

SEO Skytree is an observatory for discovering which structural website patterns consistently appear across sophisticated modern search properties.

The system is not an SEO audit tool, implementation engine, report generator, or single-website optimizer. It is a Pattern Intelligence Platform: assemble a balanced corpus, extract repeatable observations, mine statistically recurring patterns, maintain a pattern graph, generate experiments, and expose structural intelligence to downstream products.

## Current Scope

This repository currently contains the Observatory foundation and Pattern Intelligence layer:

- Research methodology: [docs/methodology.md](docs/methodology.md)
- Data model: [docs/data-model.md](docs/data-model.md)
- Extraction pipeline: [docs/extraction-pipeline.md](docs/extraction-pipeline.md)
- Pattern mining and intelligence model: [docs/pattern-mining-and-scoring.md](docs/pattern-mining-and-scoring.md)
- Implementation plan: [docs/implementation-plan.md](docs/implementation-plan.md)
- Balanced corpus strata: [config/corpus-strata.yaml](config/corpus-strata.yaml)
- Pattern record schema: [schemas/pattern.schema.json](schemas/pattern.schema.json)
- Site observation schema: [schemas/site-observation.schema.json](schemas/site-observation.schema.json)
- Scoring run schema: [schemas/scoring-run.schema.json](schemas/scoring-run.schema.json)

No changes have been made to Honest Lenses, Slipstream SEO, Jobs.vision, Paladin Compliance, or any other project.

## Research Principle

SEO Skytree treats search success as an observed outcome, not a consultant opinion. The primary object is the Pattern. Websites, audits, recommendations, reports, and scores are consumers of Pattern intelligence, not the center of the system.

The system separates:

- Observations: what was found on a crawled site or page.
- Features: normalized, machine-readable measurements derived from observations.
- Patterns: first-class structural intelligence objects with lifecycle state, independent validation dimensions, evidence, supporting websites, industries, frequency, stability, trend, and relationships.
- Pattern Graph: relationships where patterns support, require, strengthen, conflict with, replace, precede, follow, or co-occur with other patterns.
- Experiments: proposed or completed validation work that can strengthen or weaken patterns later.
- Consumers: audits, recommendations, scores, reports, Aether Phoenix, Slipstream SEO, FirstVault, and future SaaS products.

Observed, correlated, experimentally validated, and Google documented are independent validation dimensions. They are never merged into a single generic confidence claim.

## Phase Map

1. Build a balanced research corpus across industries.
2. Extract architecture, content, technical, trust, UX, conversion, and AI-search-readiness features.
3. Mine recurring patterns by frequency, cohort, and feature combinations.
4. Promote mined signals into versioned Pattern objects.
5. Build the Pattern Graph and lifecycle evidence.
6. Generate experiments from patterns.
7. Expose Pattern intelligence as a service for downstream consumers.
8. Let audits, recommendations, reports, and product-specific prioritization live outside the Observatory core.

## Pattern Export Boundary

Pattern consumers should use the Pattern service/export layer, not report files:

```powershell
python run_skytree.py patterns-validate
python run_skytree.py patterns-export --format json --out data/processed/patterns.json
python run_skytree.py patterns-export --format jsonl --out data/processed/patterns.jsonl
```

Dashboard API endpoints:

- `/api/pattern-catalog`
- `/api/pattern-graph`
- `/api/pattern-experiments`

## Source Anchors

The design aligns with public search documentation where possible, including:

- Google Search Central SEO Starter Guide: https://developers.google.com/search/docs/fundamentals/seo-starter-guide
- Google Search Central generative AI search guidance: https://developers.google.com/search/docs/fundamentals/ai-optimization-guide
- Google Search Central structured data introduction: https://developers.google.com/search/docs/appearance/structured-data/intro-structured-data
- Google Search Central robots.txt documentation: https://developers.google.com/search/docs/crawling-indexing/robots/intro
- Google Search Central sitemaps documentation: https://developers.google.com/search/docs/crawling-indexing/sitemaps/overview
- Schema.org vocabulary: https://schema.org/
- llms.txt proposal: https://llmstxt.org/

Search systems and AI answer surfaces change quickly, so evidence extracted by SEO Skytree is versioned by date, source, extractor, and scoring model.
