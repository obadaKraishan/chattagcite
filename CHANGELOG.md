# Changelog

All notable changes to ChatTagCite are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- A polite HTTP client for Wikimedia: a User-Agent with a contact URL, one request at a time
  across processes, at least 0.35 s between requests and 5 s after a slow API call, `maxlag`,
  backoff on 429 and 5xx, a stop on 403, a session budget, and a usage log of every request.
- The tag patterns (`utm_source=chatgpt.com`, `utm_source=openai`, `utm_source=copilot.com`,
  and probes for other chatbots), with placement, wrapper and tag stripping.
- A reader for the `externallinks` SQL dumps in both layouts (many rows per line, and one row
  per line from December 2026), the URL rebuild, and a streaming filter that keeps only tagged
  rows.
- The dump status from `index.json` and each run's `dumpstatus.json`; the site matrix;
  CirrusSearch counts; the history search for the revisions that added and removed a link
  (page text in memory only) and the removal types; daily page views per article.
- Measurement scripts for the search baseline, the dump route, the history sample and the
  page-view test.
- Draft documents: sources and terms, prior art, patterns, schema and method.

### Fixed
- The README's independence statement named an unrelated organisation; it now names the
  Wikimedia Foundation and notes the trademark.
- The project skeleton: the `chattagcite` package (version 0.0.1) with a smoke test, the README,
  the Apache-2.0 license, a draft citation file, and continuous integration (ruff and pytest on
  Python 3.12 for each push to main and each pull request; Python 3.10 to 3.13 when started by
  hand).
