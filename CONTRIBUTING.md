# Contributing

Thanks for helping! Bug reports with an NCT ID or a drug code that resolves wrongly are
especially useful.

## Setup

```console
$ uv sync                 # creates .venv with the dev dependency group
```

## Checks (CI runs all of these)

```console
$ uv run ruff check .
$ uv run ruff format --check .
$ uv run mypy                               # strict
$ uv run pytest                             # offline
$ uv run python tools/gen_from_spec.py --check
```

## Tests

- The network is **blocked** for all tests (`--block-network` in `pyproject.toml`).
- Unit tests use `httpx.MockTransport` (see `tests/conftest.py`).
- Tests marked `@pytest.mark.vcr` replay real responses from `tests/unit/cassettes/`.
- To record a new cassette, or refresh one after an upstream change:

  ```console
  $ uv run pytest tests/unit/test_recorded.py -k <test> --record-mode=rewrite
  $ uv run pytest tests/unit/test_rwe_recorded.py -k <test> --record-mode=rewrite
  ```

  Keep cassettes small: use `fields=`, a small `page_size` and `max_studies`, and `limit=0`
  for openFDA counts. The User-Agent, `api_key` and `email` are scrubbed automatically. If a
  recording caught a transient 429/5xx (check the `code:` lines), record it again: replaying
  it would repeat the retry delays. Commit the YAML.
- `@pytest.mark.live` tests hit the real APIs and only run with `--live`. A weekly CI job runs
  them.
- New name-cleaning rules need a case in `tests/unit/test_names.py`. Real strings from registry
  records are best.

## The OpenAPI spec and generated code

- `spec/ctgov-oas-v2.yaml` is a pinned copy of <https://clinicaltrials.gov/api/oas/v2>.
- `src/trialmap/enums.py` and `src/trialmap/models/_raw.py` are generated from it.
- A weekly workflow opens an issue when the live spec changes. To update:

  ```console
  $ curl -sS https://clinicaltrials.gov/api/oas/v2 -o spec/ctgov-oas-v2.yaml
  $ uv run python tools/gen_from_spec.py
  $ uv run pytest tests/unit/test_query.py   # fails if a search parameter was added or removed
  ```

  If `test_every_spec_search_parameter_is_exposed` fails, add the parameter to
  `trialmap/query.py`: `StudyQueryParams`, `StudyQuery` and `QUERY_PARAM_NAMES`.

## Adding a resolver

- Implement the `trialmap.assets.Resolver` protocol, which is just `name` and
  `lookup(name) -> Resolution | None`.
- Raise `ResolverError` for transient failures, so they are not cached as misses.
- Put the source's licence in the module docstring and in the README's data-sources table.
- Never bundle third-party datasets.

## Adding an evidence source

- Implement the `trialmap.rwe.EvidenceSource` protocol: `name` and
  `fetch(drug) -> Evidence`, with zero counts (not an error) when the source has nothing.
- Raise `EvidenceError` for transient failures, so they are not cached.
- If the source can look up many drugs in one request, add `prefetch(drugs)`:
  `Landscape.add_evidence()` calls it once before fetching drug by drug.
- Bulk files (like the FDA books) go in `default_data_dir()`, with a fallback to the last good
  copy when a refresh fails. Add a `tests/live` check that catches format changes.
- Put the source's licence in the module docstring and in the README's data-sources table.

## Releasing

1. One-time setup on PyPI: add a trusted publisher for this repository with workflow
   `release.yml` and environment `pypi`. On GitHub, create the `pypi` environment.
2. Move the `Unreleased` section of `CHANGELOG.md` under the new version and date.
3. Tag and push: `git tag v0.1.0 && git push origin v0.1.0`.
4. The release workflow then:
   - runs the checks,
   - builds the package (hatch-vcs takes the version from the tag),
   - publishes with OIDC (no API token is stored),
   - creates a GitHub release.
