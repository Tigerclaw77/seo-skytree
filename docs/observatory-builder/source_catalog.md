# Source Catalog

Generated: 2026-06-30

This catalog separates candidate-discovery sources from admission-quality evidence sources. Cost and legal terms must be verified before procurement or automated ingestion. URLs are reference links for source review, not an implementation plan.

## Catalog

| Source | Primary Use | Licensing / Legal | Update Frequency | Estimated Coverage | Cost | API | CSV | Legal Restrictions | Strengths | Weaknesses | Confidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Google Search Console | Direct outcome evidence for owned sites | Google API terms; property access required | Near daily with reporting delay | Only verified properties | Free | Yes | Yes | Cannot access third-party sites without authorization | Highest-confidence Google organic clicks, impressions, average position | Low coverage unless owners participate | Very high for owned properties |
| Google Business Profile Performance | Local visibility evidence for owned/managed locations | Google Business Profile API terms; business authorization required | Daily/monthly metrics depending endpoint | Authorized local profiles | Free with API access | Yes | Limited/manual | Access restricted to managed businesses | Strong local-search evidence | Not useful for unaffiliated sites | High for owned local businesses |
| GA4 / first-party analytics | Owned-site organic traffic validation | Google Analytics terms; property access required | Near real time/daily | Owned/authorized properties | Free/paid 360 | Yes | Yes | Not third-party; attribution differs from GSC | Validates actual sessions/conversions | Not pure ranking evidence | High as corroboration |
| Ahrefs | Organic traffic, keywords, referring domains, DR | Commercial terms; redistribution restrictions likely | Frequent vendor refresh | Broad web coverage, varies by market | Paid | Yes | Yes | Contract governs storage/export/use | Strong combined visibility and backlink evidence | Estimates, not first-party truth; paid | High |
| Semrush | Organic traffic, keywords, visibility, authority | Commercial terms; redistribution restrictions likely | Frequent vendor refresh | Broad web coverage, strong keyword database | Paid | Yes | Yes | Contract governs storage/export/use | Strong export path and competitive visibility metrics | Estimates, market/database variance | High |
| Moz | Domain authority and link metrics | Commercial/API terms | Vendor refresh cadence | Broad link index | Paid/free limited | Yes | Yes/manual | Contract governs redistribution | Useful authority corroboration | Less direct organic visibility | Medium-high |
| Majestic | Referring domains, Trust Flow, Citation Flow | Commercial/API terms | Vendor refresh cadence | Large link index | Paid | Yes | Yes/manual | Contract governs redistribution | Strong link-graph corroboration | Link authority is not search outcome by itself | Medium-high |
| DataForSEO | SERP/rank/keyword/backlink APIs | Commercial API terms | On demand / scheduled | Scalable by market/query | Paid usage-based | Yes | API export | Must follow API terms; query design matters | Repeatable rank collection without scraping | Requires query universe design; paid | High for measured query sets |
| Google Ads Keyword Planner / Ads API | Demand proxy and keyword universe | Google Ads terms; account access required | Regular | Keyword-level market demand | Free with Ads account constraints | Yes | Yes/manual | Advertising data, not organic ranking proof | Builds query sets and demand weights | Not winner evidence by itself | Medium as support |
| CrUX | Field user-experience metrics by origin | Google public dataset/API terms | Monthly | Origins with enough Chrome UX data | Free | Yes | BigQuery/CrUX API | Only eligible origins; privacy thresholds | Objective performance/user-experience context | Not SEO outcome evidence | Medium as proxy/context |
| Common Crawl | Public crawl corpus and link/content discovery | Common Crawl terms/open data norms | Monthly crawl releases | Large web crawl, incomplete | Free cloud data costs | Data access, indexes | Data files | Respect terms and robots-derived limitations | Public, reproducible crawl presence/content evidence | Sparse/incomplete for many sites; not ranking data | Medium as proxy |
| Tranco | Research-oriented top-site ranking list | Research dataset terms | Daily lists available | Popular domains globally | Free | Yes/download | Yes | Ranking is traffic/popularity proxy, not SEO proof | Reproducible popularity proxy | No organic-search attribution | Medium-low as proxy |
| Cloudflare Radar | Internet traffic/ranking trends | Cloudflare terms | Frequent/daily | Popular domains, categories, regions | Free | Yes | Limited/download | Terms govern use; aggregate popularity only | Useful popularity/geographic context | Not organic-search-specific | Medium-low as proxy |
| Internet Archive / Wayback CDX | Domain history and stability | Internet Archive terms | Continuous archive | Broad but uneven | Free | Yes | API output | Respect archive terms and rate limits | Validates age/history/content changes | Not outcome evidence | Medium as context |
| Data.gov and agency open data | Government reference/candidate discovery | Public dataset licenses vary | Dataset-specific | US public/government datasets | Free | Often | Often | License varies by dataset | Strong official candidate and recognition source | Usually not search outcome evidence | Medium for legitimacy |
| SEC EDGAR / public company filings | Public company/enterprise candidate discovery | Public data with SEC terms | Filing-driven | Public US companies | Free | Yes | Bulk data | Not SEO evidence | Enterprise/market-status stratification | Excludes private/SMB; not search outcome | Medium as stratifier |
| Census / government business datasets | Geography and business-size stratification | Public data terms | Annual/periodic | US businesses/geographies | Free | Yes | Yes | Aggregated; not site-specific outcome | Coverage targets and representativeness | Not website-level winner evidence | Medium as coverage support |
| Official association directories | Candidate discovery and legitimacy | Directory terms vary | Varies | Industry-specific | Free/paid varies | Sometimes | Sometimes | Scraping/redistribution often restricted | Strong vertical relevance and status | Often incomplete; not traffic evidence | Medium as supporting evidence |
| Government licensing registries | Candidate discovery for regulated sectors | Public registry terms vary | Varies | Healthcare, legal, financial, contractors | Free | Sometimes | Often | Use limited by agency terms | Objective legitimacy and geography | Not search performance | Medium as support |
| Public ranking datasets | Candidate discovery and external validation | Dataset terms vary | Varies | Depends dataset | Free/paid | Sometimes | Often | Must inspect license | Can provide independent winner lists | Methodology may be opaque | Medium if methodology is clear |
| Public domain authority datasets | Authority proxy | License varies by provider | Varies | Varies | Free/paid | Sometimes | Often | Often unclear redistribution terms | Cheap authority screening | Methodology may be opaque/stale | Low-medium |
| Industry leader lists | Candidate discovery | Publisher terms; often copyrighted | Annual/periodic | Vertical-specific | Free/paid | Rarely | Manual | Usually not reusable as dataset without permission | Good candidate seeding | Editorial bias; not search outcome | Low-medium |
| Official award lists | Recognition support | Award/publisher terms | Annual | Vertical-specific | Free/paid | Rarely | Manual | Copyright and use restrictions | Can support manual expert review | Awards can be pay-to-play or subjective | Low-medium |
| Public company lists / Fortune-style lists | Enterprise candidate discovery | Publisher terms vary | Annual | Large companies | Free/paid | Rarely | Manual | Redistribution restrictions likely | Enterprise stratification | Brand/size, not SEO success | Low-medium |
| Open source datasets / Kaggle-style lists | Candidate discovery | Dataset license varies | Varies | Highly variable | Free/paid | Sometimes | Yes | Must inspect license and provenance | Fast candidate supply | Quality/provenance uneven | Low unless verified |
| BuiltWith/Wappalyzer-style tech datasets | Website type stratification | Commercial terms | Vendor-specific | Broad web tech coverage | Paid/free limited | Yes | Yes | Contract restrictions | Useful for site-type/stack stratification | Not outcome evidence | Medium as stratifier |
| Similarweb | Traffic/share estimates | Commercial terms | Vendor refresh cadence | Broad, strongest on larger sites | Paid/free limited | Yes/enterprise | Yes/manual | Contract governs redistribution | Useful traffic corroboration | Estimates and cost; not always organic-only | Medium-high as support |
| Sistrix / SEO visibility indexes | Organic visibility by market | Commercial terms | Frequent | Strong in some markets | Paid | Yes | Yes | Contract restrictions | Mature visibility index for markets | Coverage varies by country | High where market coverage exists |
| SerpApi / other SERP APIs | SERP measurement | Commercial API terms | On demand | Query/market dependent | Paid | Yes | API export | Must follow API terms | Repeatable spot checks | Query universe design required | Medium-high |

## Source Confidence Rules

- Direct first-party data has the highest confidence but lowest coverage.
- Paid SEO platforms are admission-grade when exported with timestamp and metric definitions, but should be cross-checked where possible.
- Link authority sources are corroborating evidence, not sufficient proof of search dominance.
- Public popularity and crawl datasets are proxy-only unless paired with organic visibility evidence.
- Editorial lists and awards can discover candidates, but they are not scientific admission evidence by themselves.

## Reference Links

- Google Search Console API: https://developers.google.com/webmaster-tools/v1/searchanalytics/query
- Google Business Profile Performance API: https://developers.google.com/my-business/reference/performance/rest
- CrUX documentation: https://developer.chrome.com/docs/crux
- Common Crawl: https://commoncrawl.org/
- Tranco: https://tranco-list.eu/
- Cloudflare Radar: https://radar.cloudflare.com/
- Internet Archive CDX API: https://github.com/internetarchive/wayback/tree/master/wayback-cdx-server
- Data.gov: https://data.gov/
- SEC EDGAR APIs: https://www.sec.gov/search-filings/edgar-application-programming-interfaces
- Ahrefs API docs: https://docs.ahrefs.com/docs/api/reference/introduction
- Semrush API: https://developer.semrush.com/api/
- Moz API: https://moz.com/products/api
- Majestic API: https://developer-support.majestic.com/api/
- DataForSEO docs: https://docs.dataforseo.com/
