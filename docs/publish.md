# Publishing ChatTagCite

How versions of the dataset are published, updated and checked. The dataset is on Hugging Face
(`obadakr/chattagcite`), with a copy on Kaggle (`obadakraishan/chattagcite`); the code and
documents of each minor version are archived on Zenodo through a GitHub release of this
repository (all versions: https://doi.org/10.5281/zenodo.24893999).

## Versions
- **Minor versions** (0.1.0, 0.2.0 ...) are released by hand: the pack is built and checked
  (`python -m chattagcite.release build --version X.Y.0`, then `release check`), uploaded to
  Hugging Face, tagged there (`vX.Y.0`, on the data commit), copied to Kaggle, and the
  repository gets a GitHub release, which Zenodo archives. 0.1.0 was released on 6 December
  2026.
- **Monthly versions** (0.1.1, 0.1.2 ...) are patch versions, built by the monthly update and
  delivered as a **draft pull request** on the Hugging Face dataset. They get no tag, no Zenodo
  version and no new Kaggle version: the Kaggle copy is renewed by hand after a merge.
- A card-only change (a wording fix, a DOI) is one commit of `README.md` alone; the tag stays on
  the data commit.

## The monthly update
A scheduled job on the maintainer's computer (launchd, not a hosted runner) starts at 02:47
US Central time on days 4 to 12 of each month; a start the computer missed while asleep runs
when it wakes. One run:

1. **Checks:** the data drive is mounted; one run at a time; the shared Wikimedia lock comes free
   within 60 seconds; at least 5 GiB free; the repository is on `main` with no uncommitted
   change; no paid API key in the job's environment.
2. **Delivery:** the job's own Hugging Face token, a fine-grained token that can read the
   dataset and open pull requests on it and nothing else, is checked with a read-only call
   first. No pull request may be open on the dataset. The previous version is the one on the
   dataset's `main` (read signed out), whose pack on the computer must match it by hash; the next
   version is its patch number plus one.
3. **Readiness:** the dumps' `index.json` says whether every edition's `externallinks` of this
   month's run is done, and English's `page` and `change_tag`. If not, nothing is done that
   night; from the 12th, the job leaves a notice instead.
4. **The month's work** (`python -m chattagcite.monthly run`), under `caffeinate -i`, each step
   with its cap and resumable at the step that stopped: the new dump streamed (at most two
   connections, 22 GB), page lookups, English edit filter 1346's new month (its public log, the
   `change_tag` table, 8 GB, and one compare call per new revision), the tables, the history of
   new and newly gone article links, the new days of page views, the edition rules, the tables
   again, validation, the card's numbers, the cover, and the pack with its check. Caps for the
   month: 25,000 Action API calls and 18,000 Analytics calls; every request goes through the
   project's client (one at a time, paced, logged, the Monday window kept).
5. **Delivery:** a draft pull request on the dataset with the files new or changed against
   `main`, then checked signed out by hash. A failed step delivers nothing and leaves one
   notice.

`CHATTAGCITE_DRY_RUN=1` sends no request: it says whether the month is ready and lists the steps
with their caps. Not yet automated: the search cross-check, which needs a new baseline each
month.

## What the maintainer checks before merging a monthly pull request
1. The description ends with "checks: all passed" and gives the rows of each table.
2. The files changed are the expected ones: the tables' Parquet and CSV files, the start-here
   files, the card, the manifest, the citation file and the cover; no file is removed unless a
   table was meant to go.
3. The card: "Start here" first, the tag-is-a-trace line, the new month in the span, the counted
   rows (user and project pages) and the hand check's figures in place, no DRAFT mark.
4. The rows move as a month should: `link_snapshots` grows by about one snapshot, `links` and
   `counts` grow, nothing drops without a reason in the description.
5. After the merge: the viewer shows the six configurations, and a session renews the Kaggle copy
   (one plain CSV per table) and checks it signed out.

## When a monthly pull request is closed without a merge
The job's record (`data/release/deliveries.jsonl`) counts a month as delivered once its draft
pull request is open, and the job does not ask later whether it was merged. So a version that
should not be published is taken back in two steps:

1. Close the pull request on the dataset's page. While it is open, the job stops at
   'open pull request'.
2. Withdraw it, from the repository's folder (no request is sent):

   ```bash
   .venv/bin/python -m chattagcite.monthly withdraw --version 0.1.1 --pr 7 --reason "why"
   ```

The version's files move into `data/release/superseded/` (nothing is deleted), the month's last
steps are put back to do, and the record gets a line that says so. If the cause lies in an earlier
step, `--from-step NAME` goes back to that one. The next night then builds the version again and
opens a new draft, until the 12th; after that, the next month's version carries the month. It
builds with the code and the data as they are that night, so the cause is fixed first.

Use it only for a pull request that was closed without a merge: the pack of a merged version must
stay where it is. The command refuses a published version, another pull request's number, a
version withdrawn already and one that a later version follows. If a month's pack is still there
when the next month is built under the same version, the release step refuses it, so it is never
sent as the new month's.

## The stream job
A second scheduled job checks every night at 01:47 US Central time whether the store of
EventStreams `page-links-change` is three days behind, and if so replays it from each topic's
position, keeping the tagged links added to and removed from Wikipedias with a yes/no bot mark
(see the [method](method.md), section 7c). Its rows are kept on the maintainer's data drive and
join a monthly version only after a session has checked them.

## Kaggle
The Kaggle copy holds one plain CSV file per table, the start-here files, `fields.csv`,
`codebook.csv` and `LICENSES.md`; no card file and no cover file. The cover, the sources, the
methodology, the citation, the coverage, the update frequency and the file descriptions are set
on the website by hand. A metadata update from the command line sends every setting at once, so
none is sent without first downloading the live metadata and sending it back whole.
