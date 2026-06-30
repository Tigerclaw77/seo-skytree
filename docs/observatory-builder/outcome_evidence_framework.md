# Outcome Evidence Framework

Generated: 2026-06-30

## Evidence Record Requirements

Every evidence record must store:

- Site/domain.
- Industry.
- Metric key.
- Metric value or metric text.
- Source.
- Source URL or export reference.
- Timestamp observed.
- Collection method.
- Confidence.
- License/usage note.
- Reviewer or import run where applicable.

## Evidence Classes

| Class | Examples | Admission Role |
| --- | --- | --- |
| Direct search outcome | Search Console clicks/impressions/positions, ranking keyword count, organic traffic estimate, verified SERP ranks | Primary admission evidence |
| Authority corroboration | Referring domains, authority score, domain authority, DR, trust flow | Supports admission, never sole proof |
| Market/recognition | Government recognition, official association membership, objective awards, public institutional status | Supports manual admission and stratification |
| Demand/context | Keyword demand, brand demand proxy, public traffic/popularity rank | Context only unless tied to organic performance |
| Technical/user context | CrUX, indexed pages, Common Crawl, page count, archive history | Proxy/context only |

## Signal Weights

Weights should be applied after industry normalization. A raw number is not comparable across SaaS, local business, publishers, government, and ecommerce.

| Signal | Weight | Confidence Basis | Repeatability |
| --- | ---: | --- | --- |
| Search Console organic clicks/impressions | 1.00 | First-party verified Google data | High for owned sites |
| Verified SERP ranking checks | 0.90 | Direct observed ranks for defined query set | High if query set is stable |
| Estimated organic traffic | 0.85 | Vendor model, source-dependent | Medium-high |
| Ranking keyword count | 0.85 | Vendor model or rank API | Medium-high |
| Top 3 / Top 10 keyword count | 0.90 | Stronger than total keyword count | Medium-high |
| Referring domains | 0.65 | Link index coverage | Medium |
| Authority score / DA / DR / TF | 0.55 | Vendor-derived composite | Medium |
| Official association/government status | 0.45 | Registry/objective status | High for legitimacy, low for SEO causality |
| Industry awards | 0.25 | Varies by award methodology | Low-medium |
| Tranco/Cloudflare popularity | 0.20 | Popularity proxy | Medium for popularity, low for organic search |
| CrUX origin eligibility/performance | 0.15 | Real-user performance data | High as UX context, low as winner evidence |
| Common Crawl / indexed pages | 0.10 | Crawl/scale proxy | Medium as context |

## Source Confidence

| Source Type | Base Confidence |
| --- | ---: |
| Verified first-party Search Console | 0.98 |
| Authorized first-party analytics | 0.90 |
| Paid SEO platform export with timestamp | 0.80 |
| Rank API with reproducible query set | 0.85 |
| Link authority platform | 0.65 |
| Official government/association registry | 0.70 |
| Public popularity dataset | 0.35 |
| Crawl/page-count proxy | 0.25 |
| Editorial list without methodology | 0.20 |

## Freshness Multiplier

| Evidence Age | Multiplier |
| --- | ---: |
| 0 to 90 days | 1.00 |
| 91 to 180 days | 0.85 |
| 181 to 365 days | 0.60 |
| More than 365 days | 0.25 |

Recognition and registry evidence may use longer windows when the source is static or slow-moving.

## Industry Normalization

Normalize every outcome metric inside an industry or explicit peer stratum:

- SaaS vs SaaS.
- Healthcare publisher vs healthcare system.
- Ecommerce marketplace vs ecommerce brand.
- Local business single-location vs local business multi-location.
- Government reference vs government service portal.

Use percentile ranks rather than raw values for admission decisions.

## Evidence Sufficiency

A candidate has sufficient outcome evidence when:

- It has at least one direct outcome metric with confidence >= 0.70.
- The direct metric places it in the top decile or top quartile of its relevant stratum.
- Evidence is fresh.
- The source license permits internal analytical use.

A candidate has strong evidence when:

- It has two independent direct outcome sources, or one first-party source plus one third-party corroborator.
- It has authority corroboration.
- It has stable evidence across at least two time snapshots.

## Evidence Risk Flags

Flag evidence when:

- It is proxy-only.
- It is older than the refresh window.
- It comes from a source with unclear license.
- It is a single-source estimate.
- It conflicts with another source.
- It is based on branded demand only.
- It measures overall popularity rather than organic search performance.

