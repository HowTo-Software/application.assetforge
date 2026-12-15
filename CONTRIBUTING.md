# Contributing to AssetForge

Thank you for your interest in contributing! This document explains how to get
set up and the workflow we follow.

## Code of Conduct

This project and everyone participating in it is governed by our
[Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to
uphold it.

## Getting Started

1. Fork the repository and clone your fork.
2. Follow the [Getting Started guide](docs/en/03-getting-started.md)
   to set up your environment.
3. Create a branch for your work (see [Branch & Commit Conventions](#branch--commit-conventions)).

## How to Contribute

### Reporting Bugs

- Search existing issues first to avoid duplicates.
- Use the Bug Report issue template.
- Include steps to reproduce, expected vs. actual behavior, and environment details.

### Suggesting Enhancements

- Open an issue describing the problem and your proposed solution.
- Explain the use case and who benefits.

### Pull Requests

1. Follow the existing style of the code you are changing.
2. Add or update tests for your change (see [Testing](docs/TESTING.md)).
3. Update relevant documentation and the [CHANGELOG](CHANGELOG.md).
4. Ensure the build and all tests pass locally.
5. Open a PR with a clear title and description; link related issues.

## Branch & Commit Conventions

- **Branches:** `feature/<short-name>`, `fix/<short-name>`, `docs/<short-name>`
- **Commits:** Follow [Conventional Commits](https://www.conventionalcommits.org/):
  `type(scope): summary` — e.g. `feat(auth): add password reset flow`.

## Review Process

- At least one approving review is required before merge.
- Address review comments or explain why a suggestion doesn't apply.
- Keep PRs focused and reasonably small for faster review.

## Questions?

Open a discussion or reach out to the maintainers listed in the README.
