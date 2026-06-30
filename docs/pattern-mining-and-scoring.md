# Pattern Mining and Intelligence

SEO Skytree turns feature observations into first-class Pattern objects. Scoring, audits, recommendations, and reports are consumers of the Pattern library; they are not the core mission.

## Pattern Mining Goals

The system must identify:

- Universal patterns: present in about 95 percent of successful sites or in a justified near-universal cohort.
- Widespread patterns: present in about 80 percent of successful sites.
- Common patterns: present in about 50 percent of successful sites.
- Top-performer patterns: overrepresented among the strongest sites.
- Industry-specific patterns: common in one or more verticals but not universal.
- Emerging patterns: increasing across observation waves.
- Declining patterns: decreasing across observation waves.
- Rare but powerful patterns: uncommon but strongly associated with strong outcomes in specific contexts.

## Frequency Measurement

Each candidate pattern gets:

- Overall prevalence.
- Industry prevalence.
- Page-type prevalence.
- Site-size prevalence.
- Business-model prevalence.
- Time-window prevalence.
- Wilson confidence interval.
- Extractor confidence.
- Sample size.

Frequencies must be weighted so one large site cannot dominate the result.

## Feature Combinations

SEO Skytree should prioritize combinations of features over isolated features.

Example combination types:

- Breadcrumbs plus shallow click depth plus descriptive category URLs.
- Service pages plus strong local trust signals plus internally linked location pages.
- Programmatic pages plus unique entity data plus crawl controls.
- Evergreen guides plus author expertise plus related internal links.
- Product schema plus review evidence plus comparison content.
- Concise answer blocks plus entity schema plus citation-friendly headings.

Candidate discovery methods:

- Frequent itemset mining.
- Association rules with lift and confidence.
- Regularized models for outcome association.
- Decision trees or rule lists for interpretable combinations.
- Mixed-effects models controlling for industry and site size.
- Manual research review for ambiguous cases.

## Outcome Association

Pattern mining should report association, not causation.

Useful outcome comparisons:

- Success corpus vs comparison corpus.
- Top quartile vs middle quartiles inside each stratum.
- Pages with durable SERP presence vs pages without.
- AI-cited pages vs non-cited pages for fixed query sets.
- High-performing page templates vs low-performing templates on the same site type.

The model should control for:

- Industry
- Site size
- Brand strength proxy
- Domain authority proxy
- Page type
- Query intent
- Geography
- Crawl wave

## Pattern Library

Pattern categories:

- Architecture Library
- Navigation Library
- Internal Linking Library
- Schema Library
- Entity Structure Library
- Information Architecture Library
- Commercial Intent Library
- Content Structure Library
- Programmatic SEO Library
- Trust Library
- AI Readability Library
- Conversion Architecture Library
- Technical SEO Library

Each pattern record includes:

- Unique ID
- Name
- Description
- Category
- Observable definition
- Detection algorithm
- Lifecycle state
- Lifecycle evidence
- Separate observed, correlated, experimental, and Google documentation validation dimensions
- Supporting observations
- Supporting websites
- Frequency
- Confidence
- Industries where common
- Industries where uncommon
- Supporting evidence
- Relationships to other patterns
- Stability
- Trend
- Known limitations
- First observed date
- Last observed date

Use [schemas/pattern.schema.json](../schemas/pattern.schema.json) as the machine-readable record format.

## Pattern Graph

Patterns may relate to other patterns through these directed relationship types:

- `supports`
- `requires`
- `strengthens`
- `conflicts_with`
- `replaces`
- `precedes`
- `follows`
- `co_occurs_with`

Relationship evidence must stay separate from lifecycle and validation evidence. Co-occurrence is not causation.

## Pattern Lifecycle

Every Pattern moves through evidence-backed states:

- `Observed`
- `Repeated`
- `Candidate`
- `Strong`
- `Established`
- `Deprecated`
- `Rejected`

State transitions require stored lifecycle evidence. The lifecycle state describes maturity of observation, not guaranteed SEO value.

## Pattern Validation Dimensions

These dimensions are independent and must not be merged:

- Observed: the structure was seen in crawl observations.
- Correlated: the structure has statistical association or graph evidence.
- Experimentally Validated: controlled experiments support or weaken the pattern.
- Google Documented: Google documentation explicitly supports the structure.

An `Established` observed pattern can still be `not_tested` experimentally. A Google documented practice can still be rare in the observed corpus.

## Experiment Registry

Each Pattern should generate a proposed experiment with:

- Hypothesis question.
- Test design.
- Required data.
- Primary metrics.
- Segmentation.
- Risks.
- Minimum sample.
- Causation warning.
- Evidence result once completed.
- Pattern effect once completed.

Experiment results strengthen or weaken patterns later. Proposed experiments do not validate patterns by themselves.

## Anti-Pattern Library

Anti-patterns are recurring mistakes associated with weak performance, crawl risk, trust weakness, or poor conversion paths.

Tracked fields:

- Description
- Detection logic
- Frequency
- Industries affected
- Observed consequences
- Confidence
- Recommended alternatives
- Supporting evidence

Examples to test:

- Weak architecture with excessive depth.
- Thin template pages.
- Poor entity coverage.
- Over-optimized page titles and headings.
- Template spam.
- Weak trust signals.
- Bad internal linking.
- Crawl traps and index bloat.
- Low-value AI-generated content.
- Inconsistent canonicalization.
- Obstructive mobile UX.

Anti-patterns should be measured against comparison cohorts whenever possible.

## Scoring Philosophy

The SEO Pattern Score is not a generic SEO score. It measures how closely a site matches the evidence-backed pattern library for its industry, site type, and business model.

Scoring is a consumer. It must not change the Pattern library and must not decide how products prioritize Pattern intelligence.

Scores should answer:

- Which validated patterns are present?
- Which eligible patterns are missing?
- Which anti-patterns are present?
- Which gaps have the best expected return for effort?
- How confident is the score?

## Score Outputs

Required outputs:

- Pattern Coverage %
- Architecture Score
- Trust Score
- Authority Score
- Internal Linking Score
- Programmatic SEO Score
- AI Visibility Score
- Conversion Score
- Technical Score
- Overall Pattern Match

Content patterns also feed Pattern Coverage % and Overall Pattern Match. A supplemental Content Score can be reported once the content feature extractors are mature, but it is not part of the required output contract yet.

## Pattern Coverage %

Pattern Coverage % is the weighted share of eligible patterns the site satisfies.

Eligibility depends on:

- Industry
- Business model
- Page types present
- Site maturity
- Geography
- Pattern status

Formula:

```text
Pattern Coverage % =
100 * sum(matched_pattern_weight) / sum(eligible_pattern_weight)
```

Pattern weight is based on:

- Pattern confidence
- Prevalence in the relevant cohort
- Estimated impact
- Pattern type
- Penalty for stale validation

## Category Scores

Each category score is a weighted mean of eligible patterns in that category, minus anti-pattern penalties.

```text
Category Score =
100 * weighted_matched_patterns / weighted_eligible_patterns - anti_pattern_penalty
```

Category scores should include an uncertainty band when extractor confidence or sample size is weak.

## Overall Pattern Match

Overall Pattern Match combines category scores using weights learned from the pattern library and adjusted by site type.

Initial default category weights:

- Architecture: 15
- Technical: 15
- Internal Linking: 12
- Trust: 12
- Authority: 10
- Content: 10
- AI Visibility: 9
- Conversion: 9
- Programmatic SEO: 8

Weights should be revised after enough outcome association data exists.

## Quick Win and ROI Ranking

For future Phase 7 project benchmarks, each missing pattern receives an action priority.

Priority factors:

- Pattern confidence.
- Estimated impact.
- Implementation effort.
- Dependency count.
- Category weakness.
- Whether the pattern is universal, industry-specific, or top-performer-only.
- Whether an anti-pattern is actively present.

Suggested priority formula:

```text
Opportunity Priority =
(impact_weight * confidence_weight * cohort_relevance * anti_pattern_multiplier)
/ implementation_effort
```

## Reporting Requirements

Every scoring report should include:

- Scored site and crawl date.
- Pattern library version.
- Scorer version.
- Benchmark cohort.
- Category scores.
- Missing patterns.
- Present anti-patterns.
- Highest ROI improvements.
- Quick wins.
- Long-term improvements.
- Expected impact range.
- Confidence and caveats.

Do not benchmark Honest Lenses, Slipstream SEO, Jobs.vision, or Paladin Compliance until Phase 7 begins.
