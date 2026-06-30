# Admission Framework

Generated: 2026-06-30

## Admission States

1. Candidate
   - Discovered from a source.
   - Not eligible for pattern mining.

2. Evidence collected
   - Candidate has one or more evidence records.
   - Evidence may be direct, authority, recognition, or proxy.

3. Evidence validated
   - Source, timestamp, collection method, metric definition, and confidence are present.
   - Evidence is fresh enough for its category.

4. Admission review
   - Candidate receives a recommendation.
   - Human review status is pending, approved, rejected, or deferred.

5. Verified Observatory member
   - Candidate is admitted.
   - Eligible for mining.

6. Periodic revalidation
   - Evidence is refreshed on schedule.
   - Admission can be renewed, downgraded, or removed.

7. Removed / expired
   - Candidate no longer has valid evidence or no longer fits the admission reason.

## Admission Paths

### Outcome-Supported Admission

Required:

- At least one direct outcome metric from Search Console, Ahrefs, Semrush, DataForSEO, Sistrix, Similarweb, or another documented search/traffic dataset.
- Source confidence >= 0.70.
- Evidence freshness <= 180 days for traffic/ranking metrics.
- Industry-normalized outcome percentile meets threshold.
- Human review completed unless a preapproved objective rule is later implemented.

Recommended:

- Two independent sources, for example Semrush plus Ahrefs, or Search Console plus DataForSEO.
- At least one authority corroboration source.
- At least one page/query/source example that explains what the site wins for.

### Manual Expert Admission

Required:

- Named reviewer.
- Written admission reason.
- Supporting evidence attached.
- Explicit flag that manual admission is allowed.
- Revalidation date.

Manual admission is appropriate for government reference sites, canonical academic resources, official standards bodies, or regulated-industry authorities where search success may not be captured well by commercial SEO tools.

## Admission Score

The admission score is not a generic SEO score. It estimates whether a site is a defensible search winner.

```
Admission Score =
  Direct Outcome Score
+ Authority Corroboration Score
+ Source Independence Score
+ Recognition Score
+ Stability Score
- Evidence Risk Penalty
```

Maximum score: 100.

| Component | Max Points | Objective Inputs |
| --- | ---: | --- |
| Direct Outcome Score | 40 | Organic traffic percentile, ranking keyword percentile, top-position keyword count, Search Console clicks/impressions |
| Authority Corroboration Score | 15 | Referring domains, authority score, domain authority, DR, trust flow |
| Source Independence Score | 15 | Number of independent sources, source type diversity, first-party/third-party agreement |
| Recognition Score | 10 | Official association status, government recognition, regulated registry status, objective awards |
| Stability Score | 10 | Evidence persistence across revalidation periods, domain age/history, ranking stability |
| Evidence Freshness Score | 10 | Age-adjusted validity of evidence |
| Evidence Risk Penalty | -30 | Proxy-only evidence, stale evidence, unverifiable source, unclear licensing, single-source fragility |

## Admission Thresholds

| Decision | Threshold |
| --- | --- |
| Admit as outcome_supported | Score >= 75, direct outcome score >= 25, and no critical legal/source gaps |
| Admit as manually_selected | Explicit reviewer approval plus score >= 60 or documented exception |
| Defer | Score 45 to 74 or evidence incomplete |
| Reject | Score < 45, proxy-only, stale, or contradicted evidence |

## Non-Admissible Evidence By Itself

- Indexed page estimates.
- Sitemap URL counts.
- CrUX eligibility.
- Common Crawl presence.
- Tranco rank.
- Cloudflare Radar presence.
- Public company status.
- Brand fame.
- Awards without objective criteria.
- "Industry leader" claims without search outcome metrics.

## Revalidation Rules

| Evidence Type | Refresh Window | Expiration Rule |
| --- | ---: | --- |
| Search Console | 90 days | Expire admission support after 180 days |
| Ahrefs/Semrush/DataForSEO/Sistrix | 90 days | Expire admission support after 180 days |
| Authority/link metrics | 180 days | Expire after 365 days |
| Association/government recognition | 365 days | Expire after 540 days unless static registry |
| Proxy/context metrics | 180 days | Never sufficient for renewal alone |

## Removal Rules

Remove or downgrade an Observatory member when:

- Direct evidence expires.
- Revalidation drops below threshold for two consecutive cycles.
- Source terms no longer permit use.
- Domain redirects to a materially different site.
- Site changes industry or business model.
- Manual admission reason is no longer true.

