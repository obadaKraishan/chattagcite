# Changelog

All notable changes to ChatTagCite are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added (for 0.1.1)
- `removed_by_bot` (yes, no or unknown) beside each dated removal, in the internal tables and in
  the public `links`, `enwiki_filter_additions` and start-here files, with `fields.csv`, the
  codebook and the card's shares (`botmark.py`). The removing edit's user is asked for by
  revision id, read in memory, matched against the edition's and the global bot groups, and
  dropped; only the answer is kept. Membership is the bot group when the groups were read, not
  at the time of the edit. The monthly job marks each month's new removals the same way, after
  the history, with the groups read again.
- Each month's run keeps each cap's use against the cap (the month and its busiest night)
  beside the pack, for its draft pull request, so a cap is raised before it binds.
- `python -m chattagcite.monthly withdraw --version X.Y.Z --pr N --reason TEXT` takes back a
  monthly version whose draft pull request was closed without a merge: its files move into
  `data/release/superseded/`, the month's steps are put back to do (from the last tables on, or
  from `--from-step`), and the record gets a line `"state": "withdrawn"`. The month can then run
  again. It sends no request and refuses anything but the job's own last draft of that version.
- `release build --run YYYYMMDD` keeps the monthly run in the pack's facts, and refuses a pack
  built already for another run; the monthly job names its run.

### Changed (for 0.1.1)
- The line that ends a night whose month is held by a draft pull request says how to take the
  draft back if it was closed without a merge.
- The card, the method and the schema say what is read about removing edits: the summary (a
  yes or no on reverts) and, from 0.1.1, the user (a yes, no or unknown on bots), each asked for
  by revision id and read in memory only.
- With the bot marks, the bot-page sentence no longer says the removals cannot be told apart:
  it points to the count that follows; the CSV note says `removed_by_bot` is written as words.
- The weighted figure of the fresh check says that about half of its weight rests on three
  labelled rows.
- The time-to-removal shares are kept unrounded in `numbers.json`, so each percent on the card is
  rounded once (the 30-day share is 0.52505, still 53%).

### Added
- The monthly job ends at once when this month's run is already on the Hub
  (`python -m chattagcite.monthly delivered`, from `data/release/deliveries.jsonl`): December's
  run is in 0.1.0, so its starts on 7 to 12 December 2026 send no request. The job records the
  draft pull request it opens (`record-delivery`), so the nights after it end at once too.
- The month's caps, with a 20% margin over January's expected load: dumps 25 GB (was 22),
  English `change_tag` 9 GB (was 8), Analytics 24,000 calls (was 18,000), Action 25,000.
- The month's caps can be set from the environment (`CHATTAGCITE_DUMPS_GB`,
  `CHATTAGCITE_CHANGE_TAG_GB`, `CHATTAGCITE_ACTION_CALLS`, `CHATTAGCITE_ANALYTICS_CALLS`), and a
  rehearsal can end the views on a given day (`CHATTAGCITE_VIEWS_END`) and read only the first
  part of `change_tag` (`CHATTAGCITE_CHANGE_TAG_PREFIX_GB`, marked partial in its manifest).

### Fixed (found reading the monthly job before its rehearsal)
- `filter defs` no longer needs `--since`, and the job passes the month's start to it.
- `filter log` adds only the hits newer than the last one kept, instead of refusing to run
  once the log file exists and reading the whole log again.
- The snapshot, history and views steps exit non-zero when a cap or the source stops them, so
  the job goes on with them the next night instead of marking them done.
- The edition rules count their Action calls from the month's start, with the month's budget.
- The tables read the newest `change_tag` file, not the oldest; the card reads the rules step's
  own summary; the numbers take the last snapshot and the last full month from the data.
- A step stopped by SIGTERM closes what it holds (its stream's usage-log line is written), the
  job records the stop, and the next start goes on at that step; a manifest line cut short by a
  kill is left out when read; a snapshot file written just before a kill is kept; `change_tag`
  and the release pack are written under a temporary name and renamed once whole.
- Edit-tag descriptions are no longer asked for (they link to user pages), and a tag's display
  name keeps no link to a user page.
- `docs/data-card.md`, the data card of 0.1.0 as published, and `docs/publish.md`: versions,
  the monthly update and what is checked before a monthly version is merged.
- The Zenodo DOI of the code and documents (all versions, 10.5281/zenodo.24893999; 0.1.0, 10.5281/zenodo.24894000) in the
  README, the citation file, the data card and the Kaggle description; the pack's citation file
  names the repository and the DOI as the code's, never as the data's.

## [0.1.0] - 2026-12-06

The first release: the dataset on Hugging Face (https://huggingface.co/datasets/obadakr/chattagcite,
tag `v0.1.0`) and a copy on Kaggle (https://www.kaggle.com/datasets/obadakraishan/chattagcite).
Tagged links in every Wikipedia edition the monthly dumps cover, from the dumps of 2026-03-01 to
2026-12-01: 27,524 tagged links in 16,508 articles of 162 editions, with their adding and
removal days, seven removal types and the articles' views meanwhile; English additions from
edit filter 1346 since March 2025. No revision id, no time finer than a day, and no row on a
user or project page in the public tables. Data CC0 1.0, code Apache-2.0.

### Added (the release, the jobs and the fresh check)
- The release pack (`release.py`, `card.py`, `cover.py`): the public form of six tables in
  Parquet with gzipped CSV copies, `00_start_here.csv` and `.xlsx`, `fields.csv`,
  `codebook.csv`, `LICENSES.md`, `CITATION.cff`, a manifest, a data card and a cover drawn
  from the English links; the same rows give the same bytes. `release check` fails on a
  revision id, a time finer than a day, a column that could hold a person, or a row on a user
  or project page (namespaces 2 to 5); the Kaggle folder holds plain CSV files, no card file and
  no cover, and its metadata no `image` key.
- The stream job (`streamjob.py`): EventStreams `page-links-change` replayed every three days
  from each topic's position, the tagged links added to and removed from Wikipedias kept with
  a yes/no bot mark, user pages counted, caps per run and per month, each window written once
  with its coverage; a launchd schedule kept with the maintainer's notes.
- The fresh blind hand check (`handcheck.draw_cells`, `score_fresh`, `scripts/s4_handcheck.py`):
  40 removals not in the first 100, drawn from fixed (pool, type) cells with a seed chosen
  before the draw, after the removal rules were frozen; scored by type, by pool and weighted by
  the population's cells.
- Time to removal with links still present censored (`survival.py`, Kaplan-Meier), and the
  numbers carried into the card (`scripts/s4_numbers.py`).
- `Client.stream` takes extra headers (EventStreams' `Last-Event-ID`).
- `NOTICE` and `.zenodo.json`.

### Changed (for the release)
- CI: a pull request runs Python 3.10 to 3.13, the four checks `main` requires before a merge;
  a push to `main` runs Python 3.12.
- Public tables: no revision ids and no time finer than a UTC day (`added_on`, `removed_on`,
  `last_edit_on`); rows on project pages (namespaces 4 and 5), like user pages, are counted,
  never listed, and so are tagged URLs that point at either.
- `tag_stripped` is described as what it is: the link stayed and only the tag went, which by
  itself says nothing about whether anyone checked the source.
- The views note names the three classification changes inside the window (15 March 2025,
  20 June 2026, 26 October 2026) and says that the views are the article's, not the link's.
- The English series is given for articles and other pages apart; the filter's coverage reads
  67 to 79% a month in the second half of 2025 and 84 to 99.5% from July 2026.

### Fixed
- The stream's hourly canary events no longer show as gaps.

### Added (the backfill, the history, the removals and the readers)
- The history of every tagged article link (`linkhistory.py`): the revision that added it and,
  for a gone link, the revision that removed it and how, found page by page by one revision
  list and one k-ary search shared by the page's links, the texts read in memory only. A call
  asks for fewer revisions on large pages and follows the API's continuation; a link already in
  the window's first revision is followed back to 30 November 2022, and its parent decides when
  the page was not edited in between. English links start from the revision filter 1346 saw.
  A resumable batch (`scripts/s3_history.py`) with a call budget and the Monday window.
- Removal types refined: a revert's edit tags come first; a stripped tag counts the link's
  address before and after (a page citing one source twice is not stripped when the tagged copy
  goes); a redirect is recognized in any language; a link written percent-decoded is found.
- Removal types in the hand check's order (redirect, revert, stripped tag, section, citation):
  a revert also when the text is any earlier version's, or when the removing edit's summary says
  so (the one summary ever requested, for removing revisions only, read in memory, kept as a yes
  or no; an edition's undo or rollback message matches only with all its parts in order); a
  paragraph stays when at least 60% of its words are still there in order; a whole reference,
  over one line or several, is the citation; "previous revision" phrasing is a revert.
- The blind hand check (`handcheck.py`): a workbook with a Guide and a Check sheet, shuffled
  rows without the rules' types, dropdowns, the key kept apart; agreement by type, the confusion
  table and Cohen's kappa, for every row and the rows marked sure. `openpyxl` for development.
- Removals typed again on the refined rules (`s3_history.py retype-v3`), and pages redone.
- `regimes` gains the launch of ChatGPT search (31 October 2024) as the start of the `chatgpt`
  tag; `added_before_tag` in `links` and `enwiki_filter_additions` flags an adding date before
  its tag (1 January 2024 for a tag with no start).
- `links` gains `add_status`, `added_rev_id`, `added_at`, `remove_status`, `removed_rev_id`,
  `removed_at`, `removal_type` and `views_while_present`; `enwiki_filter_additions` gains
  `reached_snapshot` and the removal of English filter-route links that no snapshot holds.
- `edition_rules`: the public edit filters and spam-list rules that mark or block the tags, for
  the 20 editions with the most tagged links (`scripts/s3_edition_rules.py`).
- Page views of every article with a tagged link, from the earliest day a link is known
  present (`scripts/s3_pageviews.py`), following the history and pausing while another
  project's batch runs.
- EventStreams `page-links-change` (`eventstream.py`): a reader that drops the performer and
  every user field on read, a probe of how far back the stream replays, and a one-day pilot
  compared with the English filter route (`scripts/s3_eventstreams.py`).
- The hand check of the removal types: a stratified sample and the agreement, with Cohen's
  kappa (`scripts/s3_handcheck.py`); the history's numbers as aggregates (`scripts/s3_numbers.py`).
- `privacy.py`: a tagged link whose target is a user page holds a username, so it is counted,
  never listed; the user-namespace names come from each wiki's `siteinfo`, and an unknown wiki
  stops the build. `scripts/s3_user_titles.py` counts such titles on disk and redacts them.
- `data/usage_daily.csv` and `python -m chattagcite.usage`: requests and bytes per day, host,
  kind and status, without paths or query strings.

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

### Changed (earlier in the cycle)
- `in_first_snapshot` is now `survived_to_first_snapshot`.
- The usage log is no longer tracked: its query strings can hold page ids of user pages. It
  stays on the machine that made the requests.
- The usage log's totals read only the lines added since the last call.
- Every summary is regenerated from the final tables (`scripts/s3_summaries.py`).
- The schema and the method describe the tables as built; the data will be released under
  CC0 1.0.
- pydantic and pyarrow are dependencies.

### Fixed (earlier in the cycle)
- The README's independence statement named an unrelated organisation; it now names the
  Wikimedia Foundation and notes the trademark.
- The project skeleton: the `chattagcite` package (version 0.0.1) with a smoke test, the README,
  the Apache-2.0 license, a draft citation file, and continuous integration (ruff and pytest on
  Python 3.12 for each push to main and each pull request; Python 3.10 to 3.13 when started by
  hand).
