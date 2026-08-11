# Changelog

This project keeps a simple human-written changelog.

## Compatibility Policy

- `scraplet-dsl` is currently pre-1.0 and optimized for fast iteration.
- Breaking package or Python API changes are allowed between minor releases.
- Breaking adapter-schema changes must bump `schema_version`.
- Every release should record user-visible changes here, especially breaking
  ones.

## [0.1.1] - 2026-08-12

- Python 3.14 support: `lxml` floor raised to 6.1.1 (first release with
  cp314 wheels) and the Python requirement relaxed to `>=3.11`.
- Supported Python versions are now 3.11, 3.12, 3.13, and 3.14.

## [0.1.0] - 2026-06-29

- Initial packaged release state.
- Supported Python versions are 3.11, 3.12, and 3.13.
- Internal workflow notes and repository image assets are excluded from build
  artifacts.
