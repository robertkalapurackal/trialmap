# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Trial details in the exports.** `trials` output gains `official_title`, `acronym` and
  `intervention_descriptions` (one per intervention, on one line); landscape rows gain
  `official_title` and `acronym`. These were already downloaded and parsed into `Study`, so no
  extra requests are made.
- **`trialmap.hints`**: `route_hints` and `modality_hints` read how a drug is given (intravenous,
  subcutaneous, oral...) and what kind of drug it is (T-cell engager, ADC, antibody, CAR-T,
  vaccine...) from titles and intervention descriptions, with the visible keyword maps
  `ROUTE_PATTERNS` and `MODALITY_PATTERNS`. They appear as `routes` and `modality_hints` in
  `trials` output and `study_rows()`, `intervention_routes` with `explode="interventions"`, and
  as `route` and `modality_hint` on landscape rows, which are also new pivot dimensions
  (`--pivot modality_hint,phase`). Routes are read from drug interventions only, never from
  titles, so "stage IIIB/IV" or "oral cancer" is not taken for a route. Hints, not facts: an
  empty value means no phrase matched.

- **Arms, masking, eligibility, primary outcomes and sites.** `Study` gains `arm_groups`
  (`ArmGroup`: label, type, description, intervention names), `intervention_model`, `masking`,
  `healthy_volunteers`, `sex`, `minimum_age`, `maximum_age`, `std_ages`, `primary_outcomes`,
  `countries` and `site_count`, and `Study.arm_types()` / `Study.arm_role()` for an
  intervention. Landscape rows gain `arm_role`, `masking`, `healthy_volunteers`, `age_groups`,
  `countries`, `site_count` and `primary_outcomes`, with new pivot dimensions `arm_role`,
  `masking`, `healthy_volunteers` and `country` (one count per site country). `trials` output
  and `study_rows()` gain the same columns, and `intervention_arm_roles`.

### Changed

- The company and landscape searches (`PIPELINE_FIELDS`) now also request the eligibility
  summary fields, primary outcome measures and site countries: about 20% more data per page.
- New columns in `<out>_trials.csv` and `<out>_landscape.csv` (listed above). Code that reads
  these files by column name is unaffected; code that reads them by position needs updating.

## [0.4.0] - 2026-12-22

Drug repurposing hypotheses: from a disease to existing drugs that act on its targets but are not
developed for it. The output is a list for expert review. It is not evidence that a drug works,
and it is not medical, legal or investment advice.

### Added

- **`trialmap.repurposing.repurpose`**: a disease in (an ID, a `Disease`, or an exact name), a
  `RepurposingReport` out: the disease's top targets, the drugs approved for it, the drugs in
  development for it, and the candidates. Salt forms are merged into their parent molecule.
  Candidates are filtered by action type (default: inhibiting actions, per drug and target pair)
  and stage, and carry three lanes of support (target, trial, literature) with thresholds as
  parameters, boxed-warning body systems, exclusivity and generic availability, other
  indications, and links. A lane says whether it found nothing (`not_supported`), could not look
  (`failed`) or was not looked up. Expensive lookups run for the first `max_candidates` (default
  50) only, on a bounded number of threads, with a `progress` callback for steppers.
- **Open Targets, diseases:** `OpenTargetsClient.find_disease`, `get_disease`, `resolve_disease`,
  `disease_targets`, `disease_drugs`, `drug_indications` (batched) and `data_release`; the types
  `Disease`, `TargetAssociation`, `Indication`; `INHIBITING_ACTIONS`, `action_matcher` and
  `stage_rank`. A disease name must match exactly: otherwise `AmbiguousDiseaseError` (or
  `DiseaseNotFoundError`) carries the ranked hits in `.hits`.
- `DrugInfo.parent_id`, `parent_name`, `merge_key` and `display_name`: the parent molecule of a
  salt form, read from Open Targets.
- **`FdaLabelSource`** (`fda_label`): which body systems the boxed warning on a drug's US labels
  names, from a visible keyword map (`BOXED_WARNING_ORGANS`). Three states (a boxed warning,
  labels but none, no US label), the matched phrase and sentence, and the label's set ID and date.
  No flag is not a safety claim.
- **`CtgovInterventionalSource`** (`ctgov_interventional`): interventional ClinicalTrials.gov
  studies of a drug, optionally in a condition, with counts by status and the most recent studies.
- `PubMedSource(condition=..., condition_synonyms=...)`: counts papers with both the drug and the
  disease in the title or abstract. The source name stays `pubmed`.
- README: a "How it works" section with an architecture diagram and a data integration diagram
  (`docs/images/`, PNG with editable SVG, with the logos of the data sources). The images use
  absolute URLs so they show on PyPI.

### Changed

- `RweCollector` caches a source's answer under the drug plus the source's optional
  `cache_scope`, so a count for "imatinib AND a disease" never answers for plain "imatinib".
  Sources without a `cache_scope` use the same keys as before, so existing caches stay valid.
- `OpenTargetsClient.target_drugs` also reads each drug's parent molecule (one more field in the
  same request).

### Security

- Demo app requires `streamlit>=1.54.0` (PYSEC-2026-212, PYSEC-2026-2285).
- GitHub Actions and the demo's Docker base image are pinned to commit SHAs and digests; Dependabot now also updates the Docker base image.

## [0.3.1] - 2026-12-10

The repository is public. The PyPI page now shows the logo and links to the new website.

### Changed

- `trialmap crl` says "not classified, read the letter" instead of "-" when no deficiency
  heading is recognised; most of those letters still give reasons in plain paragraphs.
- README: the logo uses absolute URLs, so it shows on PyPI; new advice for company names that
  other companies share once the legal form is dropped (Merck & Co. vs Merck KGaA).
- The website (`app/web/`) covers 0.3.0 and is published to GitHub Pages at
  https://robertkalapurackal.github.io/trialmap/, which is now the PyPI Homepage link.
- The demo's compose file moved to `app/demo/docker-compose.yml`, with a fixed project name
  (`trialmap-demo`).

## [0.3.0] - 2026-12-09

Company searches now find companies whatever legal form you type, and a new source shows
whether FDA has turned a drug down, and why.

### Added
- **FDA Complete Response Letters** (`trialmap.regulatory.CompleteResponseLetters`): the
  letters FDA sends when it will not approve an NDA or BLA, from the openFDA bulk file
  (downloaded on first use, kept 30 days, searched locally). Search by drug
  (`for_drug(drug, names=..., applications=...)`), application or company. Each `CrlLetter`
  has its date, applications, company, later approval status and `deficiency_areas` (product
  quality, facility inspection, clinical, clinical pharmacology, nonclinical, device / human
  factors, REMS), read from the letter's section headings.
- `trialmap.rwe.FdaCrlSource` (`fda_crl`, opt-in): the same as evidence columns
  (`n_letters`, `latest_letter`, `approved_after_latest`, `deficiency_areas`...). It takes
  each drug's applications and brand names from the Orange and Purple Books, because letters
  often name a drug only by brand or research code.
- CLI: `trialmap crl DRUG[:CODE,...] [--company NAME]`; `crl` in `--rwe-sources`.
- `trials_for_companies(..., fallback=True)` and `trialmap trials --fallback-names`: when a
  company name finds nothing, retry shorter forms (`"HOOKIPA Pharma Inc."` → `"HOOKIPA"`).
  `fallback_names()` lists them.
- `strip_legal_suffix()`: a company name without its legal form.

### Changed
- **Company names ignore legal forms.** `Company("Merus N.V.")` now finds the trials of
  "Merus B.V." (before: none), and `"miRecule. inc"` searches `"miRecule"`. Inc, LLC, Ltd,
  PLC, N.V., B.V., GmbH, AG, A/S, AB, S.A., S.p.A., K.K. and others are dropped from the
  search and from sponsor matching. When the name given has a legal form, a matching sponsor
  must also look like a company (not a person or a foundation). `exact=True` keeps the old,
  exact behaviour. `TrialSponsor.query` is now the name as searched.

## [0.2.0] - 2026-12-07

One search now answers the competitive questions: who is running trials in a disease or on a
target, which approved drugs lose US protection soon, and which phase 3 drugs are ready to
replace them.

### Highlights
- **Landscape**: one search (keyword, disease, drug, company or target) joined across trials,
  companies, drugs and evidence, as one pivotable table.
- **US patents and exclusivity** from the FDA Orange and Purple Books, and a
  **loss-of-exclusivity report**: approved drugs losing protection, next to the phase 3
  challengers.
- **Drug targets and mechanisms** from Open Targets: search trials by target (`IL13`, `JAK1`)
  and pivot by target.
- **Faster drug-name lookups**, several at a time.

### Added
- **Landscape** (`trialmap.landscape`): `landscape(query, by=...)` gives one row per trial ×
  company × drug. `Landscape.summary()`, `.pivot(rows, columns, measure)`, `.drug_rows()`,
  `.trial_rows()`, `.to_csv()` and `.to_frame()`; pivots count distinct trials, drugs or
  companies. `condition=` narrows any search to one disease.
  `Landscape.add_evidence(collector, top=None, include_unresolved=False)` adds evidence after
  the search, keeping what was collected before; sources with a `prefetch()` method are called
  once with every drug.
- **Patents and exclusivity** (`trialmap.regulatory`): `OrangeBook` (small molecules: listed
  patents, with pediatric extensions merged, exclusivities and generics) and `PurpleBook`
  (biologics: 12-year reference-product and orphan exclusivity, biosimilars and
  interchangeables). Monthly bulk files are downloaded on first use, kept for 30 days and
  searched locally; an older copy is used if a refresh fails. `.protection(drug)` accepts an
  INN, a salt form or a brand name. Both Purple Book layouts FDA has published are read.
- `trialmap.rwe.FdaExclusivitySource` (`fda_exclusivity`, opt-in): the same data as evidence
  columns (`protected_until`, `core_expiry`, `substance_patent_expiry`, `n_generics`,
  `n_biosimilars`...).
- **Loss of exclusivity** (`trialmap.loe`): `loe_report(landscape, within_years)`, also
  `Landscape.loe_report()`, groups approved drugs by when their US protection ends (`expiring`,
  `already_open`, `protected`, `no_date`) and lists the phase 3 drugs not yet approved in the US
  as challengers. `basis="core"` (substance patent / 12-year exclusivity) or
  `"protected_until"`; with targets, `same_target_as` and `same_target_only=`.
- **Targets** (`trialmap.targets`): `OpenTargetsClient.drug()`, `.drugs_by_name()` (batched),
  `.find_target()` and `.target_drugs()`. Names are matched exactly; ambiguous names get no
  targets. `trialmap.rwe.MechanismSource` (`mechanism`) adds target and mechanism columns.
  `landscape(..., by="target")` searches trials for every drug acting on a target;
  `Landscape.target`, `.target_drugs`, `.targets_of()` and a `target` pivot dimension.
- **CLI**: `trialmap landscape QUERY --by disease|drug|keyword|company|target` with `--pivot`,
  `--measure`, `--top`, `--rwe`, `--rwe-top`, `--condition`, `--patents`, `--targets`,
  `--loe-within YEARS`, `--loe-basis` and `--same-target-only`; `trialmap patents DRUG...`;
  `trialmap target QUERY`; `patents` and `mechanism` in `--rwe-sources`; the FDA files in
  `trialmap cache info|clear`.
- **Demo app**: a Landscape page (summary tiles, pivot and heatmap, treemap, drugs, trials, CSV
  downloads; target search, condition filter, US patents and drug targets, and a Loss of
  exclusivity tab) and a Patents & Exclusivity page.

### Changed
- Drug-name lookups run in parallel: `AssetResolver(workers=8)` looks up several drugs at the
  same time (`resolve_many()`, `resolve_interventions()`), and `build_pipeline()` and
  `landscape()` resolve each distinct intervention once, up front. Results and their order are
  unchanged; each resolver's rate limit still applies. ChEMBL gets at most 3 requests at once
  (`max_concurrency`), and drugs whose lookup failed on a busy server are retried one at a time
  after the parallel pass. CLI: `--workers N` (1 = one at a time).
- `HttpClient` accepts JSON request bodies (for GraphQL).
- New "Hex lens" logo and brand: README header, demo app theme and the website, in light and
  dark mode. Logo files and palette are in `docs/brand/`.

### Fixed
- `Landscape.summary()["fda_approved"]` counted only openFDA approvals and showed 0 when only
  other evidence was collected; it now also counts drugs in the Orange or Purple Book, and is
  left out when neither source was used.
- Demo app, Real-World Evidence page: the observational-studies tile always showed 0 (it read
  `n_observational` instead of `n_studies`).
- Website: the "Search trials" example used `filter_phase`, which doesn't exist; it now uses
  `filter_advanced="AREA[Phase]PHASE3"`.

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

[Unreleased]: https://github.com/robertkalapurackal/trialmap/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/robertkalapurackal/trialmap/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/robertkalapurackal/trialmap/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/robertkalapurackal/trialmap/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/robertkalapurackal/trialmap/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/robertkalapurackal/trialmap/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/robertkalapurackal/trialmap/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/robertkalapurackal/trialmap/releases/tag/v0.1.0
