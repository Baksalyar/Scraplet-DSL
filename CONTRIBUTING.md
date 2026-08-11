# Contributing

Thank you for your interest in contributing to Scraplet DSL.

By submitting a contribution to this project, you agree to the contribution terms below.

## Contribution Terms

By submitting a contribution to this project, you agree that:

1. You are the original author of the contribution, or you have the right to submit it under these terms.
2. You assign to the project owner all transferable rights, title, and interest in the contribution, including copyright.
3. To the extent any rights cannot be assigned, you grant the project owner a perpetual, worldwide, irrevocable, non-exclusive, royalty-free license to use, reproduce, modify, distribute, sublicense, and relicense the contribution for any purpose.
4. You understand that the project owner may use the contribution in open-source, proprietary, commercial, or relicensed versions of the project.
5. Your contribution may also be distributed under the project's current license.

If you are contributing on behalf of an employer or another organization, you are responsible for making sure you have permission to submit the contribution under these terms.

## Current Project License

Scraplet DSL is distributed under the Apache License 2.0. See `LICENSE` for details.

## Commit Contract

Use concise Conventional Commit-style messages for public history:

- `feat(scope): add user-visible capability`
- `fix(scope): correct broken behavior`
- `docs(scope): update documentation only`
- `test(scope): add or adjust tests`
- `chore(scope): update tooling, metadata, or workflow files`

Keep each commit focused on one logical change. Before submitting, give the diff
a quick pass for environment-specific or generated files.

## Verification

Run the same checks used by CI before submitting a change:

```bash
poetry run ruff format --check .
poetry run ruff check .
poetry run pytest
poetry build
```
