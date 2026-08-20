# Changelog

This project keeps a simple human-written changelog.

## Compatibility Policy

- `scraplet-dsl` is currently pre-1.0 and optimized for fast iteration.
- Breaking package or Python API changes are allowed between minor releases.
- Breaking adapter-schema changes must bump `schema_version`.
- Every release should record user-visible changes here, especially breaking
  ones.

## Unreleased

- Explicitly injected falsey fetchers are now preserved, matching the existing
  `None`-only handling for injected HTML parsers.
- Non-finite fetch backoff, fetch timeout, and resolution timeout values are now
  rejected during configuration or direct API use.
- Unmatched optional regex capture groups now resolve to empty strings instead
  of leaking `None` into variables or `findall` results.
- `ScriptEngine.resolve` now applies a 60-second overall timeout by default;
  pass `timeout=None` explicitly to disable the deadline.
- Host-configured `HttpxFetcher` headers now take precedence over conflicting
  adapter headers, including header names that differ only in case.
- Adapter loading now rejects bundles or directories with more than 200
  adapters and adapters with more than 50 steps.

## [0.1.1] - 2026-08-12

- Python 3.14 support: `lxml` floor raised to 6.1.1 (first release with
  cp314 wheels) and the Python requirement relaxed to `>=3.11`.
- Supported Python versions are now 3.11, 3.12, 3.13, and 3.14.

## [0.1.0] - 2026-06-29

- Initial packaged release state.
- Supported Python versions are 3.11, 3.12, and 3.13.
- Internal workflow notes and repository image assets are excluded from build
  artifacts.
