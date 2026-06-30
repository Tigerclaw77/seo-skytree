# Observatory Acquisition Strategy

Generated: 2026-06-30

## Mission

SEO Skytree's Observatory should only learn from websites that can be defended as search winners with evidence. Candidate discovery is cheap; admission is expensive and deliberately conservative.

The core operating question is:

> How do we continuously discover, verify, and admit websites that genuinely dominate search?

## Operating Principles

1. Candidates are not evidence.
2. Page count, brand fame, crawlability, or "well known" status never qualifies a site by itself.
3. A site becomes an Observatory member only after objective evidence and an admission decision.
4. Every admitted site must have a durable admission reason, evidence source, timestamp, confidence, and reviewer or rule version.
5. Pattern mining must refuse to run when verified coverage is too thin.
6. Proxies can help prioritize review, but they cannot substitute for outcome evidence.

## Candidate Sources

The fastest acquisition path is a layered funnel:

1. Broad candidate discovery from public lists, directories, associations, public company lists, CrUX, Tranco, Common Crawl, Cloudflare Radar, government lists, and curated imports.
2. Evidence enrichment from Search Console, Ahrefs, Semrush, Moz, Majestic, DataForSEO, CSV imports, public datasets, and manual evidence.
3. Admissions review using objective thresholds and source-confidence rules.
4. Periodic revalidation to remove stale, unsupported, or no-longer-dominant sites.

## Recommended First Acquisition Track

Start with sources that maximize defensibility per unit of effort:

1. CSV imports from Ahrefs or Semrush exports.
   - Best near-term path because they provide organic traffic, keyword count, and authority/backlink metrics in bulk.
   - Data should be stored with export date, account/source, metric definitions, and confidence.

2. Search Console imports for owned or authorized properties.
   - Highest confidence for actual Google organic visibility.
   - Low coverage, but excellent for calibration and validating third-party estimates.

3. DataForSEO SERP/rank and keyword APIs.
   - Useful for repeatable rank checks at scale.
   - Paid, but cleaner than scraping.

4. Official association and government directories.
   - Strong for candidate discovery and legitimacy signals.
   - Usually not outcome evidence unless paired with search visibility metrics.

5. Tranco, CrUX, Common Crawl, Cloudflare Radar, Internet Archive.
   - Useful for reach, performance, crawl presence, history, and monitoring.
   - Mostly proxy evidence, not search-winning proof.

## Evidence Tiers

Tier 1: Direct outcome evidence

- Search Console clicks, impressions, average position, page/query coverage.
- Ahrefs/Semrush/DataForSEO organic traffic estimates and ranking keyword counts.
- Verified SERP rank data for target query sets.

Tier 2: Independent authority evidence

- Referring domains.
- Domain authority, authority score, domain rating, trust flow, citation flow.
- Link quality measures from established vendors.

Tier 3: Recognition and legitimacy evidence

- Official association membership.
- Government registry or designation.
- Industry awards with objective eligibility criteria.
- Public company or major institutional status.

Tier 4: Proxy and context evidence

- Indexed page estimates.
- Common Crawl presence.
- Tranco rank.
- CrUX origin data.
- Internet Archive history.
- Cloudflare Radar popularity or traffic trends.

Only Tier 1 plus corroborating Tier 2 or high-confidence first-party verification should admit a site automatically. Tier 3 can support manual expert admission. Tier 4 can never admit by itself.

## Admissions Policy

A candidate can be admitted by one of two paths:

1. Outcome-supported admission
   - At least one high-confidence direct outcome source, preferably two independent sources.
   - Industry-normalized performance above the admission threshold.
   - Fresh evidence.
   - Human review completed or objective rule explicitly satisfied.

2. Manual expert admission
   - Explicit reviewer approval.
   - Written reason that explains why the site is a search winner.
   - Supporting evidence attached.
   - Marked separately from outcome-supported admission.

No other admission path should exist.

## Revalidation

Every admitted site should be revalidated:

- Tier 1 metrics: every 90 days.
- Tier 2 authority metrics: every 180 days.
- Tier 3 recognition evidence: every 365 days.
- Tier 4 proxy evidence: every 90 to 180 days depending on source.

Removal should be possible when:

- Direct outcome evidence expires.
- Later data contradicts the admission reason.
- The site changes industry, domain, ownership, or content model.
- The source license no longer permits the stored use.

## Success Criteria

The Observatory becomes trustworthy when it can say:

- "This pattern was mined from N verified winners."
- "Each winner has direct outcome evidence or explicit expert admission."
- "The evidence is fresh enough for the claim being made."
- "The sample is balanced enough that industry bias is visible and controlled."

