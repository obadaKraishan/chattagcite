# Changelog

All notable changes to ChatTagCite are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- One request lock for every Wikimedia client on the machine: `WIKIMEDIA_LOCK_FILE`, by default
  in the user's cache folder, with the protocol in `http.py`. Downloads from
  dumps.wikimedia.org hold one of two dump slots and take the lock only to start, so API calls
  go on meanwhile. A client's own interval paces only its own requests of one kind. API batches
  can sleep through a quiet window (Mondays 10:30 to 13:00 Central). Budgets can count one kind
  of request.
- A block filter for the `externallinks` stream: a byte search for candidates, the row around
  each parsed, the SHA-1 and the dump's completion time on the way; the same rows as the line
  reader, about 2.5 times faster.
- The backfill (`python -m chattagcite.backfill`): a plan of every Wikipedia's runs, one streamed
  and checked file per edition and run written once as Parquet, a manifest that is also the
  progress file, a byte cap across runs, retries, and ingest from an Actions artifact; a
  hand-started Actions workflow for the same job.
- Readers for `change_tag_def` and `change_tag` (one tag's rows only), and the tagged links a
  revision added, from one compare call against its parent (the diff read in memory only).
- Page ids to their current namespace and title, 50 a call, resumable, with no title kept in
  the user namespaces.
- The tables as frozen pydantic models that refuse unknown fields and user-page ids and titles:
  `link_snapshots`, `links`, `counts`, `enwiki_filter_additions`, `regimes` and `snapshots`,
  with builders, typed Parquet and a validator (`python -m chattagcite.tables`).
- Scripts for English edit filter 1346, the search cross-check, Russian Wikipedia's rules and
  the first numbers.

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

### Changed
- The schema and the method describe the tables as built; the data will be released under
  CC0 1.0.
- pydantic and pyarrow are dependencies.

### Fixed
- The README's independence statement named an unrelated organisation; it now names the
  Wikimedia Foundation and notes the trademark.
- The project skeleton: the `chattagcite` package (version 0.0.1) with a smoke test, the README,
  the Apache-2.0 license, a draft citation file, and continuous integration (ruff and pytest on
  Python 3.12 for each push to main and each pull request; Python 3.10 to 3.13 when started by
  hand).
