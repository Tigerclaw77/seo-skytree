# FirstVault Integration Plan

SEO Skytree is an observatory. FirstVault is the standalone universal evidence and knowledge store.

This plan describes the integration boundary only. FirstVault now lives as a separate sibling project under `FirstVault/`. SEO Skytree must communicate with it through documented HTTP APIs, not by importing FirstVault internals or reading its database.

## System Roles

SEO Skytree observes websites and mines patterns.

Its job is to:

- Crawl public websites.
- Extract structured observations.
- Store evidence and source pages.
- Compute pattern statistics.
- Run validation and red-team checks.
- Analyze individual sites against the current observatory.
- Maintain outcome metrics and outcome-supported peer labels when outcome data exists.

FirstVault stores durable knowledge and evidence across systems.

Its future job is to:

- Preserve source-backed claims.
- Store normalized evidence from many research systems.
- Track provenance, confidence, timestamps, and source lineage.
- Let downstream products query evidence without depending on Skytree's internal SQLite schema.
- Support cross-domain reasoning across SEO, compliance, market research, product research, and client operations.

## Integration Principle

Skytree should eventually export facts and evidence to FirstVault. FirstVault should not become part of Skytree's crawl loop.

The crawler, extractor, pattern miner, site analyzer, validation jobs, and Intelligence jobs should remain able to run locally without FirstVault. FirstVault integration should be asynchronous and replayable.

The current Skytree-side boundary is `src/seoskytree/firstvault_client.py`, a thin HTTP client for the FirstVault REST API. It is not an exporter and does not perform any automatic Skytree data migration.

## Future Export Objects

Skytree should eventually export these object families.

### Sites

- Domain
- Canonical root URL
- Industry
- Cohort or corpus source
- First observed timestamp
- Last observed timestamp
- Crawl status history
- Known limitations or access failures

### Extraction Runs

- Run ID
- Site ID
- Started and completed timestamps
- Crawler configuration
- Pages crawled
- Rendered page count
- Failure status and failure reason
- Source corpus or command

### Pages

- Page URL
- Final URL
- Status code
- Page type
- Rendered or static fetch mode
- Crawl depth
- Content hash if available
- First and last observed timestamps

### Observations

- Feature key
- Feature value
- Value type
- Site ID
- Page ID
- Run ID
- Extraction method
- Observed timestamp
- Confidence
- Completeness score
- Evidence quality

### Evidence

- Evidence ID
- Source URL
- Evidence text
- Raw value
- Extraction method
- Timestamp
- Confidence
- Completeness score
- Evidence quality
- Link back to observation, page, site, and run

### Patterns

- Feature key or feature combination
- Industry
- Prevalence
- Frequency
- Sample size
- Confidence interval
- Trend direction
- First observed timestamp
- Last observed timestamp
- Supporting observations
- Evidence examples

### Pattern Relationships

- Co-occurring features
- Support
- Lift
- Phi coefficient
- Chi-square
- P-value
- Confidence
- Supporting sites
- Evidence samples

### Industry Baselines

- Feature key
- Industry
- Industry prevalence
- Overall prevalence
- Deviation
- Z-score
- Significance label
- Sample sizes
- Confidence

### Site Analysis Reports

- Domain
- Industry
- Analysis run ID
- Scores by category
- Pattern coverage
- Findings
- Recommendation objects where allowed
- Evidence links
- Report path
- Timestamp

### Validation Reports

- Validation batch ID
- Sites reviewed
- Recommendation frequency
- Recommendation confidence
- Recommendation uniqueness
- Recommendation usefulness
- Recommendations to remove
- Patterns requiring more data
- Failure modes

### Red Team Reports

- Evaluation set
- False positives
- False negatives
- Biases
- Sampling risks
- Correlation-versus-causation risks
- Google documentation checks
- Trustworthiness verdict

### Outcome Metrics

- Estimated organic traffic
- Estimated ranking keyword count
- Referring domains
- Domain authority or authority score
- Indexed page count estimate
- Brand/search demand proxy
- Business size proxy
- Domain age
- Metric source
- Source detail
- Timestamp
- Confidence

### Outcome Intelligence Objects

- Outcome profile
- Composite score
- Composite confidence
- Direct outcome metric coverage
- Peer group status
- Industry performance tier
- Matched control summary
- Winner-associated pattern candidates
- Outcome-supported or unverified label

## Provenance Requirements

Every exported record should preserve:

- Skytree object type
- Skytree local ID
- Source URL when applicable
- Source file or report path when applicable
- Extraction or generation method
- Timestamp
- Confidence
- Evidence quality
- Completeness score where applicable
- Corpus or batch ID
- Schema version

FirstVault should be able to answer: "Where did this claim come from, when was it observed, how confident was Skytree, and what raw evidence supports it?"

## Export Shape

The first integration should be a file-based export, not a direct runtime dependency.

Recommended future export formats:

- JSON Lines for observations, evidence, pages, sites, and metrics.
- Markdown plus JSON metadata for reports.
- CSV only for manual inspection, not as the canonical exchange format.

Suggested future directory shape:

```text
exports/firstvault/
  sites.jsonl
  extraction_runs.jsonl
  pages.jsonl
  observations.jsonl
  evidence.jsonl
  patterns.jsonl
  pattern_relationships.jsonl
  industry_baselines.jsonl
  site_analysis_reports.jsonl
  validation_reports.jsonl
  red_team_reports.jsonl
  outcome_metrics.jsonl
  outcome_profiles.jsonl
```

This directory does not exist yet and should not be created until implementation is approved.

## Future Sync Semantics

The eventual export should be:

- Append-friendly.
- Idempotent by stable Skytree IDs and timestamps.
- Replayable from SQLite.
- Batch-oriented.
- Safe to run without crawling new sites.
- Able to export a single run, a time range, or the full corpus.

FirstVault should ingest exported objects as evidence records, not reinterpret Skytree scores as final truth.

## Trust Boundary

Skytree can say:

- "This was observed."
- "This pattern recurs in this corpus."
- "This association is statistically stronger than baseline."
- "This peer comparison is outcome-supported, partially supported, or unverified."

Skytree should not export claims as proven causal SEO rules unless future validation establishes causality.

FirstVault should store Skytree claims with their confidence and limitations intact.

## What Not To Build Yet

- No Skytree data exporter or importer yet.
- No API sync.
- No automatic export job.
- No schema migration into FirstVault.
- No recommendation promotion based on FirstVault ingestion.
- No client-facing FirstVault views for Skytree findings.
- No direct dependency from crawler or pattern mining to FirstVault.

The next approved integration step should be a read-only exporter that writes versioned JSONL snapshots from Skytree's SQLite database.
