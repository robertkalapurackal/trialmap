# SPDX-License-Identifier: Apache-2.0
"""Command-line interface: ``trialmap trials | resolve | cache``.

Writes CSV or JSON with the standard library only (pandas is not needed).
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .assets import (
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
from .pipeline import build_pipeline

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
  trialmap resolve "NSC 740" 10-1074 triapine
  trialmap cache info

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
    return AssetResolver(chain, cache=not args.no_cache, user_agent=args.user_agent)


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


# ---------------------------------------------------------------- commands


def cmd_trials(args: argparse.Namespace) -> int:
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
            rows = trials_for_companies(companies, client=ct, max_studies=args.max_studies)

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
    return 0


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


def cmd_cache(args: argparse.Namespace) -> int:
    path = default_cache_path()
    if not path.exists():
        print(f"{path}: no cache yet")
        return 0
    cache = SQLiteCache(path)
    try:
        if args.action == "clear":
            print(f"removed {cache.clear(args.resolver)} entries from {path}")
        else:
            info = cache.info()
            print(f"{path}\n  hits: {info['hits']}\n  misses: {info['misses']}")
    finally:
        cache.close()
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
    p.add_argument("--max-studies", type=int, metavar="N", help="cap per company / per query")
    p.add_argument("--no-resolve", action="store_true", help="skip drug → asset lookups")
    p.add_argument("--format", choices=["csv", "json"], default="csv")
    p.add_argument("--out", default="trialmap", help="output prefix (default: %(default)s)")
    _add_resolver_options(p)
    p.set_defaults(func=cmd_trials)

    p = sub.add_parser("resolve", help="resolve drug codes/names to assets")
    p.add_argument("names", nargs="+", metavar="NAME")
    p.add_argument("--json", action="store_true", help="print JSON")
    _add_resolver_options(p)
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("cache", help="inspect or clear the lookup cache")
    p.add_argument("action", choices=["info", "clear"])
    p.add_argument("--resolver", help="with clear: only this resolver's entries")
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
