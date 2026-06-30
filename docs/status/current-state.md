# SEO Skytree Current State

SEO Skytree is an Observatory and Pattern Intelligence Platform. Treat Pattern as the primary object. Audits, recommendations, reports, and scores are downstream consumers.

This document reflects the current local repository state after the crawler, observatory, validation, red-team, and Skytree Intelligence work.

## What Works

- The crawler can analyze a single domain or seed corpus and persist structured observations to SQLite.
- The crawler records evidence for observations, including source URL, extraction method, timestamp, confidence, completeness, and evidence quality.
- Seed corpus crawling supports offset, limit, max pages, timeouts, dry run, parallel workers, checkpointing, and failure isolation.
- The extraction pipeline detects common architecture, navigation, metadata, robots, sitemap, canonical, hreflang, schema, Open Graph, Twitter card, breadcrumb, page type, llms.txt, and page-count signals.
- Pattern mining can compute prevalence, co-occurrence, industry baselines, deviations, clusters, trends, and evidence-linked pattern reports.
- Pattern validation promotes mined signals into first-class Pattern Catalog objects with lifecycle state, separate observed/correlated/experimental/Google validation dimensions, supporting observations, evidence, websites, industries, frequency, stability, trend, and graph relationships.
- Pattern relationships now use Observatory graph semantics: `supports`, `requires`, `strengthens`, `conflicts_with`, `replaces`, `precedes`, `follows`, and `co_occurs_with`.
- Pattern experiments are registered independently of validation claims so experiments can later strengthen or weaken patterns.
- Pattern exports are available through `patterns-export` and dashboard APIs for downstream products.
- Site analysis can crawl or reuse a domain analysis, compare it to the current pattern library, score categories, and generate evidence-backed reports as a consumer of Observatory patterns.
- Observatory validation and red-team reports exist and identify repeated recommendation quality issues.
- Skytree Intelligence now stores outcome metrics, profiles, performance tiers, matched controls, and outcome-peer pattern candidates.
- Skytree Intelligence correctly labels current peer groups as `unverified_proxy_only` when direct outcome metrics are absent.
- The local dashboard can expose Pattern Catalog objects, Pattern Graph edges, experiment registry rows, observed sites, observations, evidence, crawl history, validation outputs, and analysis views.

## What Is Not Trustworthy Yet

- Recommendations are not trustworthy enough for autonomous client SEO decisions.
- Existing site-analysis recommendations still require human review, Google-documentation checks, business-fit checks, and outcome validation.
- Current "top performer" pattern logic in legacy reports is based on research richness and observation depth, not proven organic search success.
- Skytree Intelligence has the data model for outcome-supported peers, but current local outcome coverage is proxy-only.
- Current outcome signals are mainly indexed-page and business-size proxies, not traffic, ranking keywords, backlinks, authority, or brand demand.
- Pattern confidence can be statistically high while practical usefulness is low.
- Some high-frequency recommendations are generic or weakly causal, especially robots directive details, Open Graph fields, raw internal-link thresholds, and word-count thresholds.
- No client-facing recommendation should be promoted solely because it appears in Skytree's pattern database.
- Pattern lifecycle state is not causal proof. `Observed`, `Repeated`, `Candidate`, `Strong`, and `Established` describe evidence maturity, not guaranteed SEO impact.

## Known Limitations

- The corpus is still small relative to the goal of statistically robust cross-industry research.
- The corpus overrepresents sites that are crawlable, accessible, and research-rich.
- JavaScript rendering improves coverage but does not guarantee full parity with Googlebot or modern AI crawlers.
- Some sites block crawling, challenge automated requests, or expose incomplete public markup.
- Public page-count and search-result estimates are unstable and should be treated as low-confidence proxies.
- Outcome data is not yet imported from paid or verified sources such as Ahrefs, Semrush, Search Console, Similarweb, or internal analytics.
- Causality is not established. Most mined relationships are correlations or recurring co-occurrences.
- Industry baselines depend on current corpus balance and should be revisited as the corpus grows.
- Trend analysis is limited by the number and spacing of historical observations.
- Validation reports are useful but still partially heuristic.
- The README still describes the original design foundation and does not fully reflect the current feature set.

## How To Run The Crawler

Initialize the database if needed:

```powershell
python run_skytree.py init-db
```

Crawl one domain:

```powershell
python run_skytree.py crawl-domain example.com --industry saas --max-pages 5 --timeout 30
```

Run a safe seed-corpus smoke test:

```powershell
python run_skytree.py crawl-seed-500 --offset 0 --limit 10 --max-pages 1 --timeout 20 --workers 5
```

Preview a seed run without crawling:

```powershell
python run_skytree.py crawl-seed-500 --offset 0 --limit 10 --max-pages 1 --dry-run
```

Useful crawler controls:

- `--offset`: resume from a seed row.
- `--limit`: cap the number of sites in the batch.
- `--max-pages`: cap pages per site.
- `--timeout`: per-request/page timeout used by the crawler.
- `--site-timeout`: hard per-site timeout for batch crawls.
- `--batch-timeout`: hard batch timeout.
- `--workers`: parallel worker count.
- `--no-playwright`: disable browser rendering.
- `--quiet`: reduce progress output.
- `--dry-run`: show selected seed rows without crawling.

Do not run large crawls during feature freeze unless explicitly approved.

## How To Run Patterns

Compute pattern statistics and write the default report:

```powershell
python run_skytree.py patterns
```

Write a specific report path:

```powershell
python run_skytree.py patterns --report reports\pattern_discoveries.md
```

Compute database pattern tables without writing a report:

```powershell
python run_skytree.py patterns --no-report
```

Current pattern reports are observational. They should not be treated as causal SEO proof.

Promote mined signals into first-class Pattern objects:

```powershell
python run_skytree.py patterns-validate
```

Export Pattern intelligence for other products:

```powershell
python run_skytree.py patterns-export --format json --out data\processed\patterns.json
python run_skytree.py patterns-export --format jsonl --out data\processed\patterns.jsonl
```

Use hypothesis-only mode only for non-admitted legacy data:

```powershell
python run_skytree.py patterns-validate --source-dataset mixed_legacy --hypothesis-only
```

## How To Run Site Analysis

Analyze a domain and generate a report:

```powershell
python run_skytree.py analyze-site example.com --industry saas --max-pages 5 --timeout 30
```

Analyze from existing observations without crawling:

```powershell
python run_skytree.py analyze-site example.com --industry saas --no-crawl
```

Write reports to a specific directory:

```powershell
python run_skytree.py analyze-site example.com --industry saas --report-dir reports
```

Do not use site-analysis output as client-facing recommendations without human review and outcome-supported validation. Site analysis is a consumer, not the Observatory core.

## How To Run Intelligence

Run Skytree Intelligence using only current local Skytree observations:

```powershell
python run_skytree.py intelligence --report reports\skytree_intelligence.md
```

Import manual outcome data from a CSV:

```powershell
python run_skytree.py intelligence --csv data\outcomes.csv --report reports\skytree_intelligence.md
```

Supported CSV columns:

```text
domain, industry, source, confidence, estimated_organic_traffic, estimated_ranking_keyword_count, referring_domains, domain_authority, authority_score, indexed_page_count_estimate, brand_search_demand_proxy, business_size_proxy, domain_age_years
```

Optional public enrichment flags exist but should be used carefully:

```powershell
python run_skytree.py intelligence --rdap --search-counts --report reports\skytree_intelligence.md
```

`--rdap` and `--search-counts` may require network access and produce proxy or low-confidence metrics. They are not replacements for verified traffic, keyword, backlink, or authority data.

Current Intelligence status:

- Latest run saw 286 sites.
- 572 outcome metrics were written.
- All 286 profiles are currently `unverified_proxy_only`.
- Direct outcome metric coverage is currently zero for organic traffic, ranking keyword count, referring domains, authority scores, and brand/search demand.

## Dashboard

Start the local dashboard:

```powershell
python run_skytree.py serve --port 8765
```

Then open:

```text
http://127.0.0.1:8765
```

Use the dashboard for inspection and evidence navigation, not final decision-making.

## Validation And Reports

Run observation validation:

```powershell
python run_skytree.py validate --sample-size 50 --report reports\accuracy_report.md
```

Run observatory validation:

```powershell
python run_skytree.py validate-observatory --limit 50 --report reports\observatory_validation.md
```

Existing reports to consult:

- `reports/pattern_discoveries.md`
- `reports/observatory_validation.md`
- `reports/red_team_evaluation.md`
- `reports/skytree_intelligence.md`

## What Not To Do Yet

- Do not build new features during feature freeze.
- Do not optimize crawler performance unless explicitly unfrozen.
- Do not expand the corpus with another large crawl without approval.
- Do not treat research-rich peers as proven search winners.
- Do not publish site-analysis recommendations as client advice.
- Do not claim causality from pattern prevalence or co-occurrence.
- Do not use proxy-only Intelligence tiers as proof of organic performance.
- Do not tune recommendations until direct outcome data exists.
- Do not migrate data into FirstVault yet; only plan the boundary.
- Do not make changes to Honest Lenses, Jobs.vision, Slipstream SEO, Paladin Compliance, or other client projects from Skytree output yet.
