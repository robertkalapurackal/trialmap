<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/robertkalapurackal/trialmap/main/docs/brand/trialmap-logo-dark.svg">
    <img alt="trialmap" src="https://raw.githubusercontent.com/robertkalapurackal/trialmap/main/docs/brand/trialmap-logo.svg" width="360">
  </picture>
</p>

# trialmap

[![CI](https://github.com/robertkalapurackal/trialmap/actions/workflows/ci.yml/badge.svg)](https://github.com/robertkalapurackal/trialmap/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/trialmap)](https://pypi.org/project/trialmap/)
[![PyPI Downloads](https://static.pepy.tech/personalized-badge/trialmap?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/trialmap)
[![Python ≥ 3.10](https://img.shields.io/pypi/pyversions/trialmap)](https://pypi.org/project/trialmap/)
[![License: Apache-2.0](https://img.shields.io/pypi/l/trialmap)](https://github.com/robertkalapurackal/trialmap/blob/main/LICENSE)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/robertkalapurackal/trialmap/badge)](https://securityscorecards.dev/viewer/?uri=github.com/robertkalapurackal/trialmap)

A typed Python client for the **ClinicalTrials.gov v2 API**. It also turns the drug codes in trial
records (`NSC 740`, `10-1074`, `VRC-HIVMAB060-00-AB`) into **named assets** (methotrexate,
zinlirvimab, VRC01), groups a sponsor's trials into a **pipeline** (company → asset → trials),
and adds **real-world evidence** from public sources (FDA approvals, adverse-event reports,
observational studies, PubMed), **US patents and exclusivities** (FDA Orange and Purple Books)
and **drug targets and mechanisms** (Open Targets). One search joins all of it into a
**landscape**, including which approved drugs lose protection soon and which phase 3 drugs are
ready to replace them. From a disease it can also build **drug repurposing hypotheses** for
expert review.

```console
$ pip install trialmap              # core: httpx + platformdirs
$ pip install "trialmap[pandas]"    # + DataFrame output
```

Requires Python ≥ 3.10.

## How it works

trialmap sits between your code and the public sources of drug development data. You call a
workflow (`landscape()`, `loe_report()`, `build_pipeline()`), a building block (`CTGovClient`,
`AssetResolver`, `RweCollector`) or the `trialmap` command. It queries the sources when you run
it, keeps the answers in a cache on your machine, and hands back typed objects, plain rows or
DataFrames. It ships no third-party data, and it calls only the services listed in
[Data sources and terms](#data-sources-and-terms).

![trialmap architecture: your code, the command line, the demo app and your applications call the trialmap package, which has workflows, building blocks and shared plumbing, uses a local cache, and queries public data sources; your own resolvers and evidence sources plug in](https://raw.githubusercontent.com/robertkalapurackal/trialmap/main/docs/images/trialmap-architecture.png)

Your own data (internal compound codes, claims, EHR, registries) joins through three small
interfaces: a `MappingResolver`, a resolver with a `lookup()` method, or an evidence source with a
`fetch()` method. Private or licensed data stays in your process and never becomes part of the
package.

### How the data is joined

![How trialmap joins data: trials from ClinicalTrials.gov are joined to companies by sponsor name, to drugs by cleaned intervention name, and to evidence by drug name, giving one table that supports pivots, loss of exclusivity reports and exports](https://raw.githubusercontent.com/robertkalapurackal/trialmap/main/docs/images/trialmap-data-integration.png)

One search becomes one table. Trials come from ClinicalTrials.gov and are joined to companies by
sponsor name, to drugs by cleaned intervention name, and then to evidence by the resolved drug name.
Every drug match records its source, source ID and link. A code nothing recognises is flagged
`needs_review`, and a source that fails is listed instead of hidden. Read the numbers with care:
adverse-event counts are reports, not rates, and protection dates are estimates, not forecasts.
The sections below say how to read each source.

The logos in the diagrams belong to their owners (NLM, NCBI, NCI, FDA, EMBL-EBI and Open Targets).
They only show where data comes from, and trialmap is not affiliated with or endorsed by any of them.

## Use cases

- **Competitive intelligence** — Pull Phase 2/3 trials for a set of sponsors, resolve every drug code to a canonical INN, and produce a company × asset pipeline table. Runs in minutes against the live ClinicalTrials.gov API; no scraping, no manual pagination.
- **Systematic review** — Iterate over every recruiting trial for a condition with a single `iter_studies()` call. Add FDA approval status, FAERS adverse-event signal counts and PubMed publication totals for each drug in the same script.
- **Pharmacovigilance screening** — Pull FAERS report counts, FDA approval dates and observational study counts for a drug list in one call per drug, with results cached on disk between runs.
- **Internal pipeline enrichment** — Register proprietary compound codes via `MappingResolver`; trialmap resolves those first, then falls through to ChEMBL/PubChem for everything else. Plug in claims, EHR or registry data via a custom `RweSource`.
- **Landscape in one search** — Search a disease, drug, keyword, company or target once and get every trial, sponsor and drug joined into one table: pivot it by company × phase, target × phase, drug × condition, or anything else, and export it. Optionally add real-world evidence, patents and targets.
- **Loss-of-exclusivity watch** — For a disease, list the approved drugs whose US patents and exclusivities run out in the next few years, next to the phase 3 drugs not yet approved, and which of them act on the same target.
- **Mechanism landscape** — Start from a target (`IL13`, `JAK1`): every drug acting on it, every trial of those drugs, optionally for one disease.
- **Repurposing hypotheses**: Start from a disease: its top targets, the drugs that act on them, which of those are already approved or in development for it, and which are not, each with trial, literature, boxed-warning and exclusivity context. A list for experts to review, not evidence that a drug works.
- **No-code researcher interface** — The bundled [Streamlit demo app](https://github.com/robertkalapurackal/trialmap/tree/main/app/demo) lets non-programmers search trials, resolve drugs, build pipelines, pull real-world evidence and explore landscapes, patents and targets from a browser. Run it locally with one Docker command.

## Why

ClinicalTrials.gov retired its classic API in 2024. Existing wrappers leave gaps:

| | `pytrials` 1.0 | trialmap |
|---|---|---|
| Search fields | `query.term` only | every `query.*`, `filter.*`, `postFilter.*`, `aggFilters`, `geoDecay`, `fields`, `sort`… (checked against the OpenAPI spec in CI) |
| Pagination | capped at 1000, no `pageToken` | `iter_studies()` follows `nextPageToken`; optional `max_studies` |
| Encoding | search text pasted into the URL ("Texas A&M University" breaks) | parameters are URL-encoded by httpx |
| Nested data | flattened CSV | typed models + raw JSON; DataFrames can be exploded per intervention/sponsor |
| Drug → asset | — | ChEMBL → PubChem (+ NCI EVS, your own lists) with caching |
| Real-world evidence | — | openFDA approvals + FAERS, observational studies, PubMed counts |
| Patents and exclusivity | — | FDA Orange and Purple Books: patents, exclusivities, generics, biosimilars |
| Targets and mechanisms | — | Open Targets: drug → targets, target → drugs, search trials by target |
| Repurposing hypotheses | none | disease → targets → drugs not yet developed for it, with trial, literature, label and exclusivity context |

## Quick start: the API client

```python
from trialmap import CTGovClient, Status, Phase

with CTGovClient() as ct:
    # every page, typed
    for study in ct.iter_studies(
        query_spons='"National Cancer Institute"',
        filter_overall_status=[Status.RECRUITING, Status.NOT_YET_RECRUITING],
        filter_advanced="AREA[Phase](PHASE2 OR PHASE3)",
        max_studies=500,
    ):
        print(study.nct_id, study.phases, study.lead_sponsor.name, study.brief_title)
        for iv in study.interventions:
            print("   ", iv.type, iv.name, iv.other_names)

    ct.count_studies(query_cond='"atopic dermatitis"')  # → int
    page = ct.search_studies(query_intr="triapine", page_size=50, count_total=True)
    page.studies, page.next_page_token, page.total_count

    study = ct.get_study("NCT02256631")  # typed
    # format: json | csv | json.zip | fhir.json | ris
    fhir = ct.get_study_raw("NCT02256631", format="fhir.json")
    raw = study.raw["resultsSection"]  # all the JSON is still there
```

Every endpoint in the v2 spec is covered:

| Endpoint | Method |
|---|---|
| `GET /studies` | `search_studies`, `search_studies_raw` (json/csv), `iter_studies`, `iter_pages`, `count_studies` |
| `GET /studies/{nctId}` | `get_study`, `get_study_raw` |
| `GET /studies/metadata` | `metadata(include_indexed_only=, include_historic_only=)` |
| `GET /studies/search-areas` | `search_areas()` |
| `GET /studies/enums` | `enums()` |
| `GET /stats/size` | `size_stats()` |
| `GET /stats/field/values` | `field_values(fields, types=)` |
| `GET /stats/field/sizes` | `field_sizes(fields)` |
| `GET /version` | `version()` |

**Search parameters** are keyword arguments: the API name in snake_case (`query.cond` → `query_cond`,
`filter.overallStatus` → `filter_overall_status`, `postFilter.geo` → `post_filter_geo`). The
full list, with docs, is `trialmap.StudyQueryParams`. Lists are pipe-joined for you. A
`StudyQuery` holds a reusable set:

```python
from trialmap import StudyQuery, GeoDistance

q = StudyQuery(
    query_cond="psoriasis",
    filter_geo=GeoDistance(51.5, -0.12, 50, "km"),
    fields=["NCTId", "BriefTitle", "LeadSponsorName"],
    sort=["LastUpdatePostDate:desc"],
)
for s in ct.iter_studies(q, raw=True):  # raw=True yields the JSON dicts
    ...
```

**Typed models** (`trialmap.models`) cover identification, status and dates, lead sponsor and
collaborators (with agency class), conditions, keywords, design, phases, enrollment,
interventions (with `other_names`) and MeSH terms. Every model keeps `.raw`. The raw JSON is
typed too, with TypedDicts generated from the spec (`StudyDict`, …). Enum fields hold the API
string. `trialmap.enums` has every API enum, and its members compare equal to those strings.

**DataFrames** need the `[pandas]` extra. Without pandas, `study_rows()` returns the same rows as
dicts:

```python
from trialmap import to_frame

df = to_frame(studies)  # one row per study, lists joined with "|"
# one row per intervention, other_names kept with it
df = to_frame(studies, explode="interventions")
df = to_frame(studies, explode="sponsors")  # one row per sponsor with class + role
```

**Reliability:**
- GET requests retry on 429/5xx and network errors, with exponential backoff and jitter.
  `Retry-After` is honoured.
- Requests are rate limited (2/s by default; `rate_limit=` changes it).
- Every request has a timeout.
- The User-Agent is configurable (see [User-Agent](#user-agent)).

## Quick start: drug codes → assets

```python
from trialmap.assets import AssetResolver

with AssetResolver() as r:  # ChEMBL exact synonym → PubChem; on-disk cache
    r.resolve("NSC 740").asset_name  # 'methotrexate' (PubChem)
    r.resolve("10-1074").asset_name  # 'zinlirvimab'  (ChEMBL, Antibody, max phase 2)
    m = r.resolve("VRC-HIVMAB060-00-AB", other_names=["VRC01"])  # matched on "VRC01"
    m.resolution.source, m.resolution.source_id, m.resolution.url, m.resolution.matched_on
```

How a name is resolved:

1. **Cleaning.** The name loses dose ("100 mg", "1*10^11 vp"), regimen ("Q4W", "once
   daily"), route and formulation ("oral tablet", "prefilled syringe"), arm labels ("Dose Level
   2", "Experimental: …") and stray punctuation ("XYZ-21235,").
2. **Skipped interventions.** Placebo, vehicle, standard of care and sham are dropped, as are
   non-drug types. Only `DRUG`, `BIOLOGICAL`, `GENETIC` and `COMBINATION_PRODUCT` are resolved.
3. **Multi-product names.** Names that list several products are split (`A + B`, `A; Placebo`,
   `A, B`). A bare `/` is not split, because `ABC/3TC/DTG` is one product.
4. **Candidate order.** The intervention name is tried first, then each `otherNames` entry, then
   any text in parentheses.
5. **Resolver order.** For each candidate, each resolver is tried in turn. The first hit wins.
6. **Unresolved codes.** A code that nothing resolves stays its own asset (`needs_review=True`).

| Resolver | Good at | Notes |
|---|---|---|
| `ChemblResolver` (default) | antibodies, research codes, approved drugs | exact `molecule_synonym`/`pref_name` match, never free-text search; gives `molecule_type`, `max_phase` |
| `PubChemResolver` (default) | small molecules, peptides | prefers the `[INN]` synonym; antibodies usually miss; ≤ 5 req/s |
| `NciEvsResolver` (opt-in) | NCI Thesaurus concepts | exact `match` mode (the `contains` mode is too noisy) |
| `MappingResolver` | your internal pipeline list | dict or CSV (`name,asset`), case/punctuation-insensitive |

**Your own resolver** is anything with a `name` and a `lookup()` method:

```python
from trialmap.assets import AssetResolver, ChemblResolver, PubChemResolver, Resolution


class InternalPipeline:
    name = "internal"

    def lookup(self, name: str) -> Resolution | None:  # None = definite miss (cached)
        asset = MY_TABLE.get(name.upper())  # raise ResolverError = transient (not cached)
        return Resolution(asset, source=self.name) if asset else None


r = AssetResolver([InternalPipeline(), ChemblResolver(), PubChemResolver()])
```

**Cache.** The default is SQLite in the user cache directory
(`~/Library/Caches/trialmap/` on macOS, `~/.cache/trialmap/` on Linux).
- Hits are kept for 180 days and misses for 30, because new INNs keep being assigned.
- Transient errors are never cached.
- `AssetResolver(cache=False)` keeps the cache in memory only.
- `cache=SQLiteCache(path, hit_ttl=..., miss_ttl=...)` lets you choose the file and the
  lifetimes.

## Quick start: company pipelines

```python
from trialmap import Company, trials_for_companies, companies_for_keywords, build_pipeline
from trialmap.assets import AssetResolver

niaid = Company(
    "National Institute of Allergy and Infectious Diseases",
    aliases=("NIAID", "Vaccine Research Center"),
)
trials = trials_for_companies([niaid, "National Cancer Institute"], max_studies=200)
# one TrialSponsor per (trial, company, role); role is "lead" or "collaborator"

with AssetResolver() as resolver:
    pipeline = build_pipeline(trials, resolver)

for a in pipeline.for_company("National Cancer Institute")[:5]:
    print(a.asset, a.codes, a.n_trials, a.highest_phase, a.needs_review)
pipeline.to_frame()  # company × asset: codes, n_trials, nct_ids, phases, conditions…
pipeline.drug_rows()  # intervention name → asset, source, matched_on, synonyms

# Who runs trials in an area? Industry sponsors only, by default.
rows = companies_for_keywords('"atopic dermatitis" OR eczema', field="cond")
```

`query.spons` searches lead sponsors and collaborators, but it is a token match. So every
returned trial is filtered again, sponsor by sponsor:
- The company name or an alias must appear as whole words, ignoring case and punctuation.
  "NCI" matches "National Cancer Institute (NCI)", not "NCIC Clinical Trials Group".
- Legal forms are ignored: `"Merus N.V."` finds trials registered by "Merus B.V.", and
  `"Novo Nordisk A/S"` finds "Novo Nordisk A/S" and "Dicerna Pharmaceuticals, Inc., a Novo
  Nordisk company". Inc, LLC, Ltd, PLC, N.V., B.V., GmbH, AG, A/S, AB, S.A., S.p.A., K.K. and
  others are dropped before searching (`strip_legal_suffix`). When you give a legal form, the
  sponsor must also look like a company, so "Adela, Inc." does not match a person called Adela,
  and "Novo Nordisk A/S" does not match the Novo Nordisk Foundation.
- `Company(..., exact=True)` requires the whole sponsor name, legal form included, to match.
- Some names are shared once the legal form is gone: `"Merck & Co., Inc."` becomes "Merck",
  which also matches Merck KGaA and Merck Serono, a different company. Give the distinctive name
  first and a brand alias after it (`Merck Sharp & Dohme LLC|MSD` in a companies file), add
  subsidiaries by name if you want them (`|Acceleron Pharma|Verona Pharma`), and don't use an
  alias that shortens to the shared word. Check the `sponsor_name` column to see who matched.
- `trials_for_companies(..., fallback=True)` retries shorter names when a name finds nothing:
  `"HOOKIPA Pharma Inc."` → `"HOOKIPA"` (registered as "Hookipa Biotech GmbH"). It is off by
  default, because a short name can match unrelated sponsors; each row's `query` says which
  name found it.

Only the record sections the pipeline needs are fetched (`PIPELINE_FIELDS`), which keeps pages
small.

## Real-world evidence

`trialmap.rwe` adds what is known about a drug after (or outside) its trials, from free public
sources. No account is needed.

```python
from trialmap.rwe import RweCollector, pipeline_rwe

with RweCollector() as rwe:  # all four sources; 30-day on-disk cache
    profile = rwe.collect("methotrexate")
    profile.get("fda_approvals").metrics  # approved_us, first_approval, n_bla, boxed_warning…
    profile.get("fda_adverse_events").items  # top reported reactions with counts
    profile.to_row()  # one flat dict: fda_approvals_n_nda, pubmed_n_rwe, …

    # every company × asset row of a pipeline, with RWE columns added
    result = pipeline_rwe(pipeline, rwe)
    result.to_frame()
```

| Source | `name` | Metrics |
|---|---|---|
| `CtgovObservationalSource` | `ctgov_observational` | observational studies, patient registries, active studies, total reported enrollment, latest start |
| `FdaApprovalsSource` | `fda_approvals` | approved in the US, NDA / BLA / ANDA counts, first and latest original approval, marketed, labels, boxed warning |
| `FdaAdverseEventsSource` | `fda_adverse_events` | FAERS reports, serious, deaths, top 10 reactions |
| `PubMedSource` | `pubmed` | articles mentioning the drug, those that are observational / real-world (`RWE_FILTER`), share |
| `CtgovInterventionalSource` | `ctgov_interventional` | interventional trials of the drug: total, active, completed, stopped, counts by status, latest start, most recent trials |
| `FdaLabelSource` | `fda_label` | boxed warning on the US labels (`boxed_warning`, `no_boxed_warning` or `no_label`), labels read, body systems flagged (`BOXED_WARNING_ORGANS`) with the matching sentence |

The last two are not among the four default sources: pass them to `RweCollector([...])`.
`trialmap.repurposing` uses both.

**For one disease:** `PubMedSource(condition="chronic myeloid leukemia", condition_synonyms=("CML",))`
counts papers that mention both the drug and the disease, and `CtgovInterventionalSource(condition=...)`
counts the drug's trials in that disease. Counts for different conditions are cached separately.

```python
from trialmap.rwe import CtgovInterventionalSource, FdaLabelSource, PubMedSource, RweCollector

cml = "chronic myeloid leukemia"
sources = [CtgovInterventionalSource(condition=cml), PubMedSource(condition=cml), FdaLabelSource()]
with RweCollector(sources) as rwe:
    profile = rwe.collect("dasatinib")
    profile.get("ctgov_interventional").metrics  # n_studies, n_active, n_completed, ...
    profile.get("fda_label").metrics  # state, organs, ...
```

**How to read the numbers:**
- **FAERS counts reports, not patients or rates.** Widely used drugs collect more reports, and
  a report counts for every drug the patient took, including ones that were only concomitant.
  Treat the counts as signals to review, not risk estimates.
- **Only marketed drugs have much real-world data.** An early-phase asset usually shows zeros,
  which is a real answer, not an error.
- **Matching is by name.** Use resolved asset names (INNs): FDA and PubMed don't know research
  codes. `pipeline_rwe` skips unresolved assets for this reason (`include_unresolved=True`
  overrides it).
- **The data is mostly US-centric** (FDA).

A source that fails (network, rate limit) is listed in `profile.errors` and retried next time,
and the other sources still run. Optional free API keys raise the rate limits:
`FdaApprovalsSource(api_key=...)` for [openFDA](https://open.fda.gov/apis/authentication/) and
`PubMedSource(api_key=...)` for [NCBI](https://www.ncbi.nlm.nih.gov/books/NBK25497/).
The CLI reads them from `OPENFDA_API_KEY` and `NCBI_API_KEY`.

**Your own source** is anything with a `name` and a `fetch()` method returning an `Evidence`.
That is how licensed data (claims, EHR, registries) can be added without being shipped here:

```python
from trialmap.rwe import Evidence, RweCollector


class InHouseClaims:
    name = "claims"

    def fetch(self, drug: str) -> Evidence:
        return Evidence(self.name, drug, {"n_patients": MY_DB.count_patients(drug)})


rwe = RweCollector([InHouseClaims()])
```

## Patents and exclusivity

`trialmap.regulatory` reads the FDA's own lists of what protects a drug from competition:
the **Orange Book** (small molecules: listed patents and exclusivities) and the **Purple Book**
(biologics: exclusivities and biosimilars). Both are monthly bulk files. They are downloaded on
first use (about 2 MB), kept in the cache directory for 30 days and searched locally, so
lookups make no API calls.

```python
from trialmap.regulatory import OrangeBook, PurpleBook

p = OrangeBook.load().protection("upadacitinib")  # INN, salt form or brand ("Rinvoq")
p.substance_patent_expiry  # '2036-10-17'
p.protected_until  # '2038-03-09': the latest listed patent or exclusivity
p.active_exclusivities  # ('I-946 (2027-04-26)', ..., 'ODE-538 (2032-04-28)')
p.n_generic_applications, p.generics_marketed

b = PurpleBook.load().protection("adalimumab")
b.n_biosimilars, b.n_interchangeable, b.first_biosimilar_approval
b.reference_exclusivity_expiry  # 12 years from first licensure
```

The same data is available as an evidence source, so it can sit next to trials, pipelines and
landscapes: `RweCollector([FdaExclusivitySource(), ...])`, or `--rwe-sources ...,patents` on the
command line. It is opt-in, because it downloads the FDA files.

```console
$ trialmap patents upadacitinib dupilumab
upadacitinib  [orange_book]  RINVOQ; RINVOQ LQ  (NDA211675; NDA218347)
  protected until    2038-03-09
  patents            45 listed; substance 2036-10-17, last 2038-03-09
  exclusivity        last 2032-04-28
  active             I-946 (2027-04-26); NP (2027-04-26); ... ODE-538 (2032-04-28)
  generics           1 approved, first 2026-10-16 (none marketed)

dupilumab  [purple_book]  Dupixent  (BLA761055)
  protected until    2031-01-25
  exclusivity        last 2031-01-25
  active             12-year reference, estimated (2029-03-28); orphan (2031-01-25)
  biosimilars        0 licensed, 0 interchangeable
```

**How to read the dates:**
- **`protected_until` is an estimate, not a forecast.** It is the latest date on which anything
  listed expires. Generics can come earlier: a method-of-use patent can be avoided by leaving
  that use off the label, and patents get challenged and settled. They can come later, because
  of unlisted patents (manufacturing processes are never listed) and litigation. Neither
  litigation nor settlements are in FDA's files.
- **When generics or biosimilars are already marketed,** later dates usually protect a newer
  form (a new formulation or strength) or one indication (orphan exclusivity), not the molecule.
- **Biologic patents are not listed.** For biologics, the signals are the 12-year
  reference-product exclusivity and the biosimilar approvals. FDA fills in the 12-year date for
  only a few products; otherwise it is calculated from first licensure and flagged as estimated.
- **US only.** EU protection (SPCs, data exclusivity) is not covered.

If FDA's site refuses the download, download the files yourself
([Orange Book](https://www.fda.gov/drugs/drug-approvals-and-databases/orange-book-data-files),
[Purple Book](https://purplebooksearch.fda.gov/downloads)) and use `OrangeBook.from_file(path)`
or `PurpleBook.from_file(path)`.

### Complete Response Letters: has FDA turned a drug down, and why?

A Complete Response Letter is FDA's answer when it will not approve an NDA or BLA as submitted.
FDA has published several hundred since 2025, through openFDA. `CompleteResponseLetters` reads
the bulk file (about 1 MB, downloaded on first use and kept 30 days) and searches it locally.

```python
from trialmap.regulatory import CompleteResponseLetters

crl = CompleteResponseLetters.load()
for x in crl.for_drug("lebrikizumab"):
    x.letter_date, x.company, x.applications, x.approved_later, x.deficiency_areas
# ('2023-09-28', 'Eli Lilly and Company', ('BLA761306',), True, ('product quality',))
crl.for_application("BLA 761248")  # by NDA / BLA
crl.for_company("Eli Lilly")  # every letter to a company
```

Letters often name the drug only by brand or research code ("Kisunla (LY3002813)"), so
`for_drug` also takes `names=` and `applications=`. The evidence source `FdaCrlSource` fills
both in from the Orange and Purple Books, so approved drugs are found however the letter
names them; add research codes for drugs never approved:
`FdaCrlSource(names={"donanemab": ["LY3002813"]})`, or `--rwe-sources ...,crl`.

```console
$ trialmap crl lebrikizumab donanemab sotagliflozin
lebrikizumab: 1 letter(s)
  2023-09-28  BLA761306    Eli Lilly and Company
    approved later; areas: product quality

donanemab: 1 letter(s)
  2023-01-18  BLA761248    Eli Lilly and Company
    approved later; areas: product quality; clinical

sotagliflozin: 1 letter(s)
  2024-12-20  NDA210934    Lexicon Pharmaceuticals, Inc.
    not approved since; areas: clinical
```

**How to read them:**
- **Coverage is incomplete.** Most published letters date from 2020 on, so "no letter found"
  does not mean a drug was never rejected.
- **`deficiency_areas` comes from the letter's section headings** (product quality, facility
  inspection, clinical, clinical pharmacology, nonclinical, device / human factors, REMS). It
  shows what FDA objected to, not how serious it was: read the letter
  ([openFDA CRL table](https://open.fda.gov/crltable/)) before drawing conclusions.
- **Redacted.** Commercial and trade-secret details are blacked out, and the text comes from
  scanned PDFs, so expect OCR errors.

## Landscape: one search, one table

`landscape()` runs the search, finds the companies behind each trial, resolves the drugs and,
optionally, collects real-world evidence for the drugs with the most trials. The result has one
row per (trial, company, drug), so any count is one call away:

```python
from trialmap.assets import AssetResolver, ChemblResolver, PubChemResolver
from trialmap.landscape import landscape

with AssetResolver([ChemblResolver(), PubChemResolver()]) as resolver:
    ls = landscape('"atopic dermatitis"', by="disease", resolver=resolver, max_studies=200)

ls.summary()  # {'trials': ..., 'companies': ..., 'drugs': ..., ...}
ls.pivot("company", "phase")  # distinct trials per company and phase, largest first
ls.pivot("drug", "condition", measure="enrollment", top=10)
ls.drug_rows()  # one row per drug: trials, companies, highest phase
ls.to_csv("ad_landscape.csv")  # or ls.to_frame() with pandas
```

- `by`: `keyword` (all text), `disease` (conditions), `drug` (interventions), `company`
  (`"Name | alias"`, as in a companies file) or `target` (see below).
- `condition='"atopic dermatitis"'` narrows any search except `disease` to one condition.
- Pivot dimensions: `company`, `role`, `sponsor_class`, `drug`, `resolved`, `molecule_type`,
  `phase`, `status`, `study_type`, `start_year`, `route`, `modality_hint`, `arm_role`,
  `masking`, `healthy_volunteers`, `condition`, `country`, `target` (needs target evidence).
  `condition` and `country` split a trial across each of its conditions or site countries.
- `route` and `modality_hint` are **hints** read from the record's free text (see
  [Route and modality hints](#route-and-modality-hints)); rows also carry `official_title`,
  `acronym`, `age_groups`, `countries`, `site_count` and `primary_outcomes` (see
  [Arms, eligibility, outcomes and sites](#arms-eligibility-outcomes-and-sites)).
  Measures: `trials`, `enrollment`, `drugs`, `companies`. Counts are of *distinct* trials, drugs
  or companies.
- Keyword, disease and drug searches keep industry sponsors by default; pass
  `sponsor_classes=None` to include universities, NIH and hospitals.
- Pass `collector=RweCollector()` to add evidence columns for the top `rwe_top` resolved drugs,
  or call `ls.add_evidence(collector, top=None)` afterwards: cheap sources (patents, targets)
  can then cover every drug while slow ones cover a few.
- Without a `resolver`, no lookups are made and drugs keep their registered names. Resolving is
  the slow part on a first run (each new name is looked up in ChEMBL and PubChem), so several
  drugs are looked up at once (`AssetResolver(workers=8)`, CLI `--workers`); results are cached,
  so repeat runs are fast.

### Targets: search by mechanism, pivot by target

`trialmap.targets` adds drug targets and mechanisms of action from the
[Open Targets Platform](https://platform.opentargets.org/), in both directions:

```python
from trialmap.targets import OpenTargetsClient

with OpenTargetsClient() as ot:
    ot.drug("dupilumab").target_symbols  # ('IL4R',)
    il13 = ot.find_target("IL-13")  # symbol, name or Ensembl ID
    [d.name for d in ot.target_drugs(il13)]  # ['LEBRIKIZUMAB', 'TRALOKINUMAB', 'CENDAKIMAB', ...]
```

From a disease, the same client finds its targets and drugs (this is what
[drug repurposing](#drug-repurposing-hypotheses-from-a-disease) is built on):

```python
with OpenTargetsClient() as ot:
    ot.data_release()  # '26.09': keep it with your results, scores change between releases
    cml = ot.resolve_disease("chronic myeloid leukemia")  # or an ID: "MONDO_0011996"
    ot.find_disease("CML", size=3)  # search hits, best first; resolve_disease("CML") raises
    [(a.target.symbol, round(a.score, 2)) for a in ot.disease_targets(cml, size=3)]
    # [('ABL1', 0.84), ('BCR', 0.83), ('KIT', 0.71)]
    drugs = ot.disease_drugs(cml)  # every drug linked to the disease, furthest stage first
    ot.drug_indications(["CHEMBL941"])  # imatinib → every disease it has been taken to
```

- A name must match a disease exactly: `resolve_disease("CML")` raises `AmbiguousDiseaseError`
  with the ranked hits in `.hits`, and an unknown ID raises `DiseaseNotFoundError`.
- A salt form knows its parent molecule: `ASCIMINIB HYDROCHLORIDE` has `parent_name`
  `ASCIMINIB`, and `display_name` and `merge_key` let you count the two as one drug.

Search trials by target, optionally for one disease, and pivot by target:

```python
ls = landscape("IL13", by="target", condition='"atopic dermatitis"', resolver=resolver)
with RweCollector([MechanismSource()], cache=False) as targets:
    ls = ls.add_evidence(targets, include_unresolved=True)  # a few batched requests
ls.pivot("target", "phase")
```

```console
$ trialmap target JAK1  # every drug and candidate acting on JAK1
$ trialmap landscape IL13 --by target --condition '"atopic dermatitis"' --pivot target,phase
target IL13 (interleukin 13): 7 drugs known: lebrikizumab, tralokinumab, cendakimab, ...
target            PHASE1  PHASE2  PHASE3  PHASE4  (not given)  total
----------------  ------  ------  ------  ------  -----------  -----
IL13                   1       7      29       4            2     43
(no target data)       0       3       4       0            0      7
```

- A target search finds every drug Open Targets lists for the target and searches trial
  interventions for their names, synonyms and research codes (`CC-93538` for cendakimab).
  The trials also list the other drugs given in them (comparators, background therapy), so
  pivot by `target` to tell them apart.
- Names are matched exactly, never guessed: "insulin" matches eight insulins, so it gets no
  targets. Very new drugs often have no recorded mechanism yet (`n_targets=0`).
- `MechanismSource` (`mechanism` in `--rwe-sources`) adds `mechanism_targets`,
  `mechanism_description`, `mechanism_action_types`... as evidence columns; `--targets` on
  `trialmap landscape` adds them for every drug.

### Loss of exclusivity: who loses protection, and who is ready to replace them

Add patent evidence to a landscape and ask which approved drugs lose US protection in the next
few years, next to the drugs in phase 3 for the same search that are not approved yet:

```python
from trialmap.rwe import FdaExclusivitySource, RweCollector

with RweCollector([FdaExclusivitySource()], cache=False) as patents:
    ls = ls.add_evidence(patents, include_unresolved=True)  # every drug; lookups are local

report = ls.loe_report(within_years=3)  # or trialmap.loe.loe_report(ls, 3)
report.expiring  # approved drugs whose core protection ends in the window
report.challengers  # phase 3 (active or completed), not in the Orange or Purple Book
report.to_csv("ad")  # ad_loe_drugs.csv, ad_loe_challengers.csv
```

```console
$ trialmap landscape '"atopic dermatitis"' --by disease --loe-within 3 --out ad
Losing protection by 2029-12-04 (core patent / 12-year)
drug         brands                       date        years  trials  companies
-----------  ---------------------------  ----------  -----  ------  --------------------------------
ruxolitinib  JAKAFI; JAKAFI XR; OPZELURA  2028-12-12    2.0       1  Incyte Corporation
dupilumab    Dupixent                     2029-03-28    2.3       2  Regeneron Pharmaceuticals|Sanofi

Phase 3 challengers, not approved in the US (4)
drug         phase3 trials  statuses              latest start  companies
-----------  -------------  --------------------  ------------  ----------------------------------------
stapokibart              1  COMPLETED 1                   2022  Keymed Biosciences Co.Ltd
TLL-018                  1  NOT_YET_RECRUITING 1          2026  Hangzhou Highlightll Pharmaceutical Co.,
...
```

- Approved drugs are grouped as `expiring`, `already_open` (generics or biosimilars approved,
  or the date has passed), `protected` or `no_date`.
- `basis="core"` (default) uses the drug-substance patent, or a biologic's 12-year exclusivity:
  when generics or biosimilars are usually expected. `basis="protected_until"` uses the latest
  listed protection of any kind, a later and more cautious date.
- A challenger is a drug in phase 3 for *this search*. The same disease is not the same
  mechanism, and a name that could not be resolved (a code, or a garbled name) is listed as
  given.
- With target evidence (`--targets`, or `MechanismSource`), every drug gets its `targets` and
  every challenger `same_target_as`: the approved drugs it shares a target with, those losing
  protection first. `same_target_only=True` (`--same-target-only`) keeps only challengers
  that share a target with a drug losing protection.
- The Landscape page of the demo app has the same report as a **Loss of exclusivity** tab.

## Drug repurposing: hypotheses from a disease

> **What this is.** A list of hypotheses for experts to review: existing drugs that act on the
> proteins a disease depends on, but are not developed for it. It is **not** evidence that a drug
> works for the disease, and it is not medical, legal or investment advice.

`trialmap.repurposing` starts from a disease and uses [Open Targets](https://platform.opentargets.org/)
to find its **targets** (the proteins that matter in the disease, ranked by evidence), then the
**drugs** that act on those targets. It splits those drugs into the ones already approved for the
disease, the ones already in development for it, and the rest: the **candidates**.

```python
from trialmap.repurposing import repurpose

report = repurpose("chronic myeloid leukemia", targets=10)  # or an ID: "MONDO_0011996"
[a.target.symbol for a in report.targets[:3]]  # ['ABL1', 'BCR', 'KIT']
[d.drug for d in report.approved][:3]  # ['ASCIMINIB', 'BOSUTINIB', 'BUSULFAN']
for c in report.candidates[:3]:
    print(c.drug, c.max_stage, c.lanes_agreeing, [t.target.symbol for t in c.targets])
report.candidate_rows()  # flat rows for a CSV or a data frame; report.to_dict() for JSON
```

How it works, in order:

1. **Disease.** An ontology ID (`MONDO_0011996`), a `Disease` object, or an *exact* disease name.
   A name that is not an exact match (`"CML"`) raises `AmbiguousDiseaseError`, which carries the
   ranked hits in `.hits` so an application can show a picker. The first search hit is never
   taken on trust.
2. **Targets.** The top `targets` by Open Targets' association score (a ranking of evidence, not a
   probability).
3. **Drugs.** Every drug acting on those targets, with salt forms merged into their parent
   molecule (`IMATINIB MESYLATE` into `IMATINIB`; the parent's name is shown and the salt names
   are kept in `salts`).
4. **Filters.** `actions="inhibiting"` keeps drugs that lower a target's activity (inhibitors,
   antagonists, blockers, degraders...), checked for each drug and target pair, so an agonist such
   as becaplermin never shows up as a CML candidate. Use `"any"` or your own set of action
   types. `min_stage` drops drugs that never got that far (and drugs with an unknown stage).
5. **Lanes.** Each candidate gets three lines of support, each with a count behind it:

| Lane | Agrees when (defaults) | Comes with |
|---|---|---|
| target | one of its targets is in the disease's top list, the drug's action on it is allowed, and at least 2 *non-clinical* kinds of evidence (genetics, somatic mutation, literature, animal models...) score 0.5 or more | the target and those kinds of evidence |
| trial | at least 1 interventional ClinicalTrials.gov study of the drug in the disease | counts by status, NCT IDs |
| literature | at least 3 PubMed papers with both drug and disease in the title or abstract | the count and the PubMed query |

   Thresholds are parameters (`LaneThresholds`). A lane that was not looked up or failed is
   reported as such (`status` is `failed` or `not_looked_up`, `value` is `None`), which is
   different from a lookup that found nothing (`not_supported`, `value` 0).
6. **Context.** Boxed-warning body systems from US labels (`FdaLabelSource`), whether a generic
   is marketed and when protection ends (`FdaExclusivitySource`), and the other diseases the
   drug is used for.

The cheap Open Targets fields (target lane, stage, other indications) are computed for every
candidate. The lookups on ClinicalTrials.gov, PubMed and openFDA run for the first
`max_candidates` (default 50), in report order (furthest stage, then number of supported targets,
then name); `report.not_enriched` says how many were skipped. Lookups run on a few threads
(`workers`), each source within its own rate limit, and `progress(step, done, total)` lets an
application show a stepper (`PROGRESS_STEPS` lists the steps).

Read the result for what it is:

- **The lanes are not independent.** Trials produce papers, and Open Targets' indications come
  from trials. `lanes_agreeing` is a count for sorting and reading, not a score, and there is no
  single ranking.
- **Inhibition is an assumption.** The default filter treats lowering a target's activity as the
  right direction. For loss-of-function diseases that is wrong: the right drug *restores* activity.
- **A trial is a registration, and a paper mention is a mention.** Neither says the drug worked.
- **No boxed-warning flag is not a safety claim.** The flags are a keyword match on label text
  (`BOXED_WARNING_ORGANS`, a plain constant you can read and replace); each shows the phrase, its
  sentence and the label it came from. A drug with no US label shows `no_label`, not "safe".
- **Names are matched exactly** and the result is deterministic: no model scores or guesses
  anything. The same data gives the same report. Keep `report.data_dates` (the Open Targets
  release and the source dates) with your outputs.

Open Targets data is CC0, and its mechanisms come from ChEMBL (CC BY-SA 3.0): attribute ChEMBL
and the release when you publish results. openFDA data is public domain but unvalidated. See
[Data sources and terms](#data-sources-and-terms).

## Command line

```console
$ trialmap trials --companies "National Cancer Institute" "Mayo Clinic" --out nci
$ trialmap trials --companies-file companies.txt --format json
$ trialmap trials --keywords '"Atopic Dermatitis" OR Eczema' --field cond --max-studies 500
$ trialmap resolve "NSC 740" 10-1074 triapine
NSC 740         -> methotrexate [pubchem CID126941]
10-1074         -> zinlirvimab  [chembl CHEMBL4297679; Antibody, max phase 2]
triapine        -> triapine     [chembl CHEMBL231616; Small molecule, max phase 3]
$ trialmap landscape '"atopic dermatitis"' --by disease --pivot company,phase --top 10
$ trialmap landscape "Novartis | Novartis Pharmaceuticals" --by company --rwe --out novartis
$ trialmap landscape '"atopic dermatitis"' --by disease --loe-within 3 --out ad
$ trialmap rwe methotrexate bevacizumab --rwe-sources fda,faers
$ trialmap patents upadacitinib adalimumab
$ trialmap crl lebrikizumab donanemab:LY3002813 --company "Eli Lilly"
$ trialmap trials --companies "HOOKIPA Pharma Inc." --fallback-names
$ trialmap target JAK1
$ trialmap landscape IL13 --by target --condition '"atopic dermatitis"' --pivot target,phase
$ trialmap trials --companies "National Cancer Institute" --max-studies 200 --rwe --out nci
$ trialmap cache info
```

`trials` writes three files:
- `<out>_trials.csv`: one row per (trial, company, role), with the official title, acronym,
  each intervention's description and arm role, `routes` and `modality_hints`, masking,
  eligibility, primary outcomes, countries and site count (see below).
- `<out>_drugs.csv`: intervention → asset.
- `<out>_assets.csv`: the company × asset pipeline.

With `--rwe` it also writes `<out>_rwe.csv`: each resolved asset row with its real-world
evidence columns. `--rwe-sources` picks the sources (`ctgov,fda,faers,pubmed`, and the opt-in
`patents`, `crl` and `mechanism`). `--fallback-names` retries shorter forms of company names
that find nothing.

### Route and modality hints

ClinicalTrials.gov has no field for how a drug is given or what kind of drug it is, but
registrants often say so in the official title or the intervention description ("a T-cell
Redirecting Bispecific Antibody", "Administered intravenous (IV)"). `trialmap.hints` looks for
those phrases with two plain keyword maps you can read and replace, `ROUTE_PATTERNS` (intravenous,
subcutaneous, oral, intramuscular, inhaled, intratumoral, intrathecal, topical) and
`MODALITY_PATTERNS` (T-cell engager, antibody-drug conjugate, CAR-T, cell therapy, radioligand,
bispecific, antibody, vaccine, oligonucleotide, gene therapy, degrader).

- **They are hints, not facts.** An empty value means no phrase matched, not that there is no
  route or modality. For a drug that resolves, prefer `molecule_type` and `--targets`.
- **They help most with research codes** that no database knows yet: in a landscape row, a drug
  takes its hints from its own intervention text, and an unresolved code with none falls back to
  the trial titles. So in a T-cell engager trial given with ruxolitinib, only the code is tagged.
- **Routes come only from the drug interventions' own text**, never from titles: titles describe
  the disease, and "stage IIIB/IV" or "oral squamous cell carcinoma" are not routes.
- `trials` lists every hint for the trial (`T-cell engager|bispecific|antibody`); a landscape row
  keeps the most specific one, so it can be a pivot key.

```console
$ trialmap landscape 'JNJ-88549968 OR INCA035784 OR DMR-001' --by drug --all-sponsors \
    --pivot modality_hint,phase
```

### Arms, eligibility, outcomes and sites

These come from fields of the record itself, so unlike the hints they are what the registrant
entered:

- **`arm_role`** (per drug): `experimental` if the drug is in an arm that tests it, alone or
  combined; `comparator` if it is only in active, placebo or sham comparator arms; empty when the
  record does not link the drug to its arms. A backbone drug given in the experimental arm
  (ruxolitinib with a new MPN drug) is `experimental` too, and some sponsors mark a
  best-available-therapy arm as experimental, so read it as what the record says.
- **`masking`** (`NONE`, `SINGLE` ... `QUADRUPLE`) and `intervention_model` (`PARALLEL`,
  `CROSSOVER`, `SEQUENTIAL` ...).
- **Eligibility**: `healthy_volunteers`, `sex`, `minimum_age`, `maximum_age` and `age_groups`
  (`CHILD`, `ADULT`, `OLDER_ADULT`). `--pivot healthy_volunteers` separates early studies in
  healthy people from trials in patients.
- **`primary_outcomes`**: what each trial measures first (response rate, survival, dose-limiting
  toxicities ...).
- **`countries`** and **`site_count`**: `--pivot country,phase` shows where a field is running.

Only these short fields are requested, not the eligibility criteria text, outcome descriptions
or site addresses, so a page of results grows by about a fifth.

```console
$ trialmap landscape 'INCA033989 OR INCA035784 OR JNJ-88549968 OR DMR-001' --by drug \
    --all-sponsors --pivot healthy_volunteers,phase
```

`landscape` writes `<out>_landscape.csv` (one row per trial, company and drug, plus evidence
columns with `--rwe`), `<out>_drugs.csv` and `<out>_trials.csv`. With `--pivot ROWS[,COLUMNS]`
it also prints the pivot table and writes `<out>_pivot.csv`; `--measure` and `--top` shape it.
`--patents` adds US patent and exclusivity columns for every drug; `--loe-within YEARS` also
prints the loss-of-exclusivity report and writes `<out>_loe_drugs.csv` and
`<out>_loe_challengers.csv` (`--loe-basis core|protected_until`). `--targets` adds drug targets
(on by default for `--by target`), which the report then uses for `same_target_as`
(`--same-target-only`). `--condition` narrows the search to one disease.

`patents DRUG...` prints US protection per drug (`--json` for every patent), `crl DRUG...`
lists FDA Complete Response Letters per drug (research codes after a colon:
`donanemab:LY3002813`; `--company NAME` for every letter to a company), and `target QUERY` lists
every drug and clinical candidate acting on a target.

A companies file has one company per line, with aliases after `|`:

```text
National Institute of Allergy and Infectious Diseases | NIAID | Vaccine Research Center
National Cancer Institute | NCI
Mayo Clinic
```

Other options: `--mapping internal.csv` (your own name→asset table, tried first), `--no-resolve`,
`--no-cache`, `--user-agent`, `-v`.

## User-Agent

Every HTTP request carries a `User-Agent` header that names the calling program. trialmap sends
this by default, with no personal information:

```text
trialmap/0.1.0 (+https://pypi.org/project/trialmap/) httpx/0.28.1
```

Setting it is **optional**. If you run large or scheduled jobs, it helps to name your tool, so
the API operators (NLM, EMBL-EBI, NCBI) can tell your traffic apart. You may add a contact, but
you don't have to. If you do, prefer a team address to a personal one, because it is sent with
every request.

```python
from trialmap import CTGovClient
from trialmap.assets import AssetResolver

CTGovClient(user_agent="pipeline-scan/1.0")  # ClinicalTrials.gov requests
AssetResolver(user_agent="pipeline-scan/1.0")  # ChEMBL / PubChem lookups
```

```console
$ trialmap --user-agent "pipeline-scan/1.0" trials --companies "Mayo Clinic"
```

## Data sources and terms

trialmap ships **no third-party data**. It queries public APIs at run time, and each result
records its `source`, `source_id` and `url` so you can attribute it. Your use of the data is
governed by each provider's terms:

| Source | Used for | Terms |
|---|---|---|
| [ClinicalTrials.gov](https://clinicaltrials.gov/about-site/terms-conditions) (U.S. NLM) | trial records | See the ClinicalTrials.gov terms and conditions. Records change over time, so keep the retrieval date (`CTGovClient.version()["dataTimestamp"]`) with your outputs, and don't imply NLM endorsement. |
| [ChEMBL](https://chembl.gitbook.io/chembl-interface-documentation/about) (EMBL-EBI) | antibody/code → name | **CC BY-SA 3.0.** Attribute ChEMBL. Commercial use is allowed. Data derived from it that you *redistribute* must be shared under the same licence: that includes trialmap's resolver cache and exports with ChEMBL names, if you share them. ChEMBL's computed compound properties come from commercial software and carry its terms (trialmap does not read them). |
| [PubChem](https://pubchem.ncbi.nlm.nih.gov/docs/programmatic-access) (NCBI) | small-molecule/peptide synonyms | NCBI usage policy: keep to ≤ 5 requests/second (the default here). Individual depositors' records may carry their own terms. |
| [NCI Thesaurus / EVS](https://evs.nci.nih.gov/) (NCI) | optional resolver | NCIt is published under CC BY 4.0. Attribute NCI. |
| [openFDA](https://open.fda.gov/terms/) (U.S. FDA) | approvals, labels and boxed warnings, FAERS adverse events | Public domain (see the [openFDA licence](https://open.fda.gov/license/)). The data is unvalidated: don't use it for medical decisions, and don't imply FDA endorsement. ≤ 240 requests/minute without a key. |
| [Orange Book](https://www.fda.gov/drugs/drug-approvals-and-databases/approved-drug-products-therapeutic-equivalence-evaluations-orange-book) and [Purple Book](https://purplebooksearch.fda.gov/) (U.S. FDA) | patents, exclusivities, generics, biosimilars | Public domain. Monthly bulk files, downloaded on first use and kept 30 days. Listed patents only; don't use the dates as legal advice. |
| [Complete Response Letters](https://open.fda.gov/apis/transparency/completeresponseletters/) (U.S. FDA, via openFDA) | rejected applications, and why | Public domain ([openFDA licence](https://open.fda.gov/license/)). Bulk file, downloaded on first use and kept 30 days. Redacted by FDA; mostly 2020 on. |
| [Open Targets Platform](https://platform-docs.opentargets.org/licence) (EMBL-EBI and partners) | drug targets and mechanisms | Open Targets' own data is CC0, but each source it integrates keeps its own licence (listed on the licence page). The mechanisms trialmap reads come from ChEMBL: attribute ChEMBL (CC BY-SA 3.0) when you publish them. |
| [PubMed / E-utilities](https://www.ncbi.nlm.nih.gov/books/NBK25497/) (NCBI) | RWE publication counts | NCBI usage policy: ≤ 3 requests/second without a key (10 with one). Only counts and PMIDs are read; article text belongs to its publishers. |

**DrugBank** is not used, and must not be bundled with this package: its licence forbids
redistribution. If you have a DrugBank licence, wrap your own copy in a custom resolver.

**CMS Medicare Part D** (prescribing and spending) is public data, but data.cms.gov refuses
automated clients, so it is not a built-in source.

## Demo app

A six-page Streamlit app ships in [`app/demo/`](https://github.com/robertkalapurackal/trialmap/tree/main/app/demo). It runs the SDK live against the public APIs — no installation, no Python required from the researcher's side.

```bash
# With Docker:
docker compose -f app/demo/docker-compose.yml up --build
# Without Docker, from a clone:
pip install -e ".[pandas]" -r app/demo/requirements.txt
cd app/demo && streamlit run app.py
# Then open http://localhost:8501
```

Pages: **Search Trials** · **Resolve Drugs** · **Company Pipeline** · **Real-World Evidence** · **Landscape** · **Patents & Exclusivity**

The Landscape page searches by disease, keyword, drug, company or target, with optional US
patents and drug targets, and has a **Loss of exclusivity** tab. The demo app is not part of
the PyPI package.

## Development

See [CONTRIBUTING.md](https://github.com/robertkalapurackal/trialmap/blob/main/CONTRIBUTING.md). In short:

```console
$ uv sync
$ uv run pytest                    # offline: recorded HTTP cassettes, network blocked
$ uv run pytest -m live --live     # opt-in: real APIs
$ uv run ruff check . && uv run mypy
```

## Licence

Apache-2.0. See [LICENSE](https://github.com/robertkalapurackal/trialmap/blob/main/LICENSE) and [NOTICE](https://github.com/robertkalapurackal/trialmap/blob/main/NOTICE).
