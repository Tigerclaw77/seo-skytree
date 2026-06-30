from __future__ import annotations

import json
import sqlite3
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import db
from .observatory_acquisition import observatory_health
from .pattern_api import list_patterns as list_pattern_objects
from .pattern_api import pattern_experiments as list_pattern_experiments
from .pattern_api import pattern_graph as load_pattern_graph
from .site_analysis import analyze_site, create_analysis_record


INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>SEO Skytree Observatory</title>
  <style>
    body { font-family: Arial, sans-serif; margin: 0; background: #f7f8fa; color: #1f2933; }
    header { background: #102033; color: white; padding: 16px 22px; }
    main { padding: 18px; display: grid; gap: 18px; }
    section { background: white; border: 1px solid #d8dee6; border-radius: 6px; padding: 14px; overflow: auto; }
    h1 { margin: 0; font-size: 22px; }
    h2 { margin: 0 0 10px; font-size: 17px; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { border-bottom: 1px solid #e5e9ef; padding: 7px; text-align: left; vertical-align: top; }
    th { background: #f1f4f7; position: sticky; top: 0; }
    .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
    .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    .status { margin-top: 10px; color: #425466; font-size: 13px; }
    select, input, button { padding: 6px; border: 1px solid #c9d2dc; border-radius: 4px; }
    .wide { grid-column: 1 / -1; }
    @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } .wide { grid-column: auto; } }
  </style>
</head>
<body>
  <header><h1>SEO Skytree Observatory</h1></header>
  <main>
    <section class="controls">
      <label>Industry <select id="industry"><option value="">All</option></select></label>
      <label>Feature <input id="feature" placeholder="feature filter"></label>
      <label>Domain <input id="domain" placeholder="domain filter"></label>
      <button onclick="loadAll()">Refresh</button>
    </section>
    <section class="wide">
      <h2>Site Analysis</h2>
      <div class="controls">
        <label>Domain <input id="analysisDomain" placeholder="example.com"></label>
        <label>Industry <input id="analysisIndustry" placeholder="optional"></label>
        <label>Max pages <input id="analysisMaxPages" type="number" min="1" max="12" value="4"></label>
        <button onclick="startSiteAnalysis()">Analyze</button>
      </div>
      <div id="siteAnalysisStatus" class="status"></div>
      <div id="siteAnalysisEvents"></div>
      <div id="siteAnalysisRecommendations"></div>
      <h2>Saved Analyses</h2>
      <div id="siteAnalyses"></div>
    </section>
    <section class="wide">
      <h2>Recommendation Analytics</h2>
      <div id="validationBatches"></div>
      <div id="recommendationAnalytics"></div>
    </section>
    <section class="wide"><h2>Crawl Metrics</h2><div id="metrics"></div></section>
    <section class="wide"><h2>FirstVault Sync</h2><div id="firstvaultSync"></div></section>
    <section class="wide"><h2>OBSERVATORY</h2></section>
    <section class="wide"><h2>Pattern Intelligence Platform</h2><div id="patternCatalog"></div></section>
    <section class="wide"><h2>Pattern Graph</h2><div id="patternGraph"></div></section>
    <section class="wide"><h2>Experiment Registry</h2><div id="patternExperiments"></div></section>
    <section class="wide"><h2>Observatory Health</h2><div id="observatoryHealth"></div></section>
    <section class="wide"><h2>Candidate Sources</h2><div id="candidateSources"></div></section>
    <section class="wide"><h2>Admissions Queue</h2><div id="admissionsQueue"></div></section>
    <section class="wide"><h2>Candidate Evidence Coverage</h2><div id="candidateEvidence"></div></section>
    <section class="wide"><h2>Verified Winners</h2><div id="verifiedWinners"></div></section>
    <section class="wide"><h2>Candidate Sites</h2><div id="candidateSites"></div></section>
    <div class="grid">
      <section><h2>Pattern Browser</h2><div id="patterns"></div></section>
      <section><h2>Top Emerging Patterns</h2><div id="emerging"></div></section>
      <section><h2>Fastest-Growing Signals</h2><div id="fastest"></div></section>
      <section><h2>Industry Comparison</h2><div id="industryComparison"></div></section>
      <section><h2>Co-Occurrence Browser</h2><div id="cooccurrences"></div></section>
    </div>
    <section class="wide"><h2>Website Clusters</h2><div id="clusters"></div></section>
    <section class="wide"><h2>Observation Explorer</h2><div id="observations"></div></section>
    <section class="wide"><h2>Evidence Viewer</h2><div id="evidence"></div></section>
    <section class="wide"><h2>Pattern Evidence Browser</h2><div id="patternEvidence"></div></section>
    <section class="wide"><h2>Pattern Trends</h2><div id="trends"></div></section>
    <section class="wide"><h2>AUDITS</h2></section>
    <section class="wide"><h2>Client Analyses</h2><div id="auditTargets"></div></section>
    <div class="grid">
      <section><h2>Crawl Queue</h2><div id="queue"></div></section>
      <section><h2>Failed Sites</h2><div id="failed"></div></section>
      <section><h2>Crawl History</h2><div id="history"></div></section>
    </div>
  </main>
  <script>
    async function getJSON(path) {
      const response = await fetch(path);
      return await response.json();
    }
    async function postJSON(path, body) {
      const response = await fetch(path, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body)
      });
      return await response.json();
    }
    function esc(value) {
      return String(value ?? '').replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
    }
    function table(rows, cols) {
      if (!rows.length) return '<p>No rows yet.</p>';
      return '<table><thead><tr>' + cols.map(c => '<th>' + c.label + '</th>').join('') +
        '</tr></thead><tbody>' + rows.map(row => '<tr>' + cols.map(c => '<td>' +
        esc(row[c.key]).slice(0, 700) + '</td>').join('') + '</tr>').join('') + '</tbody></table>';
    }
    let activeAnalysisTimer = null;
    async function startSiteAnalysis() {
      const domain = document.getElementById('analysisDomain').value.trim();
      const industry = document.getElementById('analysisIndustry').value.trim();
      const maxPages = parseInt(document.getElementById('analysisMaxPages').value || '4', 10);
      if (!domain) {
        document.getElementById('siteAnalysisStatus').innerHTML = 'Enter a domain to analyze.';
        return;
      }
      const result = await postJSON('/api/site-analysis/start', {domain, industry, max_pages: maxPages});
      if (result.error) {
        document.getElementById('siteAnalysisStatus').innerHTML = esc(result.error);
        return;
      }
      await loadSiteAnalysis(result.analysis_id);
      if (activeAnalysisTimer) clearInterval(activeAnalysisTimer);
      activeAnalysisTimer = setInterval(() => loadSiteAnalysis(result.analysis_id), 2000);
    }
    async function loadSiteAnalysis(analysisId) {
      const encoded = encodeURIComponent(analysisId);
      const status = await getJSON('/api/site-analysis/status?id=' + encoded);
      const events = await getJSON('/api/site-analysis/events?id=' + encoded);
      const recs = await getJSON('/api/site-analysis/recommendations?id=' + encoded);
      document.getElementById('siteAnalysisStatus').innerHTML = table(status, [
        {key:'canonical_domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'status', label:'Status'},
        {key:'stage', label:'Stage'}, {key:'progress_pct', label:'Progress'}, {key:'overall_score', label:'Score'},
        {key:'report_path', label:'Report'}, {key:'error_text', label:'Error'}
      ]);
      document.getElementById('siteAnalysisEvents').innerHTML = table(events, [
        {key:'created_at', label:'Time'}, {key:'stage', label:'Stage'}, {key:'progress_pct', label:'Progress'}, {key:'message', label:'Event'}
      ]);
      document.getElementById('siteAnalysisRecommendations').innerHTML = table(recs, [
        {key:'rank', label:'#'}, {key:'priority', label:'Priority'}, {key:'category', label:'Category'},
        {key:'missing_pattern', label:'Missing Pattern'}, {key:'statistical_prevalence', label:'Prevalence'},
        {key:'confidence', label:'Confidence'}, {key:'estimated_impact', label:'Impact'},
        {key:'implementation_effort', label:'Effort'}, {key:'evidence_examples_json', label:'Evidence Examples'}
      ]);
      if (status.length && ['completed', 'failed'].includes(status[0].status) && activeAnalysisTimer) {
        clearInterval(activeAnalysisTimer);
        activeAnalysisTimer = null;
        await loadSiteAnalyses();
      }
    }
    async function loadSiteAnalyses() {
      document.getElementById('siteAnalyses').innerHTML = table(await getJSON('/api/site-analysis/latest'), [
        {key:'canonical_domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'status', label:'Status'},
        {key:'stage', label:'Stage'}, {key:'progress_pct', label:'Progress'}, {key:'overall_score', label:'Score'},
        {key:'recommendations', label:'Recs'}, {key:'started_at', label:'Started'}, {key:'report_path', label:'Report'}
      ]);
    }
    async function loadRecommendationAnalytics() {
      document.getElementById('validationBatches').innerHTML = table(await getJSON('/api/validation-batches'), [
        {key:'batch_id', label:'Batch'}, {key:'status', label:'Status'}, {key:'analyzed_sites', label:'Sites'},
        {key:'unique_recommendations', label:'Unique Recs'}, {key:'avg_confidence', label:'Avg Conf'},
        {key:'avg_usefulness', label:'Avg Useful'}, {key:'recommendations_to_remove', label:'Remove'},
        {key:'patterns_requiring_data', label:'Needs Data'}, {key:'report_path', label:'Report'}, {key:'completed_at', label:'Completed'}
      ]);
      document.getElementById('recommendationAnalytics').innerHTML = table(await getJSON('/api/recommendation-analytics'), [
        {key:'missing_pattern', label:'Pattern'}, {key:'category', label:'Category'}, {key:'classification', label:'Class'},
        {key:'frequency', label:'Freq'}, {key:'frequency_rate', label:'Rate'}, {key:'avg_value_score', label:'Value'},
        {key:'avg_usefulness_score', label:'Useful'}, {key:'avg_confidence', label:'Conf'},
        {key:'avg_generic_risk', label:'Generic Risk'}, {key:'industries_json', label:'Industries'}, {key:'reason', label:'Reason'}
      ]);
    }
    async function loadIndustries() {
      const rows = await getJSON('/api/industries');
      const select = document.getElementById('industry');
      const current = select.value;
      select.innerHTML = '<option value="">All</option>' + rows.map(r => '<option value="' + esc(r.industry) + '">' + esc(r.industry) + '</option>').join('');
      select.value = current;
    }
    async function loadAll() {
      const industry = encodeURIComponent(document.getElementById('industry').value);
      const feature = encodeURIComponent(document.getElementById('feature').value);
      const domain = encodeURIComponent(document.getElementById('domain').value);
      await loadIndustries();
      document.getElementById('metrics').innerHTML = table(await getJSON('/api/crawl-metrics'), [
        {key:'status', label:'Status'}, {key:'workers', label:'Workers'}, {key:'active_workers', label:'Active'},
        {key:'queue_remaining', label:'Remaining'}, {key:'completed', label:'Completed'}, {key:'failed', label:'Failed'},
        {key:'retries', label:'Retries'}, {key:'throughput', label:'Sites/Min'}, {key:'avg_crawl_seconds', label:'Avg Sec'},
        {key:'success_rate', label:'Success'}, {key:'eta_seconds', label:'ETA Sec'}, {key:'failure_rate_json', label:'Failure Rates'},
        {key:'next_offset', label:'Next Offset'}, {key:'updated_at', label:'Updated'}
      ]);
      document.getElementById('firstvaultSync').innerHTML = table(await getJSON('/api/firstvault-sync'), [
        {key:'trigger_type', label:'Trigger'}, {key:'trigger_id', label:'ID'}, {key:'status', label:'Status'},
        {key:'pending_count', label:'Pending'}, {key:'exported_count', label:'Exported'},
        {key:'skipped_count', label:'Skipped'}, {key:'failed_count', label:'Failed'},
        {key:'duration_seconds', label:'Sec'}, {key:'completed_at', label:'Last Sync'},
        {key:'last_error', label:'Error'}
      ]);
      document.getElementById('observatoryHealth').innerHTML = table(await getJSON('/api/observatory-health'), [
        {key:'metric', label:'Metric'}, {key:'value', label:'Value'}
      ]);
      document.getElementById('patternCatalog').innerHTML = table(await getJSON('/api/pattern-catalog?industry=' + industry), [
        {key:'id', label:'Pattern ID'}, {key:'name', label:'Name'}, {key:'category', label:'Category'},
        {key:'lifecycle_state', label:'Lifecycle'}, {key:'validation_summary', label:'Validation'},
        {key:'frequency_summary', label:'Frequency'}, {key:'confidence', label:'Confidence'},
        {key:'stability', label:'Stability'}, {key:'trend', label:'Trend'}
      ]);
      document.getElementById('patternGraph').innerHTML = table(await getJSON('/api/pattern-graph'), [
        {key:'source', label:'Source'}, {key:'type', label:'Type'}, {key:'target', label:'Target'},
        {key:'confidence', label:'Confidence'}, {key:'support', label:'Support'}, {key:'interpretation', label:'Interpretation'}
      ]);
      document.getElementById('patternExperiments').innerHTML = table(await getJSON('/api/pattern-experiments'), [
        {key:'pattern_name', label:'Pattern'}, {key:'status', label:'Status'}, {key:'pattern_effect', label:'Effect'},
        {key:'hypothesis_question', label:'Question'}, {key:'minimum_sample', label:'Minimum Sample'}
      ]);
      document.getElementById('candidateSources').innerHTML = table(await getJSON('/api/candidate-sources'), [
        {key:'source_type', label:'Type'}, {key:'name', label:'Name'}, {key:'candidates', label:'Candidates'},
        {key:'trust_level', label:'Trust'}, {key:'updated_at', label:'Updated'}
      ]);
      document.getElementById('admissionsQueue').innerHTML = table(await getJSON('/api/admissions'), [
        {key:'domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'admission_recommendation', label:'Recommendation'},
        {key:'human_review_status', label:'Review'}, {key:'decision', label:'Decision'}, {key:'confidence', label:'Conf'},
        {key:'admission_reason', label:'Reason'}, {key:'updated_at', label:'Updated'}
      ]);
      document.getElementById('candidateEvidence').innerHTML = table(await getJSON('/api/candidate-evidence'), [
        {key:'metric_key', label:'Metric'}, {key:'evidence_type', label:'Type'}, {key:'sites', label:'Sites'},
        {key:'records', label:'Records'}, {key:'avg_confidence', label:'Avg Conf'}, {key:'latest_observed_at', label:'Latest'}
      ]);
      document.getElementById('verifiedWinners').innerHTML = table(await getJSON('/api/observatory-sites?status=verified&industry=' + industry + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'status', label:'Status'},
        {key:'inclusion_reason', label:'Why Included'}, {key:'inclusion_source', label:'Source'},
        {key:'eligible_for_mining', label:'Mining'}, {key:'updated_at', label:'Updated'}
      ]);
      document.getElementById('candidateSites').innerHTML = table(await getJSON('/api/observatory-sites?status=candidate&industry=' + industry + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'status', label:'Status'},
        {key:'inclusion_reason', label:'Why Candidate'}, {key:'inclusion_source', label:'Source'},
        {key:'eligible_for_mining', label:'Mining'}, {key:'updated_at', label:'Updated'}
      ]);
      document.getElementById('auditTargets').innerHTML = table(await getJSON('/api/audit-targets?industry=' + industry + '&domain=' + domain), [
        {key:'canonical_domain', label:'Domain'}, {key:'industry', label:'Industry'},
        {key:'latest_analysis_id', label:'Latest Analysis'}, {key:'updated_at', label:'Updated'}
      ]);
      document.getElementById('queue').innerHTML = table(await getJSON('/api/queue?industry=' + industry + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'status', label:'Status'},
        {key:'attempts', label:'Attempts'}, {key:'last_error', label:'Last Error'}
      ]);
      document.getElementById('failed').innerHTML = table(await getJSON('/api/failed?industry=' + industry + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'industry', label:'Industry'}, {key:'failure_reason', label:'Reason'},
        {key:'count', label:'Count'}, {key:'last_detail', label:'Last Detail'}
      ]);
      document.getElementById('history').innerHTML = table(await getJSON('/api/history?industry=' + industry + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'status', label:'Status'}, {key:'pages_crawled', label:'Pages'},
        {key:'rendered_pages', label:'Rendered'}, {key:'error_count', label:'Errors'}, {key:'completed_at', label:'Completed'}
      ]);
      document.getElementById('patterns').innerHTML = table(await getJSON('/api/patterns?industry=' + industry + '&feature=' + feature), [
        {key:'feature_key', label:'Feature'}, {key:'industry', label:'Industry'}, {key:'prevalence', label:'Prevalence'},
        {key:'frequency', label:'Freq'}, {key:'sample_size', label:'N'}, {key:'confidence', label:'Confidence'},
        {key:'supporting_observations', label:'Obs'}, {key:'trend', label:'Trend'}, {key:'first_seen_at', label:'First'}, {key:'last_seen_at', label:'Last'}
      ]);
      document.getElementById('emerging').innerHTML = table(await getJSON('/api/emerging?industry=' + industry + '&feature=' + feature), [
        {key:'feature_key', label:'Feature'}, {key:'industry', label:'Industry'}, {key:'delta', label:'Delta'},
        {key:'latest_prevalence', label:'Latest'}, {key:'direction', label:'Trend'}, {key:'confidence', label:'Conf'}
      ]);
      document.getElementById('fastest').innerHTML = table(await getJSON('/api/fastest-growing?industry=' + industry + '&feature=' + feature), [
        {key:'feature_key', label:'Feature'}, {key:'industry', label:'Industry'}, {key:'slope', label:'Slope'},
        {key:'delta', label:'Delta'}, {key:'latest_prevalence', label:'Latest'}, {key:'confidence', label:'Conf'}
      ]);
      document.getElementById('industryComparison').innerHTML = table(await getJSON('/api/industry-comparison?industry=' + industry + '&feature=' + feature), [
        {key:'feature_key', label:'Feature'}, {key:'industry', label:'Industry'}, {key:'prevalence', label:'Industry Prev'},
        {key:'overall_prevalence', label:'Overall'}, {key:'deviation', label:'Deviation'}, {key:'significance', label:'Signal'},
        {key:'confidence', label:'Conf'}
      ]);
      document.getElementById('cooccurrences').innerHTML = table(await getJSON('/api/cooccurrences?industry=' + industry + '&feature=' + feature), [
        {key:'feature_a', label:'Feature A'}, {key:'feature_b', label:'Feature B'}, {key:'industry', label:'Industry'},
        {key:'support', label:'Support'}, {key:'lift', label:'Lift'}, {key:'phi', label:'Phi'}, {key:'p_value', label:'p'}, {key:'confidence', label:'Conf'}
      ]);
      document.getElementById('clusters').innerHTML = table(await getJSON('/api/clusters?industry=' + industry + '&domain=' + domain), [
        {key:'cluster_label', label:'Cluster'}, {key:'site_count', label:'Sites'}, {key:'industries_json', label:'Industries'},
        {key:'top_features_json', label:'Top Features'}, {key:'distinguishing_features_json', label:'Distinguishing'}
      ]);
      document.getElementById('observations').innerHTML = table(await getJSON('/api/observations?industry=' + industry + '&feature=' + feature + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'feature_key', label:'Feature'}, {key:'feature_value', label:'Value'},
        {key:'confidence', label:'Conf'}, {key:'completeness_score', label:'Complete'}, {key:'evidence_quality', label:'Evidence Q'},
        {key:'source_url', label:'Source'}
      ]);
      document.getElementById('evidence').innerHTML = table(await getJSON('/api/evidence?industry=' + industry + '&feature=' + feature + '&domain=' + domain), [
        {key:'domain', label:'Domain'}, {key:'feature_key', label:'Feature'}, {key:'source_url', label:'Source'},
        {key:'evidence_text', label:'Evidence'}, {key:'confidence', label:'Conf'}, {key:'evidence_quality', label:'Evidence Q'}
      ]);
      document.getElementById('patternEvidence').innerHTML = table(await getJSON('/api/pattern-evidence?industry=' + industry + '&feature=' + feature + '&domain=' + domain), [
        {key:'signal_key', label:'Signal'}, {key:'domain', label:'Domain'}, {key:'industry', label:'Industry'},
        {key:'observation_id', label:'Obs ID'}, {key:'source_url', label:'Source'}, {key:'evidence_text', label:'Evidence'},
        {key:'confidence', label:'Conf'}, {key:'evidence_quality', label:'Evidence Q'}
      ]);
      document.getElementById('trends').innerHTML = table(await getJSON('/api/trends?industry=' + industry + '&feature=' + feature), [
        {key:'feature_key', label:'Feature'}, {key:'industry', label:'Industry'}, {key:'computed_at', label:'Computed'},
        {key:'prevalence', label:'Prevalence'}, {key:'frequency', label:'Freq'}, {key:'sample_size', label:'N'}
      ]);
      await loadSiteAnalyses();
      await loadRecommendationAnalytics();
    }
    document.getElementById('industry').addEventListener('change', loadAll);
    document.getElementById('feature').addEventListener('change', loadAll);
    document.getElementById('domain').addEventListener('change', loadAll);
    loadAll();
  </script>
</body>
</html>
"""


class DashboardHandler(BaseHTTPRequestHandler):
    db_path = Path(db.DEFAULT_DB_PATH)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self._send_html(INDEX_HTML)
            return
        if parsed.path.startswith("/api/"):
            query = urllib.parse.parse_qs(parsed.query)
            data = self._api(parsed.path, query)
            self._send_json(data)
            return
        self.send_error(404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/site-analysis/start":
            self._start_site_analysis()
            return
        self.send_error(404)

    def _api(self, path: str, query: dict[str, list[str]]) -> list[dict[str, Any]]:
        conn = db.connect(self.db_path)
        try:
            db.init_db(conn)
            industry = query.get("industry", [""])[0]
            feature = query.get("feature", [""])[0]
            domain = query.get("domain", [""])[0]
            analysis_id = query.get("id", [""])[0]
            if path == "/api/industries":
                return rows(conn.execute("SELECT DISTINCT industry FROM sites ORDER BY industry").fetchall())
            if path == "/api/site-analysis/latest":
                return self._site_analysis_latest(conn)
            if path == "/api/site-analysis/status":
                return self._site_analysis_status(conn, analysis_id)
            if path == "/api/site-analysis/events":
                return self._site_analysis_events(conn, analysis_id)
            if path == "/api/site-analysis/recommendations":
                return self._site_analysis_recommendations(conn, analysis_id)
            if path == "/api/validation-batches":
                return self._validation_batches(conn)
            if path == "/api/recommendation-analytics":
                classification = query.get("classification", [""])[0]
                return self._recommendation_analytics(conn, classification, feature)
            if path == "/api/crawl-metrics":
                return self._crawl_metrics(conn)
            if path == "/api/firstvault-sync":
                return self._firstvault_sync(conn)
            if path == "/api/observatory-health":
                return self._observatory_health()
            if path == "/api/candidate-sources":
                return self._candidate_sources(conn)
            if path == "/api/admissions":
                return self._admissions(conn, industry, domain)
            if path == "/api/candidate-evidence":
                return self._candidate_evidence(conn)
            if path == "/api/sites":
                return self._sites(conn, industry, domain)
            if path == "/api/observatory-sites":
                status = query.get("status", [""])[0]
                return self._observatory_sites(conn, status, industry, domain)
            if path == "/api/audit-targets":
                return self._audit_targets(conn, industry, domain)
            if path == "/api/queue":
                return self._queue(conn, industry, domain)
            if path == "/api/failed":
                return self._failed(conn, industry, domain)
            if path == "/api/history":
                return self._history(conn, industry, domain)
            if path == "/api/patterns":
                return self._patterns(conn, industry, feature)
            if path == "/api/pattern-catalog":
                return self._pattern_catalog(industry, query)
            if path == "/api/pattern-graph":
                return self._pattern_graph(query)
            if path == "/api/pattern-experiments":
                return self._pattern_experiments(query)
            if path == "/api/emerging":
                return self._emerging(conn, industry, feature)
            if path == "/api/fastest-growing":
                return self._fastest_growing(conn, industry, feature)
            if path == "/api/industry-comparison":
                return self._industry_comparison(conn, industry, feature)
            if path == "/api/cooccurrences":
                return self._cooccurrences(conn, industry, feature)
            if path == "/api/clusters":
                return self._clusters(conn, industry, domain)
            if path == "/api/observations":
                return self._observations(conn, industry, feature, domain)
            if path == "/api/evidence":
                return self._evidence(conn, industry, feature, domain)
            if path == "/api/pattern-evidence":
                return self._pattern_evidence(conn, industry, feature, domain)
            if path == "/api/trends":
                return self._trends(conn, industry, feature)
            return []
        finally:
            conn.close()

    def _start_site_analysis(self) -> None:
        try:
            payload = self._read_json_body()
            domain = str(payload.get("domain", "")).strip()
            if not domain:
                self._send_json({"error": "domain is required"})
                return
            industry = str(payload.get("industry", "")).strip() or None
            max_pages = max(1, min(12, int(payload.get("max_pages") or 4)))
            timeout = max(3, min(30, int(payload.get("timeout") or 8)))
            analysis_id = create_analysis_record(
                self.db_path,
                domain,
                industry,
                max_pages=max_pages,
                timeout=timeout,
                use_playwright=True,
                crawl=True,
            )
            thread = threading.Thread(
                target=analyze_site,
                kwargs={
                    "db_path": self.db_path,
                    "domain": domain,
                    "industry": industry,
                    "max_pages": max_pages,
                    "timeout": timeout,
                    "use_playwright": True,
                    "crawl": True,
                    "analysis_id": analysis_id,
                },
                daemon=True,
            )
            thread.start()
            self._send_json({"analysis_id": analysis_id, "status": "queued"})
        except Exception as exc:
            self._send_json({"error": f"{type(exc).__name__}: {exc}"})

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def _site_analysis_latest(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return rows(
            conn.execute(
                """
                SELECT a.analysis_id, a.canonical_domain, a.industry, a.status,
                       a.stage, ROUND(a.progress * 100, 1) AS progress_pct,
                       ROUND(a.overall_score, 1) AS overall_score,
                       COUNT(r.recommendation_id) AS recommendations,
                       COALESCE(a.report_path, '') AS report_path,
                       COALESCE(a.error_text, '') AS error_text,
                       a.started_at, a.updated_at, a.completed_at
                FROM site_analyses a
                LEFT JOIN site_analysis_recommendations r
                  ON r.analysis_id = a.analysis_id
                GROUP BY a.analysis_id
                ORDER BY a.started_at DESC
                LIMIT 50
                """
            ).fetchall()
        )

    def _site_analysis_status(
        self,
        conn: sqlite3.Connection,
        analysis_id: str,
    ) -> list[dict[str, Any]]:
        if not analysis_id:
            return []
        return rows(
            conn.execute(
                """
                SELECT analysis_id, canonical_domain, industry, status, stage,
                       ROUND(progress * 100, 1) AS progress_pct,
                       ROUND(overall_score, 1) AS overall_score,
                       COALESCE(report_path, '') AS report_path,
                       COALESCE(error_text, '') AS error_text,
                       started_at, updated_at, completed_at
                FROM site_analyses
                WHERE analysis_id = ?
                """,
                (analysis_id,),
            ).fetchall()
        )

    def _site_analysis_events(
        self,
        conn: sqlite3.Connection,
        analysis_id: str,
    ) -> list[dict[str, Any]]:
        if not analysis_id:
            return []
        return rows(
            conn.execute(
                """
                SELECT created_at, stage, ROUND(progress * 100, 1) AS progress_pct,
                       message
                FROM site_analysis_events
                WHERE analysis_id = ?
                ORDER BY event_id DESC
                LIMIT 30
                """,
                (analysis_id,),
            ).fetchall()
        )

    def _site_analysis_recommendations(
        self,
        conn: sqlite3.Connection,
        analysis_id: str,
    ) -> list[dict[str, Any]]:
        if not analysis_id:
            return []
        return rows(
            conn.execute(
                """
                SELECT rank, category, priority, missing_pattern, title,
                       ROUND(statistical_prevalence, 3) AS statistical_prevalence,
                       ROUND(confidence, 3) AS confidence,
                       estimated_impact, implementation_effort,
                       evidence_examples_json
                FROM site_analysis_recommendations
                WHERE analysis_id = ?
                ORDER BY rank
                LIMIT 40
                """,
                (analysis_id,),
            ).fetchall()
        )

    def _validation_batches(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        rows_for_batches = rows(
            conn.execute(
                """
                SELECT batch_id, status, analyzed_sites, report_path,
                       metrics_json, started_at, completed_at
                FROM observatory_validation_batches
                ORDER BY started_at DESC
                LIMIT 20
                """
            ).fetchall()
        )
        for row in rows_for_batches:
            metrics = json.loads(row.pop("metrics_json") or "{}")
            row["unique_recommendations"] = metrics.get("unique_recommendations", 0)
            row["avg_confidence"] = metrics.get("avg_confidence", 0)
            row["avg_usefulness"] = metrics.get("avg_usefulness", 0)
            row["recommendations_to_remove"] = metrics.get("recommendations_to_remove", 0)
            row["patterns_requiring_data"] = metrics.get("patterns_requiring_data", 0)
        return rows_for_batches

    def _recommendation_analytics(
        self,
        conn: sqlite3.Connection,
        classification: str,
        feature: str,
    ) -> list[dict[str, Any]]:
        clauses = [
            "batch_id = (SELECT batch_id FROM observatory_validation_batches ORDER BY started_at DESC LIMIT 1)"
        ]
        params: list[Any] = []
        if classification:
            clauses.append("classification = ?")
            params.append(classification)
        if feature:
            clauses.append("missing_pattern LIKE ?")
            params.append(f"%{feature}%")
        where = "WHERE " + " AND ".join(clauses)
        return rows(
            conn.execute(
                f"""
                SELECT missing_pattern, category, classification, frequency,
                       analysis_count, ROUND(frequency_rate, 3) AS frequency_rate,
                       ROUND(avg_value_score, 3) AS avg_value_score,
                       ROUND(avg_usefulness_score, 3) AS avg_usefulness_score,
                       ROUND(avg_confidence, 3) AS avg_confidence,
                       ROUND(avg_generic_risk, 3) AS avg_generic_risk,
                       ROUND(avg_uniqueness_score, 3) AS avg_uniqueness_score,
                       industries_json, reason
                FROM recommendation_analytics
                {where}
                ORDER BY CASE classification
                           WHEN 'high_value' THEN 0
                           WHEN 'monitor' THEN 1
                           WHEN 'needs_more_data' THEN 2
                           WHEN 'remove' THEN 3
                           ELSE 4
                         END,
                         avg_value_score DESC, frequency DESC
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _firstvault_sync(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return rows(
            conn.execute(
                """
                SELECT sync_id, trigger_type, trigger_id, status,
                       pending_count, exported_count, skipped_count,
                       failed_count, ROUND(duration_seconds, 3) AS duration_seconds,
                       started_at, completed_at, COALESCE(last_error, '') AS last_error
                FROM firstvault_sync_runs
                ORDER BY started_at DESC
                LIMIT 25
                """
            ).fetchall()
        )

    def _crawl_metrics(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return rows(
            conn.execute(
                """
                SELECT batch_id, status, workers, active_workers, queue_remaining,
                       completed_sites AS completed, failed_sites AS failed,
                       retry_count AS retries,
                       ROUND(throughput_sites_per_minute, 3) AS throughput,
                       ROUND(avg_crawl_seconds, 2) AS avg_crawl_seconds,
                       ROUND(success_rate, 3) AS success_rate,
                       failure_rate_json,
                       ROUND(COALESCE(eta_seconds, 0), 1) AS eta_seconds,
                       next_offset, updated_at
                FROM crawl_batches
                ORDER BY started_at DESC
                LIMIT 1
                """
            ).fetchall()
        )

    def _observatory_health(self) -> list[dict[str, Any]]:
        metrics = observatory_health(self.db_path, write_snapshot=False, report_path=None)
        gate = metrics.get("quality_gate", {})
        return [
            {"metric": "Mining gate", "value": gate.get("message", "")},
            {"metric": "Quality pass", "value": gate.get("passes", False)},
            {"metric": "Verified members", "value": metrics.get("verified_members", 0)},
            {"metric": "Candidate sites", "value": metrics.get("candidate_sites", 0)},
            {"metric": "Proxy-only sites", "value": metrics.get("proxy_only_sites", 0)},
            {"metric": "Pending review sites", "value": metrics.get("pending_review_sites", 0)},
            {
                "metric": "Direct outcome evidence sites",
                "value": metrics.get("direct_outcome_evidence_sites", 0),
            },
            {"metric": "Imported evidence sites", "value": metrics.get("imported_evidence_sites", 0)},
            {"metric": "Manual evidence sites", "value": metrics.get("manual_evidence_sites", 0)},
            {"metric": "Fresh evidence sites", "value": metrics.get("fresh_evidence_sites", 0)},
            {"metric": "Industries represented", "value": metrics.get("industries_represented", 0)},
            {"metric": "Latest evidence", "value": metrics.get("latest_evidence_at", "")},
            {"metric": "Gate failures", "value": "; ".join(gate.get("failures", []))},
        ]

    def _candidate_sources(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return rows(
            conn.execute(
                """
                SELECT cs.source_type, cs.name, cs.trust_level,
                       COUNT(c.candidate_id) AS candidates,
                       cs.updated_at
                FROM candidate_sources cs
                LEFT JOIN observatory_candidates c
                  ON c.discovery_source_id = cs.source_id
                GROUP BY cs.source_id
                ORDER BY candidates DESC, cs.source_type, cs.name
                LIMIT 100
                """
            ).fetchall()
        )

    def _admissions(
        self,
        conn: sqlite3.Connection,
        industry: str,
        domain: str,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if industry:
            clauses.append("industry = ?")
            params.append(industry)
        if domain:
            clauses.append("domain LIKE ?")
            params.append(f"%{domain}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT domain, industry, admission_recommendation,
                       human_review_status, decision,
                       ROUND(confidence, 3) AS confidence,
                       admission_reason, reviewer, updated_at
                FROM observatory_admissions
                {where}
                ORDER BY CASE
                           WHEN human_review_status = 'pending' THEN 0
                           ELSE 1
                         END,
                         updated_at DESC
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _candidate_evidence(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return rows(
            conn.execute(
                """
                SELECT metric_key, evidence_type,
                       COUNT(DISTINCT site_id) AS sites,
                       COUNT(*) AS records,
                       ROUND(AVG(confidence), 3) AS avg_confidence,
                       MAX(observed_at) AS latest_observed_at
                FROM candidate_evidence
                GROUP BY metric_key, evidence_type
                ORDER BY sites DESC, records DESC, metric_key
                LIMIT 300
                """
            ).fetchall()
        )

    def _site_filters(self, industry: str, domain: str, alias: str = "s") -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if industry:
            clauses.append(f"{alias}.industry = ?")
            params.append(industry)
        if domain:
            clauses.append(f"{alias}.domain LIKE ?")
            params.append(f"%{domain}%")
        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params

    def _sites(self, conn: sqlite3.Connection, industry: str, domain: str) -> list[dict[str, Any]]:
        where, params = self._site_filters(industry, domain)
        return rows(
            conn.execute(
                f"""
                SELECT s.domain, s.industry,
                       COALESCE(r.status, 'not_crawled') AS run_status,
                       COALESCE(r.pages_crawled, 0) AS pages_crawled,
                       COALESCE(r.rendered_pages, 0) AS rendered_pages,
                       COALESCE(r.primary_failure_reason, '') AS primary_failure_reason,
                       COUNT(o.observation_id) AS observation_count
                FROM sites s
                LEFT JOIN extraction_runs r ON r.site_id = s.site_id
                  AND r.started_at = (
                    SELECT MAX(r2.started_at) FROM extraction_runs r2 WHERE r2.site_id = s.site_id
                  )
                LEFT JOIN observations o ON o.site_id = s.site_id AND o.run_id = r.run_id
                {where}
                GROUP BY s.site_id, r.run_id
                ORDER BY s.industry, s.domain
                LIMIT 600
                """,
                params,
            ).fetchall()
        )

    def _observatory_sites(
        self,
        conn: sqlite3.Connection,
        status: str,
        industry: str,
        domain: str,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status == "verified":
            clauses.extend(["m.dataset = 'observatory'", "m.eligible_for_mining = 1"])
        elif status == "candidate":
            clauses.append("m.dataset = 'candidate'")
        else:
            clauses.append("m.dataset IN ('observatory', 'candidate')")
        if industry:
            clauses.append("s.industry = ?")
            params.append(industry)
        if domain:
            clauses.append("s.domain LIKE ?")
            params.append(f"%{domain}%")
        where = "WHERE " + " AND ".join(clauses)
        return rows(
            conn.execute(
                f"""
                SELECT s.domain, s.industry, m.status, m.inclusion_reason,
                       m.inclusion_source, m.eligible_for_mining, m.updated_at
                FROM site_dataset_memberships m
                JOIN sites s ON s.site_id = m.site_id
                {where}
                ORDER BY m.eligible_for_mining DESC, s.industry, s.domain
                LIMIT 500
                """,
                params,
            ).fetchall()
        )

    def _audit_targets(
        self,
        conn: sqlite3.Connection,
        industry: str,
        domain: str,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if industry:
            clauses.append("industry = ?")
            params.append(industry)
        if domain:
            clauses.append("canonical_domain LIKE ?")
            params.append(f"%{domain}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT canonical_domain, industry, client_name,
                       first_analysis_id, latest_analysis_id, updated_at
                FROM audit_targets
                {where}
                ORDER BY updated_at DESC, canonical_domain
                LIMIT 500
                """,
                params,
            ).fetchall()
        )

    def _queue(self, conn: sqlite3.Connection, industry: str, domain: str) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if industry:
            clauses.append("industry = ?")
            params.append(industry)
        if domain:
            clauses.append("domain LIKE ?")
            params.append(f"%{domain}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT domain, industry, status, attempts, COALESCE(last_error, '') AS last_error,
                       updated_at
                FROM crawl_queue
                {where}
                ORDER BY CASE status WHEN 'failed' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
                         priority, updated_at DESC
                LIMIT 200
                """,
                params,
            ).fetchall()
        )

    def _pattern_catalog(
        self,
        industry: str,
        query: dict[str, list[str]],
    ) -> list[dict[str, Any]]:
        rows = list_pattern_objects(
            self.db_path,
            source_dataset=query.get("source_dataset", ["observatory"])[0],
            category=query.get("category", [""])[0],
            industry=industry,
            lifecycle_state=query.get("lifecycle_state", [""])[0],
            min_confidence=float(query.get("min_confidence", ["0"])[0] or 0),
            limit=min(500, int(query.get("limit", ["100"])[0] or 100)),
        )
        result = []
        for row in rows:
            validation = row["validation"]
            frequency = row["frequency"]
            result.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "category": row["category"],
                    "lifecycle_state": row["lifecycle_state"],
                    "validation_summary": (
                        f"obs={validation['observed']}; corr={validation['correlated']}; "
                        f"exp={validation['experimentally_validated']}; google={validation['google_documented']}"
                    ),
                    "frequency_summary": (
                        f"{frequency['class']} {frequency['count']}/{frequency['sample_size']} "
                        f"({frequency['prevalence']})"
                    ),
                    "confidence": row["confidence"],
                    "stability": row["stability"],
                    "trend": row["trend"],
                }
            )
        return result

    def _pattern_graph(self, query: dict[str, list[str]]) -> list[dict[str, Any]]:
        graph = load_pattern_graph(
            self.db_path,
            source_dataset=query.get("source_dataset", ["observatory"])[0],
            relationship_type=query.get("relationship_type", [""])[0],
            limit=min(1000, int(query.get("limit", ["300"])[0] or 300)),
        )
        names = {node["id"]: node.get("name", node["id"]) for node in graph["nodes"]}
        return [
            {
                "source": names.get(edge["source"], edge["source"]),
                "target": names.get(edge["target"], edge["target"]),
                "type": edge["type"],
                "confidence": edge["confidence"],
                "support": edge["support"],
                "interpretation": edge["interpretation"],
            }
            for edge in graph["edges"]
        ]

    def _pattern_experiments(self, query: dict[str, list[str]]) -> list[dict[str, Any]]:
        return list_pattern_experiments(
            self.db_path,
            source_dataset=query.get("source_dataset", ["observatory"])[0],
            pattern_id=query.get("pattern_id", [""])[0],
            status=query.get("status", [""])[0],
            limit=min(500, int(query.get("limit", ["100"])[0] or 100)),
        )

    def _failed(self, conn: sqlite3.Connection, industry: str, domain: str) -> list[dict[str, Any]]:
        where, params = self._site_filters(industry, domain)
        if where:
            where = where + " AND f.failure_reason IS NOT NULL"
        else:
            where = "WHERE f.failure_reason IS NOT NULL"
        return rows(
            conn.execute(
                f"""
                SELECT s.domain, s.industry, f.failure_reason, COUNT(*) AS count,
                       MAX(f.detail) AS last_detail
                FROM crawl_failures f
                JOIN sites s ON s.site_id = f.site_id
                {where}
                GROUP BY s.domain, s.industry, f.failure_reason
                ORDER BY count DESC, s.domain
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _history(self, conn: sqlite3.Connection, industry: str, domain: str) -> list[dict[str, Any]]:
        where, params = self._site_filters(industry, domain)
        return rows(
            conn.execute(
                f"""
                SELECT s.domain, s.industry, r.status, r.pages_crawled,
                       COALESCE(r.rendered_pages, 0) AS rendered_pages,
                       r.error_count, r.primary_failure_reason,
                       r.started_at, r.completed_at
                FROM extraction_runs r
                JOIN sites s ON s.site_id = r.site_id
                {where}
                ORDER BY r.started_at DESC
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _patterns(self, conn: sqlite3.Connection, industry: str, feature: str) -> list[dict[str, Any]]:
        clauses = ["industry = 'ALL'", "source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses = ["industry IN ('ALL', ?)", "source_dataset = 'observatory'"]
            params.append(industry)
        if feature:
            clauses.append("feature_key LIKE ?")
            params.append(f"%{feature}%")
        where = "WHERE " + " AND ".join(clauses)
        return rows(
            conn.execute(
                f"""
                SELECT feature_key, industry, ROUND(prevalence, 3) AS prevalence,
                       frequency, sample_size, ROUND(confidence, 3) AS confidence,
                       ROUND(ci_low, 3) AS ci_low, ROUND(ci_high, 3) AS ci_high,
                       supporting_observations, trend,
                       COALESCE(first_seen_at, '') AS first_seen_at,
                       COALESCE(last_seen_at, '') AS last_seen_at
                FROM patterns
                {where}
                ORDER BY prevalence DESC, sample_size DESC, feature_key
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _trend_filters(self, industry: str, feature: str) -> tuple[str, list[Any]]:
        clauses: list[str] = ["source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses.append("industry IN ('ALL', ?)")
            params.append(industry)
        if feature:
            clauses.append("feature_key LIKE ?")
            params.append(f"%{feature}%")
        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params

    def _emerging(self, conn: sqlite3.Connection, industry: str, feature: str) -> list[dict[str, Any]]:
        where, params = self._trend_filters(industry, feature)
        clause = where + (" AND " if where else "WHERE ") + "direction = 'increasing'"
        return rows(
            conn.execute(
                f"""
                SELECT feature_key, industry, ROUND(first_prevalence, 3) AS first_prevalence,
                       ROUND(latest_prevalence, 3) AS latest_prevalence,
                       ROUND(delta, 3) AS delta, ROUND(slope, 4) AS slope,
                       direction, ROUND(confidence, 3) AS confidence
                FROM signal_trends
                {clause}
                ORDER BY delta DESC, confidence DESC, feature_key
                LIMIT 200
                """,
                params,
            ).fetchall()
        )

    def _fastest_growing(self, conn: sqlite3.Connection, industry: str, feature: str) -> list[dict[str, Any]]:
        where, params = self._trend_filters(industry, feature)
        clause = where + (" AND " if where else "WHERE ") + "direction = 'increasing'"
        return rows(
            conn.execute(
                f"""
                SELECT feature_key, industry, ROUND(first_prevalence, 3) AS first_prevalence,
                       ROUND(latest_prevalence, 3) AS latest_prevalence,
                       ROUND(delta, 3) AS delta, ROUND(slope, 4) AS slope,
                       direction, ROUND(confidence, 3) AS confidence
                FROM signal_trends
                {clause}
                ORDER BY slope DESC, delta DESC, confidence DESC
                LIMIT 200
                """,
                params,
            ).fetchall()
        )

    def _industry_comparison(self, conn: sqlite3.Connection, industry: str, feature: str) -> list[dict[str, Any]]:
        clauses: list[str] = ["source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses.append("industry = ?")
            params.append(industry)
        if feature:
            clauses.append("feature_key LIKE ?")
            params.append(f"%{feature}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT feature_key, industry, ROUND(prevalence, 3) AS prevalence,
                       ROUND(overall_prevalence, 3) AS overall_prevalence,
                       ROUND(deviation, 3) AS deviation, ROUND(z_score, 3) AS z_score,
                       ROUND(p_value, 6) AS p_value, significance,
                       sample_size, overall_sample_size, supporting_observations,
                       ROUND(confidence, 3) AS confidence
                FROM industry_baselines
                {where}
                ORDER BY CASE significance
                           WHEN 'industry_specific' THEN 0
                           WHEN 'overrepresented' THEN 1
                           WHEN 'underrepresented' THEN 2
                           ELSE 3
                         END,
                         ABS(z_score) DESC, ABS(deviation) DESC
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _cooccurrences(self, conn: sqlite3.Connection, industry: str, feature: str) -> list[dict[str, Any]]:
        clauses: list[str] = ["source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses.append("industry IN ('ALL', ?)")
            params.append(industry)
        if feature:
            clauses.append("(feature_a LIKE ? OR feature_b LIKE ?)")
            params.extend([f"%{feature}%", f"%{feature}%"])
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT feature_a, feature_b, industry, support, sample_size,
                       ROUND(support_prevalence, 3) AS support_prevalence,
                       ROUND(confidence_a_to_b, 3) AS confidence_a_to_b,
                       ROUND(confidence_b_to_a, 3) AS confidence_b_to_a,
                       ROUND(lift, 3) AS lift, ROUND(phi, 3) AS phi,
                       ROUND(p_value, 8) AS p_value,
                       ROUND(confidence, 3) AS confidence
                FROM pattern_cooccurrences
                {where}
                ORDER BY confidence DESC, lift DESC, support DESC
                LIMIT 300
                """,
                params,
            ).fetchall()
        )

    def _clusters(self, conn: sqlite3.Connection, industry: str, domain: str) -> list[dict[str, Any]]:
        if domain:
            return rows(
                conn.execute(
                    """
                    SELECT domain, industry, cluster_label,
                           ROUND(similarity, 3) AS similarity, signal_count,
                           distinguishing_features_json
                    FROM site_clusters
                    WHERE cluster_run_id = (
                        SELECT cluster_run_id FROM site_clusters
                        WHERE source_dataset = 'observatory'
                        ORDER BY updated_at DESC LIMIT 1
                    )
                      AND source_dataset = 'observatory'
                      AND domain LIKE ?
                    ORDER BY cluster_label, similarity DESC
                    LIMIT 300
                    """,
                    (f"%{domain}%",),
                ).fetchall()
            )
        clauses: list[str] = ["source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses.append("industries_json LIKE ?")
            params.append(f"%{industry}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT cluster_label, site_count, industries_json,
                       top_features_json, distinguishing_features_json
                FROM site_cluster_profiles
                {where}
                  {"AND" if where else "WHERE"} cluster_run_id = (
                    SELECT cluster_run_id FROM site_cluster_profiles
                    WHERE source_dataset = 'observatory'
                    ORDER BY updated_at DESC LIMIT 1
                  )
                ORDER BY cluster_label
                LIMIT 100
                """,
                params,
            ).fetchall()
        )

    def _observations(self, conn: sqlite3.Connection, industry: str, feature: str, domain: str) -> list[dict[str, Any]]:
        clauses: list[str] = [
            "r.dataset_role = 'observatory'",
            "m.dataset = 'observatory'",
            "m.eligible_for_mining = 1",
        ]
        params: list[Any] = []
        if industry:
            clauses.append("s.industry = ?")
            params.append(industry)
        if domain:
            clauses.append("s.domain LIKE ?")
            params.append(f"%{domain}%")
        if feature:
            clauses.append("o.feature_key LIKE ?")
            params.append(f"%{feature}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT s.domain, s.industry, o.feature_key, o.feature_value,
                       ROUND(o.confidence, 3) AS confidence,
                       ROUND(o.completeness_score, 3) AS completeness_score,
                       ROUND(o.evidence_quality, 3) AS evidence_quality,
                       o.source_url, o.observed_at
                FROM observations o
                JOIN sites s ON s.site_id = o.site_id
                JOIN extraction_runs r ON r.run_id = o.run_id
                JOIN site_dataset_memberships m ON m.site_id = s.site_id
                {where}
                ORDER BY o.observed_at DESC
                LIMIT 400
                """,
                params,
            ).fetchall()
        )

    def _evidence(self, conn: sqlite3.Connection, industry: str, feature: str, domain: str) -> list[dict[str, Any]]:
        clauses: list[str] = [
            "r.dataset_role = 'observatory'",
            "m.dataset = 'observatory'",
            "m.eligible_for_mining = 1",
        ]
        params: list[Any] = []
        if industry:
            clauses.append("s.industry = ?")
            params.append(industry)
        if domain:
            clauses.append("s.domain LIKE ?")
            params.append(f"%{domain}%")
        if feature:
            clauses.append("e.feature_key LIKE ?")
            params.append(f"%{feature}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT s.domain, s.industry, e.feature_key, e.source_url,
                       e.evidence_text, ROUND(e.confidence, 3) AS confidence,
                       ROUND(e.evidence_quality, 3) AS evidence_quality,
                       e.observed_at
                FROM evidence e
                JOIN sites s ON s.site_id = e.site_id
                JOIN extraction_runs r ON r.run_id = e.run_id
                JOIN site_dataset_memberships m ON m.site_id = s.site_id
                {where}
                ORDER BY e.observed_at DESC
                LIMIT 400
                """,
                params,
            ).fetchall()
        )

    def _pattern_evidence(self, conn: sqlite3.Connection, industry: str, feature: str, domain: str) -> list[dict[str, Any]]:
        clauses: list[str] = ["pso.source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses.append("s.industry = ?")
            params.append(industry)
        if domain:
            clauses.append("s.domain LIKE ?")
            params.append(f"%{domain}%")
        if feature:
            clauses.append("(pso.signal_key = ? OR pso.signal_key LIKE ?)")
            params.extend([feature, f"%{feature}%"])
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT pso.signal_key, o.observation_id, e.evidence_id,
                       s.domain, s.industry, pso.source_url,
                       e.evidence_text, ROUND(o.confidence, 3) AS confidence,
                       ROUND(o.evidence_quality, 3) AS evidence_quality,
                       o.observed_at
                FROM pattern_signal_observations pso
                JOIN observations o ON o.observation_id = pso.observation_id
                JOIN evidence e ON e.evidence_id = o.evidence_id
                JOIN sites s ON s.site_id = pso.site_id
                {where}
                ORDER BY o.evidence_quality DESC, o.confidence DESC, o.observed_at DESC
                LIMIT 500
                """,
                params,
            ).fetchall()
        )

    def _trends(self, conn: sqlite3.Connection, industry: str, feature: str) -> list[dict[str, Any]]:
        clauses: list[str] = ["source_dataset = 'observatory'"]
        params: list[Any] = []
        if industry:
            clauses.append("industry IN ('ALL', ?)")
            params.append(industry)
        if feature:
            clauses.append("feature_key LIKE ?")
            params.append(f"%{feature}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        return rows(
            conn.execute(
                f"""
                SELECT feature_key, industry, computed_at,
                       ROUND(prevalence, 3) AS prevalence,
                       frequency, sample_size,
                       ROUND(confidence, 3) AS confidence
                FROM pattern_snapshots
                {where}
                ORDER BY computed_at DESC, feature_key, industry
                LIMIT 400
                """,
                params,
            ).fetchall()
        )

    def _send_html(self, text: str) -> None:
        payload = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, data: Any) -> None:
        payload = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def rows(items: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(item) for item in items]


def serve(db_path: str | Path = db.DEFAULT_DB_PATH, port: int = 8765) -> None:
    DashboardHandler.db_path = Path(db_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), DashboardHandler)
    print(f"SEO Skytree Observatory: http://127.0.0.1:{port}")
    server.serve_forever()
