# SEO Skytree Data Model

The data model is designed for repeatable research. Raw observations, normalized features, mined patterns, and scoring outputs remain separate.

## Storage Recommendation

Use object storage or local files for raw crawl artifacts, and a relational analytical store for normalized records.

Recommended stack for the first implementation:

- Raw artifacts: filesystem or object storage partitioned by crawl date.
- Analytical store: DuckDB for local research, Postgres when multi-user access is needed.
- Search/text exploration: SQLite FTS, Postgres full-text, or OpenSearch later.
- Graph analysis: NetworkX or graph tables for internal link analysis.
- Model artifacts: versioned JSON/YAML plus parquet exports.

## Core Entities

### sites

One row per domain or subdomain in the corpus.

Key fields:

- site_id
- canonical_domain
- root_url
- industry_stratum
- sub_industry
- business_model
- geography
- language
- site_size_bucket
- corpus_role: success, comparison, structural_benchmark, anti_pattern_case
- inclusion_status
- first_seen_at
- last_seen_at

### success_evidence

Evidence supporting corpus inclusion.

Key fields:

- evidence_id
- site_id
- evidence_type
- evidence_source
- measurement_window
- metric_name
- metric_value
- query_set_id
- confidence
- notes

### crawl_runs

One row per crawl event.

Key fields:

- crawl_id
- started_at
- completed_at
- crawler_version
- extraction_version
- user_agent
- robots_policy_result
- max_pages_requested
- pages_crawled
- crawl_status
- failure_reason

### pages

Stable page identity, independent of a single crawl.

Key fields:

- page_id
- site_id
- canonical_url
- normalized_url
- page_type
- section_type
- discovered_from
- first_seen_at
- last_seen_at

### page_snapshots

One row per page per crawl.

Key fields:

- snapshot_id
- page_id
- crawl_id
- fetched_url
- final_url
- status_code
- content_type
- indexability_status
- canonical_target
- title
- meta_description
- h1
- word_count
- rendered_text_hash
- html_hash
- screenshot_path
- raw_html_path
- rendered_dom_path

### links

Internal and external links extracted from snapshots.

Key fields:

- link_id
- snapshot_id
- source_page_id
- target_url
- target_page_id
- link_type: internal, external, asset, nav, footer, breadcrumb, pagination, canonical, hreflang
- anchor_text
- rel
- location
- is_followable
- is_indexable_target

### site_architecture

Derived architecture features at crawl level.

Key fields:

- site_id
- crawl_id
- url_depth_distribution
- click_depth_distribution
- orphan_page_count
- section_count
- taxonomy_detected
- breadcrumb_coverage
- pagination_pattern
- internal_link_graph_metrics

### structured_data_blocks

Schema and structured data observations.

Key fields:

- block_id
- snapshot_id
- format: json_ld, microdata, rdfa
- schema_type
- entity_ids
- validation_status
- required_fields_present
- recommended_fields_present
- raw_block_path

### technical_checks

Technical SEO observations.

Key fields:

- check_id
- snapshot_id
- robots_indexing
- canonical_status
- sitemap_presence
- hreflang_status
- mobile_render_status
- image_optimization_status
- core_web_vitals_source
- lcp
- inp
- cls
- lighthouse_score
- notes

### content_features

Content and semantic structure.

Key fields:

- feature_id
- snapshot_id
- page_template
- intent_class
- heading_structure_score
- answer_block_count
- faq_block_count
- comparison_table_present
- entity_coverage_score
- topical_depth_score
- freshness_signal
- duplicate_content_risk
- thin_content_risk

### trust_features

Authority, transparency, and E-E-A-T style indicators.

Key fields:

- feature_id
- site_id
- crawl_id
- about_page_present
- contact_page_present
- physical_address_present
- phone_present
- author_pages_present
- expert_review_present
- testimonials_present
- reviews_present
- citations_present
- policies_present
- ownership_transparency_score
- trust_signal_notes

### authority_features

Off-site and expertise indicators that are distinct from basic trust/transparency.

Key fields:

- feature_id
- site_id
- crawl_id
- expert_authorship_coverage
- recognized_organization_mentions
- citation_quality_score
- external_reference_count
- backlink_or_referring_domain_source
- topical_authority_score
- entity_authority_score
- author_authority_score
- authority_notes

### conversion_features

UX and conversion observations.

Key fields:

- feature_id
- snapshot_id
- primary_cta_present
- cta_count
- form_present
- pricing_present
- social_proof_present
- trust_badges_present
- nav_clarity_score
- mobile_usability_issues
- layout_obstruction_issues

### ai_readiness_features

AI search and answer citation readiness.

Key fields:

- feature_id
- site_id
- snapshot_id
- concise_answer_blocks
- entity_summary_blocks
- citation_friendly_sections
- structured_faq_present
- llms_txt_present
- llms_txt_validity
- content_chunking_score
- knowledge_organization_score
- answer_retrieval_notes

### feature_observations

Generic normalized feature table used for mining.

Key fields:

- observation_id
- entity_type: site, section, page, element
- entity_id
- crawl_id
- feature_key
- feature_value
- feature_value_type
- extractor_name
- extractor_version
- confidence
- failure_mode

### pattern_catalog

First-class Pattern Intelligence records. These are the primary Observatory objects.

Key fields:

- pattern_uid
- feature_key
- name
- description
- category
- observable_definition
- observable_evidence
- detection_algorithm
- lifecycle_state: Observed, Repeated, Candidate, Strong, Established, Deprecated, Rejected
- lifecycle_evidence_json
- observed_validation
- correlation_validation
- experimental_validation
- google_documentation_validation
- frequency_class
- prevalence
- frequency
- sample_size
- confidence
- supporting_observations
- supporting_evidence_json
- supporting_websites_json
- industries_json
- industry_stats_json
- relationships_json
- stability
- trend
- first_observed_at
- last_observed_at

### pattern_relationships

Directed Pattern Graph edges.

Key fields:

- relationship_uid
- source_pattern_uid
- target_pattern_uid
- relationship_type: supports, requires, strengthens, conflicts_with, replaces, precedes, follows, co_occurs_with
- industry
- support
- sample_size
- prevalence
- lift
- phi
- p_value
- confidence
- evidence_json
- interpretation

### pattern_experiments

Experiment registry entries generated from Pattern objects.

Key fields:

- experiment_uid
- pattern_uid
- hypothesis_question
- test_design
- required_data_json
- primary_metrics_json
- segmentation_json
- risks_json
- minimum_sample
- causation_warning
- status
- evidence_result_json
- pattern_effect

### anti_patterns

Recurring mistakes and their alternatives.

Key fields:

- anti_pattern_id
- name
- description
- detection_logic
- frequency
- associated_negative_outcomes
- affected_industries
- recommended_alternatives
- confidence
- supporting_evidence

### scoring_runs

Scoring output for a target site and pattern library version.

Key fields:

- scoring_run_id
- target_site_id
- scored_at
- scorer_version
- pattern_library_version
- crawl_id
- benchmark_cohort
- pattern_coverage_percent
- architecture_score
- trust_score
- authority_score
- internal_linking_score
- programmatic_seo_score
- ai_visibility_score
- conversion_score
- technical_score
- overall_pattern_match
- uncertainty_band

## Identity and Versioning

Every derived result should include:

- Source crawl ID.
- Extractor name and version.
- Pattern library version.
- Scorer version.
- Timestamp.
- Confidence or failure state.

The system should never overwrite historical observations. It should append new observations and mark superseded patterns.
