# SPDX-License-Identifier: Apache-2.0
"""Command-line interface: ``trialmap trials | landscape | resolve | rwe | patents | target |
cache``.

Writes CSV or JSON with the standard library only (pandas is not needed).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .assets import (
    DEFAULT_WORKERS,
    AssetResolver,
    ChemblResolver,
    MappingResolver,
    NciEvsResolver,
    PubChemResolver,
    Resolver,
    SQLiteCache,
    default_cache_path,
)
from .client import CTGovClient
from .companies import Company, companies_for_keywords, trials_for_companies
from .exceptions import TrialmapError
from .landscape import DIMENSIONS, MEASURES, SEARCH_BY, landscape
from .loe import LoeReport
from .pipeline import build_pipeline
from .regulatory import CRL_PAGE, CompleteResponseLetters, OrangeBook, PurpleBook, default_data_dir
from .rwe import (
    CtgovObservationalSource,
    EvidenceSource,
    FdaAdverseEventsSource,
    FdaApprovalsSource,
    FdaCrlSource,
    FdaExclusivitySource,
    MechanismSource,
    PubMedSource,
    RweCollector,
    SQLiteEvidenceCache,
    default_rwe_cache_path,
    pipeline_rwe,
)
from .targets import OpenTargetsClient

log = logging.getLogger("trialmap")

RESOLVERS = {
    "chembl": ChemblResolver,
    "pubchem": PubChemResolver,
    "nci": NciEvsResolver,
}

EPILOG = """\
examples:
  trialmap trials --companies "National Cancer Institute" "Mayo Clinic" --out nci
  trialmap trials --companies-file companies.txt --format json
  trialmap trials --keywords '"Atopic Dermatitis" OR Eczema' --field cond --max-studies 500
  trialmap landscape '"atopic dermatitis"' --by disease --pivot company,phase
  trialmap landscape "Novartis | Novartis Pharmaceuticals" --by company --rwe --out novartis
  trialmap landscape '"atopic dermatitis"' --by disease --loe-within 3 --out ad
  trialmap landscape IL13 --by target --condition '"atopic dermatitis"' --pivot drug,phase
  trialmap target JAK1
  trialmap resolve "NSC 740" 10-1074 triapine
  trialmap rwe methotrexate bevacizumab
  trialmap rwe upadacitinib dupilumab --rwe-sources fda,patents
  trialmap patents upadacitinib adalimumab
  trialmap crl lebrikizumab donanemab:LY3002813 --company "Eli Lilly"
  trialmap trials --companies "National Cancer Institute" --max-studies 200 --rwe --out nci
  trialmap cache info

API keys (optional, raise rate limits): OPENFDA_API_KEY, NCBI_API_KEY environment variables.

companies file: one company per line; aliases after "|", e.g.
  NIAID | National Institute of Allergy and Infectious Diseases | Vaccine Research Center
"""


# ---------------------------------------------------------------- output


def write_rows(rows: list[dict[str, Any]], path: Path, fmt: str) -> None:
    if fmt == "json":
        path.write_text(json.dumps(rows, indent=2, ensure_ascii=False, default=str) + "\n")
        return
    fieldnames: dict[str, None] = {}
    for r in rows:
        fieldnames.update(dict.fromkeys(r))
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames))
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------- resolver setup


def make_resolver(args: argparse.Namespace) -> AssetResolver:
    chain: list[Resolver] = []
    if args.mapping:
        chain.append(MappingResolver.from_csv(args.mapping))
    for name in (n.strip() for n in args.resolvers.split(",")):
        if name not in RESOLVERS:
            raise SystemExit(f"unknown resolver {name!r}; choose from {', '.join(RESOLVERS)}")
        chain.append(RESOLVERS[name](user_agent=args.user_agent))
    return AssetResolver(
        chain, cache=not args.no_cache, user_agent=args.user_agent, workers=args.workers
    )


def _add_resolver_options(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("drug resolution")
    g.add_argument(
        "--resolvers",
        default="chembl,pubchem",
        help="comma-separated chain, tried in order (chembl, pubchem, nci). Default: %(default)s",
    )
    g.add_argument(
        "--mapping",
        metavar="CSV",
        help="your own name→asset table (columns: name, asset), tried first",
    )
    g.add_argument("--no-cache", action="store_true", help="don't use the on-disk lookup cache")
    g.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        metavar="N",
        help="drugs looked up at the same time (default: %(default)s; 1 = one at a time)",
    )


RWE_SOURCES = {
    "ctgov": CtgovObservationalSource,
    "fda": FdaApprovalsSource,
    "faers": FdaAdverseEventsSource,
    "pubmed": PubMedSource,
    "patents": FdaExclusivitySource,
    "crl": FdaCrlSource,
    "mechanism": MechanismSource,
}
DEFAULT_RWE_SOURCES = "ctgov,fda,faers,pubmed"  # patents is opt-in: it downloads FDA files


def make_collector(args: argparse.Namespace) -> RweCollector:
    sources: list[EvidenceSource] = []
    for name in (n.strip() for n in args.rwe_sources.split(",")):
        if name == "ctgov":
            sources.append(CtgovObservationalSource(user_agent=args.user_agent))
        elif name in ("fda", "faers"):
            key = os.environ.get("OPENFDA_API_KEY") or None
            sources.append(RWE_SOURCES[name](user_agent=args.user_agent, api_key=key))
        elif name == "pubmed":
            key = os.environ.get("NCBI_API_KEY") or None
            sources.append(PubMedSource(user_agent=args.user_agent, api_key=key))
        elif name == "patents":
            sources.append(FdaExclusivitySource(user_agent=args.user_agent))
        elif name == "crl":
            sources.append(FdaCrlSource(user_agent=args.user_agent))
        elif name == "mechanism":
            sources.append(MechanismSource(user_agent=args.user_agent))
        else:
            raise SystemExit(f"unknown RWE source {name!r}; choose from {', '.join(RWE_SOURCES)}")
    return RweCollector(sources, cache=not args.no_cache)


def _add_rwe_options(p: argparse.ArgumentParser, *, with_no_cache: bool) -> None:
    g = p.add_argument_group("real-world evidence")
    g.add_argument(
        "--rwe-sources",
        default=DEFAULT_RWE_SOURCES,
        help="comma-separated (ctgov, fda, faers, pubmed, patents, mechanism). "
        "Default: %(default)s",
    )
    if with_no_cache:
        g.add_argument("--no-cache", action="store_true", help="don't use the on-disk cache")


# ---------------------------------------------------------------- commands


def cmd_trials(args: argparse.Namespace) -> int:
    if args.rwe and args.no_resolve:
        raise SystemExit("--rwe needs drug names: drop --no-resolve")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with CTGovClient(user_agent=args.user_agent) as ct:
        if args.keywords:
            rows = companies_for_keywords(
                args.keywords,
                field=args.field,
                client=ct,
                max_studies=args.max_studies,
                sponsor_classes=None if args.all_sponsors else ("INDUSTRY",),
            )
        else:
            lines = list(args.companies or [])
            if args.companies_file:
                text = Path(args.companies_file).read_text(encoding="utf-8")
                lines += [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
            companies = [Company.parse(line) for line in lines]
            rows = trials_for_companies(
                companies, client=ct, max_studies=args.max_studies, fallback=args.fallback_names
            )

    if not rows:
        print("No matching trials.", file=sys.stderr)
        return 1

    ext = args.format
    trials_path = Path(f"{out}_trials.{ext}")
    write_rows([r.to_row() for r in rows], trials_path, ext)
    n_trials = len({r.nct_id for r in rows})
    n_companies = len({r.company for r in rows})
    print(f"{n_trials} trials, {n_companies} companies -> {trials_path}", file=sys.stderr)

    if args.no_resolve:
        pipeline = build_pipeline(rows)
    else:
        with make_resolver(args) as resolver:
            pipeline = build_pipeline(rows, resolver)

    drugs_path = Path(f"{out}_drugs.{ext}")
    assets_path = Path(f"{out}_assets.{ext}")
    write_rows(pipeline.drug_rows(), drugs_path, ext)
    write_rows(pipeline.asset_rows(), assets_path, ext)
    n_resolved = sum(d.resolved for d in pipeline.drugs)
    print(
        f"{len(pipeline.drugs)} drug names ({n_resolved} resolved) -> {drugs_path}\n"
        f"{len(pipeline.assets)} company x asset rows -> {assets_path}",
        file=sys.stderr,
    )
    if args.rwe:
        with make_collector(args) as collector:
            result = pipeline_rwe(pipeline, collector)
        rwe_path = Path(f"{out}_rwe.{ext}")
        write_rows(list(result.rows), rwe_path, ext)
        failed = sum(bool(p.errors) for p in result.profiles)
        note = f" ({failed} with source errors)" if failed else ""
        print(f"{len(result.profiles)} assets with RWE{note} -> {rwe_path}", file=sys.stderr)
    return 0


def print_table(rows: list[dict[str, Any]], file: Any = None) -> None:
    """Aligned plain-text table (for --pivot)."""
    if not rows:
        return
    cols = list(rows[0])
    cells = [[str(c) for c in cols]] + [
        ["" if r.get(c) is None else str(r[c]) for c in cols] for r in rows
    ]
    widths = [max(len(row[i]) for row in cells) for i in range(len(cols))]
    for n, row in enumerate(cells):
        line = "  ".join(
            v.ljust(widths[i]) if i == 0 else v.rjust(widths[i]) for i, v in enumerate(row)
        )
        print(line.rstrip(), file=file or sys.stdout)
        if n == 0:
            print("  ".join("-" * w for w in widths), file=file or sys.stdout)


def cmd_landscape(args: argparse.Namespace) -> int:
    if args.rwe and args.no_resolve:
        raise SystemExit("--rwe needs drug names: drop --no-resolve")
    patents = args.patents or args.loe_within is not None
    with_targets = args.targets or args.by == "target"
    if patents and args.no_resolve:
        raise SystemExit("--patents and --loe-within need drug names: drop --no-resolve")
    pivot_dims: list[str] = []
    if args.pivot:
        pivot_dims = [d.strip() for d in args.pivot.split(",") if d.strip()]
        bad = [d for d in pivot_dims if d not in DIMENSIONS]
        if bad or not 1 <= len(pivot_dims) <= 2:
            raise SystemExit(f"--pivot takes ROWS or ROWS,COLUMNS from: {', '.join(DIMENSIONS)}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    with CTGovClient(user_agent=args.user_agent) as ct:
        resolver = None if args.no_resolve else make_resolver(args)
        collector = make_collector(args) if args.rwe else None
        try:
            result = landscape(
                args.query,
                by=args.by,
                client=ct,
                resolver=resolver,
                collector=collector,
                rwe_top=args.rwe_top,
                max_studies=args.max_studies,
                sponsor_classes=None if args.all_sponsors else ("INDUSTRY",),
                condition=args.condition,
            )
        except ValueError as exc:  # e.g. a target Open Targets doesn't know
            raise SystemExit(f"error: {exc}") from exc
        finally:
            if resolver is not None:
                resolver.close()
            if collector is not None:
                collector.close()

    if result.target is not None:
        names = ", ".join(d.name.lower() for d in result.target_drugs[:10])
        more = "..." if len(result.target_drugs) > 10 else ""
        t = result.target
        known = f"{len(result.target_drugs)} drugs known: {names}{more}"
        print(f"target {t.symbol} ({t.name}): {known}", file=sys.stderr)
    if not result.rows:
        print("No matching trials.", file=sys.stderr)
        return 1
    if with_targets:
        with RweCollector([MechanismSource(user_agent=args.user_agent)], cache=False) as tc:
            result = result.add_evidence(tc, include_unresolved=True)
    if patents:
        # Patent lookups are local (after a one-off download), so every drug gets them, even
        # unresolved names: a brand ("SINGULAIR") still matches the Orange Book.
        source = FdaExclusivitySource(user_agent=args.user_agent)
        with RweCollector([source], cache=False) as patent_collector:
            result = result.add_evidence(patent_collector, include_unresolved=True)

    ext = args.format
    paths = {
        "landscape": Path(f"{out}_landscape.{ext}"),
        "drugs": Path(f"{out}_drugs.{ext}"),
        "trials": Path(f"{out}_trials.{ext}"),
    }
    write_rows(result.to_rows(), paths["landscape"], ext)
    write_rows(result.drug_rows(), paths["drugs"], ext)
    write_rows(result.trial_rows(), paths["trials"], ext)

    summary = result.summary()
    print(
        "  ".join(f"{k.replace('_', ' ')}: {v}" for k, v in summary.items()),
        file=sys.stderr,
    )
    for name, path in paths.items():
        print(f"{name} -> {path}", file=sys.stderr)

    if pivot_dims:
        table = result.pivot(
            pivot_dims[0],
            pivot_dims[1] if len(pivot_dims) > 1 else None,
            measure=args.measure,
            top=args.top,
        )
        pivot_path = Path(f"{out}_pivot.{ext}")
        write_rows(table, pivot_path, ext)
        print(f"pivot -> {pivot_path}\n", file=sys.stderr)
        print_table(table)

    if args.loe_within is not None:
        report = result.loe_report(
            args.loe_within, basis=args.loe_basis, same_target_only=args.same_target_only
        )
        drugs_path, challengers_path = report.to_csv(out)
        print(f"loe drugs -> {drugs_path}\nloe challengers -> {challengers_path}\n",
              file=sys.stderr)  # fmt: skip
        print_loe(report)
    return 0


def print_loe(report: LoeReport) -> None:
    """The two loss-of-exclusivity tables, for people (the CSVs have every column)."""
    basis = "core patent / 12-year" if report.basis == "core" else "latest listed protection"
    print(f"Losing protection by {report.cutoff} ({basis})")
    expiring = [
        {"drug": d.drug, "brands": d.brand_names[:40], "date": d.date,
         "years": d.years_left, "trials": d.n_trials, "companies": d.companies[:40]}
        for d in report.expiring
    ]  # fmt: skip
    if expiring:
        print_table(expiring)
    else:
        print("  (none)")
    print(f"\nPhase 3 challengers, not approved in the US ({len(report.challengers)})")
    challengers = [
        {"drug": c.drug, "phase3 trials": c.n_phase3_trials, "statuses": c.statuses[:40],
         "latest start": c.latest_start_year, "companies": c.companies[:40],
         **({"targets": c.targets, "same target as": c.same_target_as[:50]}
            if any(x.targets for x in report.challengers) else {})}
        for c in report.challengers[:25]
    ]  # fmt: skip
    if challengers:
        print_table(challengers)
    else:
        print("  (none)")
    s = report.summary()
    print(
        f"\nAlso: {s['already_open']} approved drugs already face generics/biosimilars, "
        f"{s['protected']} are protected beyond {report.cutoff[:4]}. Estimates from listed "
        "patents and exclusivities; same disease is not the same mechanism."
    )


def cmd_resolve(args: argparse.Namespace) -> int:
    with make_resolver(args) as resolver:
        matches = [resolver.resolve(name) for name in args.names]
    rows = [m.to_row() for m in matches]
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        for m in matches:
            r = m.resolution
            if r:
                extra = ", ".join(
                    x
                    for x in (
                        r.molecule_type,
                        f"max phase {r.max_phase:g}" if r.max_phase is not None else None,
                    )
                    if x
                )
                print(
                    f"{m.intervention}\t-> {r.asset_name}\t[{r.source} {r.source_id or ''}"
                    f"{'; ' + extra if extra else ''}]"
                )
            else:
                note = f" (errors: {', '.join(m.errors)})" if m.errors else ""
                print(f"{m.intervention}\t-> UNRESOLVED{note}")
    return 0 if all(m.resolved for m in matches) else 2


def cmd_rwe(args: argparse.Namespace) -> int:
    with make_collector(args) as collector:
        profiles = collector.collect_many(args.names)
    if args.json:
        payload = [
            {
                "drug": p.drug,
                "evidence": [e.to_dict() for e in p.evidence],
                "errors": list(p.errors),
            }
            for p in profiles
        ]
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for p in profiles:
            print(p.drug)
            for e in p.evidence:
                metrics = "  ".join(
                    f"{k}={v}" for k, v in e.metrics.items() if not isinstance(v, str) or v
                )
                print(f"  {e.source}: {metrics}")
            for name in p.errors:
                print(f"  {name}: ERROR (not cached; try again later)")
    return 2 if any(p.errors for p in profiles) else 0


def cmd_patents(args: argparse.Namespace) -> int:
    ob = OrangeBook.load(refresh=args.refresh, user_agent=args.user_agent)
    pb = PurpleBook.load(refresh=args.refresh, user_agent=args.user_agent)
    source = FdaExclusivitySource(
        orange_book=ob, purple_book=pb, include_combinations=args.combinations
    )
    found = [source.fetch(name) for name in args.names]
    if args.json:
        print(json.dumps([e.to_dict() for e in found], indent=2, ensure_ascii=False))
        return 0 if all(e.metrics["listed_in"] for e in found) else 2
    print(f"Orange Book {ob.data_date or '?'}, Purple Book {pb.data_date or '?'} (U.S. FDA)\n")
    for e in found:
        m = e.metrics
        if not m["listed_in"]:
            print(f"{e.query}: not in the Orange or Purple Book\n")
            continue
        print(f"{e.query}  [{m['listed_in']}]  {m['brand_names']}  ({m['applications']})")
        print(f"  protected until    {m['protected_until'] or '-'}")
        if m["n_patents"]:
            print(
                f"  patents            {m['n_patents']} listed; substance "
                f"{m['substance_patent_expiry'] or '-'}, last {m['last_patent_expiry']}"
            )
        print(f"  exclusivity        last {m['last_exclusivity_expiry'] or '-'}")
        if m["active_exclusivities"]:
            print(f"  active             {m['active_exclusivities']}")
        if m["listed_in"] != "purple_book":
            marketed = "some marketed" if m["generics_marketed"] else "none marketed"
            first = f", first {m['first_generic_approval']}" if m["n_generics"] else ""
            print(f"  generics           {m['n_generics']} approved{first} ({marketed})")
        if m["listed_in"] != "orange_book":
            first = f", first {m['first_biosimilar_approval']}" if m["n_biosimilars"] else ""
            print(
                f"  biosimilars        {m['n_biosimilars']} licensed{first}, "
                f"{m['n_interchangeable']} interchangeable"
            )
        if e.url:
            print(f"  {e.url}")
        print()
    print("Listed patents and exclusivities only; litigation and settlements can move generic")
    print("entry. Estimates, not forecasts.")
    return 0 if all(e.metrics["listed_in"] for e in found) else 2


# Shown when no deficiency heading was recognised: the letter still gives reasons, in prose.
UNCLASSIFIED = "not classified, read the letter"


def cmd_crl(args: argparse.Namespace) -> int:
    letters = CompleteResponseLetters.load(refresh=args.refresh, user_agent=args.user_agent)
    names = {}
    for item in args.names:
        drug, _, extra = item.partition(":")
        names[drug] = [x for x in extra.split(",") if x]
    source = FdaCrlSource(letters=letters, names=names, user_agent=args.user_agent)
    found = [source.fetch(drug) for drug in names]
    by_company = letters.for_company(args.company) if args.company else []
    if args.json:
        doc = {"drugs": [e.to_dict() for e in found],
               "company": [x.to_row() for x in by_company]}  # fmt: skip
        print(json.dumps(doc, indent=2, ensure_ascii=False))
        return 0
    print(f"FDA Complete Response Letters, {len(letters)} published "
          f"(openFDA, data {letters.data_date or '?'})\n")  # fmt: skip
    for e in found:
        m = e.metrics
        if not m["n_letters"]:
            print(f"{e.query}: no published letter\n")
            continue
        print(f"{e.query}: {m['n_letters']} letter(s)")
        for i in e.items:
            print(f"  {i['letter_date']}  {i['applications']:<12} {i['company']}")
            later = {"Approved": "approved later", "Unapproved": "not approved since"}
            status = later.get(str(i["approval_status"]), "status unknown")
            print(f"    {status}; areas: {i['deficiency_areas'] or UNCLASSIFIED}")
        print()
    if args.company:
        print(f"{args.company}: {len(by_company)} letter(s)")
        for x in by_company:
            print(f"  {x.letter_date}  {'; '.join(x.applications):<12} {x.approval_status:<11} "
                  f"{'; '.join(x.deficiency_areas) or UNCLASSIFIED}")  # fmt: skip
        print()
    print(f"Letters: {CRL_PAGE}")
    print("Coverage is mostly 2020 on: no letter found does not mean never rejected.")
    return 0


def cmd_target(args: argparse.Namespace) -> int:
    with OpenTargetsClient(user_agent=args.user_agent) as ot:
        target = ot.find_target(args.query)
        if target is None:
            print(f"no target matching {args.query!r} in Open Targets", file=sys.stderr)
            return 2
        drugs = ot.target_drugs(target)
    rows = [
        {
            "drug": d.name.lower(),
            "type": d.drug_type,
            "stage": d.max_stage,
            "brands": "; ".join(d.trade_names[:3]),
            "codes": "; ".join(s for s in d.synonyms if any(c.isdigit() for c in s))[:40],
            "chembl_id": d.chembl_id,
        }
        for d in drugs
    ]
    if args.json:
        payload = {"target": {"id": target.id, "symbol": target.symbol, "name": target.name},
                   "drugs": rows}  # fmt: skip
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    print(f"{target.symbol} ({target.name}) {target.url}\n{len(drugs)} drugs and candidates\n")
    print_table(rows)
    return 0


def cmd_cache(args: argparse.Namespace) -> int:
    clear = args.action == "clear"
    if not (clear and args.source):
        path = default_cache_path()
        if not path.exists():
            print(f"{path}: no cache yet")
        else:
            with SQLiteCache(path) as cache:
                if clear:
                    print(f"removed {cache.clear(args.resolver)} entries from {path}")
                else:
                    info = cache.info()
                    print(f"{path}\n  hits: {info['hits']}\n  misses: {info['misses']}")
    if not (clear and args.resolver):
        rwe_path = default_rwe_cache_path()
        if not rwe_path.exists():
            print(f"{rwe_path}: no cache yet")
        else:
            with SQLiteEvidenceCache(rwe_path) as rwe_cache:
                if clear:
                    print(f"removed {rwe_cache.clear(args.source)} entries from {rwe_path}")
                else:
                    counts = rwe_cache.info()
                    print(rwe_path)
                    for source, n in counts.items():
                        print(f"  {source}: {n}")
                    if not counts:
                        print("  (empty)")
    if not (clear and (args.resolver or args.source)):
        files = sorted(default_data_dir().glob("*.*")) if default_data_dir().exists() else []
        if clear:
            for f in files:
                f.unlink()
            print(f"removed {len(files)} FDA data files from {default_data_dir()}")
        elif files:
            print(default_data_dir())
            for f in files:
                when = dt.date.fromtimestamp(f.stat().st_mtime).isoformat()
                print(f"  {f.name}: downloaded {when}")
        else:
            print(f"{default_data_dir()}: no FDA data files yet")
    return 0


# ---------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trialmap",
        description="ClinicalTrials.gov trials → companies → drug assets.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="count", default=0, help="-v info, -vv debug")
    parser.add_argument(
        "--user-agent", help="User-Agent for API requests (optional; default: trialmap/<version>)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "trials",
        help="trials for companies or keywords, plus their drug assets",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--companies", nargs="+", metavar="NAME", help="company names")
    mode.add_argument(
        "--companies-file", metavar="FILE", help="one company per line (aliases after |)"
    )
    mode.add_argument(
        "--keywords", metavar="QUERY", help="Essie query, e.g. '\"Atopic Dermatitis\"'"
    )
    p.add_argument(
        "--field",
        choices=["term", "cond", "intr", "titles", "outc"],
        default="term",
        help="field searched by --keywords: term=all text, cond=conditions, intr=interventions",
    )
    p.add_argument("--all-sponsors", action="store_true", help="with --keywords: not only INDUSTRY")
    p.add_argument(
        "--fallback-names",
        action="store_true",
        help="with --companies: when a name finds nothing, retry shorter forms "
        "(HOOKIPA Pharma Inc. -> HOOKIPA); check sponsor_name in the output",
    )
    p.add_argument("--max-studies", type=int, metavar="N", help="cap per company / per query")
    p.add_argument("--no-resolve", action="store_true", help="skip drug → asset lookups")
    p.add_argument("--format", choices=["csv", "json"], default="csv")
    p.add_argument("--out", default="trialmap", help="output prefix (default: %(default)s)")
    p.add_argument(
        "--rwe", action="store_true", help="also write <out>_rwe: real-world evidence per asset"
    )
    _add_resolver_options(p)
    _add_rwe_options(p, with_no_cache=False)
    p.set_defaults(func=cmd_trials)

    p = sub.add_parser(
        "landscape",
        help="one search across trials, companies, drugs and evidence, as one pivotable table",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "query",
        help='what to search, e.g. \'"atopic dermatitis"\'; for --by company: "Name | alias"',
    )
    p.add_argument(
        "--by",
        choices=list(SEARCH_BY),
        default="keyword",
        help="keyword=all text, disease=conditions, drug=interventions, company=sponsors, "
        "target=drugs acting on a target (IL13, JAK1...)",
    )
    p.add_argument("--max-studies", type=int, default=200, metavar="N", help="default: %(default)s")
    p.add_argument(
        "--all-sponsors", action="store_true", help="keep academic/NIH sponsors, not only INDUSTRY"
    )
    p.add_argument("--no-resolve", action="store_true", help="skip drug → asset lookups")
    p.add_argument("--rwe", action="store_true", help="add real-world evidence for the top drugs")
    p.add_argument(
        "--rwe-top",
        type=int,
        default=25,
        metavar="N",
        help="drugs to look up (default: %(default)s)",
    )
    p.add_argument(
        "--pivot",
        metavar="ROWS[,COLS]",
        help=f"print and write a pivot table; dimensions: {', '.join(DIMENSIONS)}",
    )
    p.add_argument(
        "--measure",
        choices=list(MEASURES),
        default="trials",
        help="pivot measure (default: trials)",
    )
    p.add_argument("--top", type=int, metavar="N", help="pivot: keep only the N largest rows")
    g = p.add_argument_group("patents and loss of exclusivity")
    g.add_argument(
        "--patents",
        action="store_true",
        help="add US patent/exclusivity columns for every resolved drug (FDA Orange/Purple Book)",
    )
    g.add_argument(
        "--loe-within",
        type=float,
        metavar="YEARS",
        help="report approved drugs losing protection within YEARS, and the phase 3 "
        "challengers; writes <out>_loe_drugs.csv and <out>_loe_challengers.csv",
    )
    g.add_argument(
        "--loe-basis",
        choices=["core", "protected_until"],
        default="core",
        help="core = substance patent / 12-year exclusivity (default); protected_until = "
        "latest listed patent or exclusivity of any kind",
    )
    g.add_argument(
        "--same-target-only",
        action="store_true",
        help="with --loe-within and --targets: only challengers sharing a target with a drug "
        "losing protection",
    )
    p.add_argument(
        "--condition",
        metavar="QUERY",
        help="only trials for this condition, e.g. '\"atopic dermatitis\"' (not with --by disease)",
    )
    p.add_argument(
        "--targets",
        action="store_true",
        help="add drug targets and mechanisms (Open Targets) for every drug; on by default "
        "for --by target",
    )
    p.add_argument("--format", choices=["csv", "json"], default="csv")
    p.add_argument("--out", default="trialmap", help="output prefix (default: %(default)s)")
    _add_resolver_options(p)
    _add_rwe_options(p, with_no_cache=False)
    p.set_defaults(func=cmd_landscape)

    p = sub.add_parser("resolve", help="resolve drug codes/names to assets")
    p.add_argument("names", nargs="+", metavar="NAME")
    p.add_argument("--json", action="store_true", help="print JSON")
    _add_resolver_options(p)
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser(
        "rwe",
        help="real-world evidence for drug names",
        epilog="Counts are signals to review, not rates: FAERS counts reports, not patients.",
    )
    p.add_argument("names", nargs="+", metavar="DRUG", help="drug names, e.g. methotrexate")
    p.add_argument("--json", action="store_true", help="print JSON, with the detail items")
    _add_rwe_options(p, with_no_cache=True)
    p.set_defaults(func=cmd_rwe)

    p = sub.add_parser(
        "patents",
        help="US patents, exclusivities and generic/biosimilar competition (FDA Orange and "
        "Purple Books)",
        epilog="Downloads the FDA files on first use (about 2 MB) and keeps them for 30 days.",
    )
    p.add_argument("names", nargs="+", metavar="DRUG", help="INN or brand, e.g. upadacitinib")
    p.add_argument("--json", action="store_true", help="print JSON, with every patent")
    p.add_argument("--refresh", action="store_true", help="download the FDA files again")
    p.add_argument(
        "--combinations", action="store_true", help="include combination products (A; B)"
    )
    p.set_defaults(func=cmd_patents)

    p = sub.add_parser(
        "crl",
        help="FDA Complete Response Letters: rejections of NDAs and BLAs, and why",
        epilog="Downloads the openFDA file on first use (about 1 MB) and keeps it for 30 days. "
        "Add research codes after a colon: donanemab:LY3002813.",
    )
    p.add_argument("names", nargs="*", metavar="DRUG", help="INN or brand, e.g. lebrikizumab")
    p.add_argument("--company", metavar="NAME", help="also list every letter to this company")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--refresh", action="store_true", help="download the file again")
    p.set_defaults(func=cmd_crl)

    p = sub.add_parser(
        "target",
        help="every drug and clinical candidate acting on a target (Open Targets)",
        epilog="Then: trialmap landscape QUERY --by target --condition '\"some disease\"'",
    )
    p.add_argument("query", help="gene symbol, name or Ensembl ID: IL13, IL-13, JAK1, PD-1")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_target)

    p = sub.add_parser(
        "cache", help="inspect or clear the caches (drug names, RWE, FDA data files)"
    )
    p.add_argument("action", choices=["info", "clear"])
    clear_one = p.add_mutually_exclusive_group()
    clear_one.add_argument("--resolver", help="with clear: only this resolver's entries")
    clear_one.add_argument("--source", help="with clear: only this RWE source's entries")
    p.set_defaults(func=cmd_cache)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    level = {0: logging.WARNING, 1: logging.INFO}.get(args.verbose, logging.DEBUG)
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    try:
        return int(args.func(args))
    except TrialmapError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
