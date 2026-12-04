# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `trialmap.regulatory`: US patents and exclusivities from FDA's own data. `OrangeBook`
  (small molecules: listed patents, with pediatric extensions merged, exclusivities and
  generics) and `PurpleBook` (biologics: 12-year reference-product and orphan exclusivity,
  biosimilars and interchangeables). Monthly bulk files are downloaded on first use, kept for
  30 days and searched locally; an older copy is used if a refresh fails. `.protection(drug)`
  accepts an INN, a salt form or a brand name. Both Purple Book layouts FDA has published are
  read.
- `trialmap.rwe.FdaExclusivitySource` (`fda_exclusivity`): the same data as evidence columns
  (`protected_until`, `substance_patent_expiry`, `n_generics`, `n_biosimilars`...) for
  `RweCollector`, `pipeline_rwe()` and `landscape()`. Opt-in.
- CLI: `trialmap patents DRUG...` (`--json`, `--refresh`, `--combinations`), `patents` in
  `--rwe-sources`, and the FDA files in `trialmap cache info|clear`.
- `trialmap.loe`: `loe_report(landscape, within_years)` groups a landscape's approved drugs by
  when their US protection ends (`expiring`, `already_open`, `protected`, `no_date`) and lists
  the phase 3 drugs not yet approved in the US as challengers. `basis="core"` (substance
  patent / 12-year exclusivity) or `"protected_until"`. Also `Landscape.loe_report()`.
- `Landscape.add_evidence(collector, top=None, include_unresolved=False)` adds evidence after
  the search, keeping what was collected before; `landscape(collector=...)` now uses it.
- CLI: `trialmap landscape --patents` and `--loe-within YEARS` (`--loe-basis`).
- Demo app: a Patents & Exclusivity page, and on the Landscape page an "Add US patents &
  exclusivity" option with a Loss of exclusivity tab.
- `trialmap.targets`: drug targets and mechanisms of action from the Open Targets Platform.
  `OpenTargetsClient.drug()`, `.drugs_by_name()` (batched), `.find_target()` and
  `.target_drugs()`. Names are matched exactly; ambiguous names get no targets.
- `trialmap.rwe.MechanismSource` (`mechanism`): target and mechanism columns. Sources with a
  `prefetch()` method are now called once with every drug by `Landscape.add_evidence()`.
- `landscape(..., by="target")` searches trials for every drug acting on a target, and
  `condition=` narrows any search to one disease; `Landscape.target`, `.target_drugs`,
  `.targets_of()`, and a `target` pivot dimension.
- Loss of exclusivity: `targets` on drugs and challengers, `same_target_as` on challengers,
  and `same_target_only=`.
- CLI: `trialmap target QUERY`, `landscape --by target --condition --targets
  --same-target-only`, `mechanism` in `--rwe-sources`. Demo app: Target search mode, an
  optional condition, "Add drug targets", the Drug target pivot and a same-target filter.
- `trialmap.landscape`: one search (keyword, disease, drug or company) joined across trials,
  companies, drugs and, optionally, real-world evidence, as one row per trial × company × drug.
  `Landscape.summary()`, `.pivot(rows, columns, measure)`, `.drug_rows()`, `.trial_rows()`,
  `.to_csv()` and `.to_frame()`. Pivots count distinct trials, drugs or companies.
- CLI: `trialmap landscape QUERY --by disease|drug|keyword|company`, with `--pivot`,
  `--measure`, `--top`, `--rwe` and `--rwe-top`.
- Demo app: a Landscape page with summary tiles, pivot and heatmap, treemap, drugs, trials and
  CSV downloads.

### Changed
- Drug-name lookups run in parallel: `AssetResolver(workers=8)` looks up several drugs at the
  same time (`resolve_many()`, `resolve_interventions()`), and `build_pipeline()` and
  `landscape()` resolve each distinct intervention once, up front. Results and their order are
  unchanged; each resolver's rate limit still applies. ChEMBL gets at most 3 requests at once
  (`max_concurrency`), and drugs whose lookup failed on a busy server are retried one at a time
  after the parallel pass. CLI: `--workers N` (1 = one at a time).

### Changed
- New "Hex lens" logo and brand: README header, demo app theme (colours, fonts, sidebar logo,
  favicon, navigation icons, chart colours) and the marketing site, in light and dark mode.
  Logo files and palette are in `docs/brand/`.
- Website: navy hero with the full logo, a light/dark toggle (remembered per browser), phase-bar accents on section labels, code highlighting
  and comparison-table colours from the brand palette (all text at WCAG AA in light and dark).

### Fixed
- `Landscape.summary()["fda_approved"]` counted only openFDA approvals and showed 0 when only
  other evidence was collected; it now also counts drugs in the Orange or Purple Book, and is
  left out when neither source was used.
- Demo app, Real-World Evidence page: the observational-studies tile always showed 0 because it
  read a metric name the library doesn't return (`n_observational` instead of `n_studies`). It
  now shows the study count, with the number still active.
- Website: the "Search trials" example used `filter_phase`, which doesn't exist; it now filters
  by phase with `filter_advanced="AREA[Phase]PHASE3"` and shows real output.

## [0.1.2] - 2026-11-23

### Fixed
- README: links to the demo app, LICENSE, NOTICE and CONTRIBUTING.md now use full GitHub URLs,
  so they work on PyPI.

## [0.1.1] - 2026-11-18

### Changed
- Package metadata: more PyPI keywords, plus "Documentation" and "Source Code" project links.
- README: new "Use cases" and "Demo app" sections, and an OpenSSF Scorecard badge.

## [0.1.0] - 2026-11-17

### Added
- **ClinicalTrials.gov v2 client (`CTGovClient`)** for all 9 endpoints in API spec 2.0.5:
  - studies search, single study, metadata, search areas, enums, the three stats endpoints,
    and version;
  - every search parameter as a typed keyword argument (`StudyQueryParams`), or a reusable
    `StudyQuery`;
  - pagination that follows `nextPageToken` (`iter_studies`, `iter_pages`), with `max_studies`;
  - retries with backoff on 429/5xx (honouring `Retry-After`), timeouts, rate limiting, and a
    configurable User-Agent;
  - every single-study format: JSON, CSV, `json.zip`, FHIR JSON and RIS.
- **Typed models:** dataclasses for the commonly used study sections, plus TypedDicts for all
  of the raw JSON and enums for every API enum. Both are generated from the pinned OpenAPI spec.
- **Flat output:** `study_rows` / `to_frame`, with `explode=` for interventions, sponsors or
  conditions. pandas is optional, through the `[pandas]` extra.
- **Drug-code → asset resolution (`AssetResolver`):**
  - resolvers for ChEMBL (exact synonym), PubChem (INN preferred), NCI EVS (exact match) and
    user mappings;
  - name cleaning and splitting of multi-product names;
  - a SQLite cache where errors are never cached.
- **Company workflows:** `trials_for_companies` (with aliases and lead/collaborator roles),
  `companies_for_keywords`, and `build_pipeline` (company × asset).
- **Real-world evidence (`trialmap.rwe`):**
  - four public sources: ClinicalTrials.gov observational studies and registries, FDA
    approvals and boxed warnings (openFDA Drugs@FDA and labels), FAERS adverse-event reports
    (openFDA), and PubMed real-world-evidence publication counts;
  - `RweCollector` runs them per drug with a 30-day SQLite cache (errors never cached), and
    `pipeline_rwe` adds the results to every company × asset row;
  - pluggable: any object with `name` and `fetch()` is a source (e.g. licensed in-house data).
- **CLI:** `trialmap trials | resolve | rwe | cache`, writing CSV or JSON; `trials --rwe` adds
  an `<out>_rwe` file.

[Unreleased]: https://github.com/robertkalapurackal/trialmap/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/robertkalapurackal/trialmap/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/robertkalapurackal/trialmap/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/robertkalapurackal/trialmap/releases/tag/v0.1.0
