# Changelog

All notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.2.0] - 2026-12-03

Security fixes in the image, a pinned base image, and a CI check of the dependency versions against known
vulnerabilities.

### Security
- certifi 2026.10.23 (was 2026.7.22, which bundles emSign root CAs whose intermediate keys were compromised,
  GHSA-6q48-6c7w-9gw2, critical) and opentelemetry-api 1.45.2 (GHSA-mf5v-w3w3-f6cg, medium). `requirements-tested.txt`
  sets the versions the image installs, so both fixes ship in it.
- CI checks the tested dependency versions against the OSV database and fails the build on a known vulnerability.

### Changed
- The image starts from `python:3.14-slim` pinned by digest, where every build took whatever the tag pointed at that
  day; `tests/test_dockerfile.py` holds the pin, the non-root user and the install from `requirements-tested.txt`.
- Dependency updates, each release at least 14 days old: pydantic with pydantic-core, httpx2 with httpcore2, click,
  tenacity, pytest, pytest-asyncio and iniconfig.
- Dependabot waits 14 days after a release before proposing it, security updates excepted, and updates pydantic with
  pydantic-core and httpx2 with httpcore2 in one pull request, since each pins an exact version of its partner.
- Tests set the asyncio fixture loop scope, which pytest-asyncio warned was unset.

### Added
- A security policy and links to related projects.

## [0.1.0] - 2026-10-10

First tagged release.
