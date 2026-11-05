## Summary

<!-- One paragraph: what does this PR do and why? Link any related issue with "Fixes #N" or "Closes #N". -->

## Changes

<!-- Bullet list of what changed. For a drug-resolution change, name the specific code or pattern fixed. -->

-

## Testing

<!-- How did you verify this? Check all that apply. -->

- [ ] Added / updated unit tests in `tests/unit/`
- [ ] Added a case to `tests/unit/test_names.py` (for name-cleaning changes)
- [ ] Re-recorded VCR cassette(s): `pytest tests/unit/test_recorded.py -k <test> --record-mode=rewrite`
- [ ] Ran live tests: `pytest -m live --live` (optional; reviewer can run if needed)
- [ ] All offline tests pass: `uv run pytest`
- [ ] Type checks pass: `uv run mypy`
- [ ] Lint passes: `uv run ruff check . && uv run ruff format --check .`
- [ ] Generated code still matches pinned spec: `uv run python tools/gen_from_spec.py --check`

## Drug / data source checklist (if adding or changing a resolver)

- [ ] New resolver implements the `trialmap.assets.Resolver` protocol (`name` + `lookup`)
- [ ] Transient failures raise `ResolverError` (not cached as misses)
- [ ] Data source licence is documented in the module docstring and in the README's data-sources table
- [ ] No third-party data is bundled — only queried at runtime
- [ ] Rate limit is set appropriately for the source

## Breaking changes

<!-- Does this change any public API (function signatures, return types, CLI flags)? If yes, describe the migration path. -->

None / <!-- describe -->
