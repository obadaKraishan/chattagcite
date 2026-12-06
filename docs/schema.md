# Schema

Status: the tables below are the internal tables, built and validated. Release 0.1.0
publishes six of them in a public form (see "The public tables" at the end): no revision id,
no time finer than a UTC day, and no row on a user or project page.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

ChatTagCite records facts only: URLs, page ids, titles, namespaces, dates, revision ids and
counts. It holds no article text and no data about people: no usernames, user ids or IP
addresses, hashed or not. A page in the user namespaces (2 and 3) has a username for a title, so
no table keeps the title or the page id of such a page; links on user pages are only counted.
For the same reason a tagged link whose target is itself a user page
(`https://en.wikipedia.org/wiki/User:...?utm_source=chatgpt.com`) is counted, never listed: its
URL holds a username. The names of the user namespaces come from each wiki's `siteinfo`, in
every language and form, and a wiki whose names are not known stops the build.

Every value is extracted by rule from Wikimedia's public data (the database dumps and the
APIs). No language model produced any value, so the rows carry no per-row provenance label.

Each table is a set of frozen pydantic models that refuse unknown fields
(`src/chattagcite/models.py`). Before a table is written as Parquet, every row is validated,
the key is checked for duplicates, and the user-page rule is enforced
(`src/chattagcite/tables.py`).

## Tags

| `tag` | parameter | chatbot | kept |
|---|---|---|---|
| `chatgpt` | `utm_source=chatgpt.com` | ChatGPT | every edition |
| `openai` | `utm_source=openai` | ChatGPT | every edition |
| `copilot` | `utm_source=copilot.com` | Copilot | every edition |
| `perplexity`, `gemini` | `utm_source=perplexity`, `utm_source=gemini` | Perplexity, Gemini | every edition (probes) |
| other probes | see [patterns](patterns.md) | | every edition (probes) |

The release decides which tags it carries. When one URL holds several tags (for example an
archive copy of a tagged URL that is itself tagged), `tag`, `placement` and `wrapper` list one
entry per match, joined by `|`, in the order found.

## `link_snapshots`: one row per tagged link per snapshot

| column | type | meaning |
|---|---|---|
| `snapshot` | date | the dump run (the 1st of the month), e.g. `2026-12-01` |
| `wiki` | text | the edition's database name, e.g. `fywiki` |
| `page_id` | int | the page's id (stable across renames) |
| `namespace` | int | the page's namespace now (0 = article), or, for a page that no longer exists, in a dump that still lists it |
| `title` | text | the page's title now; for a page that no longer exists, the dump's title in namespace 0 and empty elsewhere |
| `url` | text | the link, rebuilt from `el_to_domain_index` and `el_to_path` |
| `host` | text | the link's host, lower case |
| `tag` | text | the tag, or tags joined by `\|` |
| `placement` | text | `first_param` (after `?`), `later_param` (after `&` or `;`), `fragment`, `nested` (percent-encoded inside another URL) |
| `wrapper` | text | `none`, `archive` (an archive copy of a tagged URL), `amp`, `redirect` |
| `exact_case` | bool | the tag was written in lower case |
| `el_id` | int | the row id in the dump's `externallinks` table (not stable; for tracing only) |
| `page_exists` | bool | the page exists now; if not, its namespace comes from the `page` table of a dump that still lists it, and its title is kept in namespace 0 only |

Key: (`snapshot`, `wiki`, `page_id`, `url`). Rows on user pages are not written, nor rows on a
page that no longer exists and whose namespace no dump read gives (it might be a user page):
both are counted in `counts`.

## `links`: one row per link over its life

| column | type | meaning |
|---|---|---|
| `link_id` | text | the first 16 hex digits of SHA-1 of `wiki` + tab + `page_id` + tab + `url` |
| `wiki`, `page_id`, `namespace`, `title`, `url`, `host`, `tag` | | as in `link_snapshots` |
| `first_seen` | date | the first snapshot that holds the link |
| `last_seen` | date | the last snapshot that holds the link |
| `snapshots` | int | how many snapshots hold it (fewer than the span when it left and came back) |
| `survived_to_first_snapshot` | bool | the link is in the edition's first snapshot: it was added earlier and survived to it, so its adding date is real, but links added at the same time and removed before the first snapshot are not in the table |
| `status` | text | `present` (in the edition's newest snapshot) or `gone` |
| `page_exists` | bool | as in `link_snapshots` |
| `add_status` | text, null | what the history found for the adding revision (below); null outside the article namespace |
| `added_rev_id` | int, null | the revision that added the link |
| `added_at` | timestamp (UTC), null | when it was saved |
| `added_before_tag` | bool, null | the adding date is before the link's tag existed (its earliest start in `regimes`, or 1 January 2024 when `regimes` gives none): an error to look into, not a finding |
| `remove_status` | text, null | what the history found for the removing revision of a gone link |
| `removed_rev_id` | int, null | the revision that removed the link |
| `removed_at` | timestamp (UTC), null | when it was saved |
| `removal_type` | text, null | how a gone article link left the page (below); null for a present link |
| `removed_by_bot` | text, null | for a dated removal: `yes` when the removing edit's account is in the edition's or the global bot group, `no` when it is not (an IP address and a temporary account included), `unknown` when the account is hidden or the edit cannot be read; groups as read when the mark was made, not at the time of the edit ([method §7a](method.md#7a-removal-types-and-the-hand-check)); null without a removing revision |
| `views_while_present` | int, null | the article's daily views (all access, user agent) from the adding day up to the removal day, or through the last full day fetched for a link still present; null when either end is not dated |

Key: `link_id`. The history covers article links (namespace 0); its method is in
[method §3](method.md#3-dates-and-the-history).

| `add_status` | meaning |
|---|---|
| `found` | the revision that added the link was found by the search |
| `created_with_link` | the page was created with the link (a draft moved to the articles keeps its history, so this can be the draft's creation) |
| `filter_route` | English only: the revision is the one edit filter 1346 saw adding the link, checked to hold it |
| `not_in_source` | the page's text does not hold the link at its first snapshot (a template adds it, or the text writes it differently) |
| `added_before_earliest` | the link is in the page before 30 November 2022, ChatGPT's release (not expected for these tags) |
| `hidden_text` | a text the search needed is hidden |
| `no_revisions` | the page has no revision in the window |
| `add_rev_not_listed` | the filter route's revision is not in the page's history now |
| `page_missing` | the page no longer exists |

| `remove_status` | meaning |
|---|---|
| `found` | the removing revision was found |
| `still_in_source` | the text still holds the link after the snapshot that no longer lists it (a template removed it, or the text writes it differently) |
| `no_revision_after` | no revision after the adding one in the window |
| `hidden_text` | a text the search needed is hidden |
| `page_missing` | the page no longer exists |
| `skipped` | the adding revision was not found, so the removal was not searched |

| `removal_type` | rule (tested on the texts just before and after the removing revision, in memory; the first that fits, in this order) |
|---|---|
| `article_deleted` | the page no longer exists |
| `article_redirected` | the page became a redirect (in any language) |
| `revert` | the removing edit carries `mw-undo`, `mw-rollback` or `mw-manual-revert`, its text is an earlier version's (the content hash of the revision before the adding edit, or of any earlier revision listed), or its edit summary says it undid or reverted (read in memory; only the yes or no is kept) |
| `tag_stripped` | the link without the tag, or its address without the query, is in the page as often as before. The link stayed in the article, and only the chatbot's tag was removed from its address. Editors, tools and bots remove tracking parameters as routine cleanup, and some editions' edit filters flag them, so a stripped tag says nothing by itself about whether anyone checked the source. The citation stays, but its trace is gone: later snapshots no longer count it. |
| `section_removed` | a section heading went with the link, or the paragraph or list that held it is gone (with the whole reference that held the link cut out first, the paragraph stayed when at least 60% of its words are still there, in order, in one line after) |
| `citation_removed` | the link went while the text around it stays (removed, or replaced by another source) |
| `unknown` | a text is hidden, or the removing revision was not found |

Two things are read about removing edits only, each asked for by revision id and read in
memory ([method §7a](method.md#7a-removal-types-and-the-hand-check)): the edit summary, only
when the texts would decide the type, for an undo or a revert (yes or no); and the edit's user,
matched against the edition's and the global bot lists, for `removed_by_bot` (yes, no or
unknown). Only those answers are kept, never a summary or an account.

No removal names an account, bot or human: `removed_by_bot` says only whether the account is in
a bot group. An edit tag that names a tool (for example AutoWikiBrowser) may be kept as an edit
tag.

## `counts`: by edition, snapshot, tag and namespace

| column | type | meaning |
|---|---|---|
| `snapshot`, `wiki`, `tag` | | as above; a link with two tags counts once under each |
| `namespace` | int, null | including 2 and 3 (counted, never listed); null when the page no longer exists |
| `links` | int | tagged links |
| `pages` | int | pages holding at least one |
| `hosts` | int | distinct hosts |
| `new_links` | int, null | links not in the edition's previous snapshot (null in its first) |
| `removed_links` | int, null | links of the previous snapshot that are gone (a row with `links` = 0 records a namespace that lost all of them) |
| `all_links` | int | every row of the edition's `externallinks` table in that snapshot (the denominator) |

Key: (`snapshot`, `wiki`, `tag`, `namespace`).

## `enwiki_filter_additions`: tagged links added by revisions that English edit filter 1346 caught

English Wikipedia's edit filter 1346 ("Possible AI-sourced citations") has looked at every
edit since 1 March 2025. Until 19 July 2025 it only logged its hits; from 20 July 2025 it also
tags the revision "possible AI-generated citations". The revisions come from the filter's
public log (every hit that saved a revision) and from the tag's rows in the `change_tag` dump.
Each is compared with its parent revision once; the diff is read in memory only.

| column | type | meaning |
|---|---|---|
| `rev_id` | int, null | the revision; null on a user page |
| `timestamp` | timestamp (UTC) | when it was saved |
| `page_id` | int, null | the page; null on a user page |
| `namespace` | int | the page's namespace |
| `title` | text | the page's title; empty on a user page |
| `created_page` | bool | the revision created the page |
| `url`, `host`, `tag`, `placement`, `wrapper` | | the tagged link it added, as above |
| `filter_action` | text | `log_only` (before 20 July 2025), `tag`, or `unknown` (not in the public log) |
| `in_change_tag` | bool | the revision carries the filter's tag in the `change_tag` dump |
| `added_before_tag` | bool | the revision is older than the link's tag (as in `links`) |
| `reached_snapshot` | bool, null | a snapshot holds the same page and URL; null on a user page |
| `remove_status` | text, null | for an article link that no snapshot holds: what the history found (as in `links`) |
| `removed_rev_id`, `removed_at` | int, timestamp, null | the revision that removed it, and when |
| `removal_type` | text, null | how it left the page (as in `links`) |
| `removed_by_bot` | text, null | whether the removing edit's account is in a bot group (as in `links`) |

Key: (`rev_id`, `timestamp`, `url`, `namespace`). A revision that added several tagged links
has one row for each.

## `regimes`: dated changes in how the chatbots tag their links

| column | type | meaning |
|---|---|---|
| `regime_id` | text | a short id |
| `chatbot`, `tag` | text | whose tag, and which |
| `start`, `end` | date, null | the dates the change began and ended, as far as known |
| `change` | text | what changed |
| `source_url`, `source_title` | text | where it is reported |
| `source_kind` | text | `primary` (the vendor's own page) or `secondary` (a report about it) |
| `note` | text | how exact the dates are |

Key: `regime_id`. Version 1 holds: the launch of ChatGPT search (31 October 2024, primary; taken
as the start of the `chatgpt` tag, which the announcement does not name), the developer API's tags (a vendor example of 11 March 2025,
primary), more tagged links in ChatGPT (June 2025, secondary), the ChatGPT gap of about 9 to 15
October 2026 (secondary), and Gemini's tags from early September to about 28 September 2026
(secondary, two rows).

## `edition_rules`: public rules that mark or block the tags

| column | type | meaning |
|---|---|---|
| `wiki` | text | the edition (`metawiki` for Meta's global spam blacklist) |
| `rule_kind` | text | `edit_filter`, `spam_blacklist`, `spam_whitelist` or `global_spam_blacklist` |
| `rule_id` | text | the filter's id, or the list's line number (`line 64`) |
| `description` | text | the filter's description as written, or the list rule itself (comments dropped) |
| `actions` | text | the filter's actions joined by `\|` (`log_only` when it has none), or `block` / `allow` |
| `enabled` | bool | the filter is enabled |
| `last_edit` | timestamp (UTC), null | the filter's last edit, or the list page's last revision |
| `mentions` | text | the tag words its pattern or rule mentions (`utm_source`, `chatgpt`, `copilot`...) |
| `tag_in_pattern` | bool, null | the pattern names a tag's own text (`utm_source`, `chatgpt.com`, `copilot.com`), not only a chatbot's name; null when the pattern is not shown |
| `matched_by` | text | `pattern` (a public filter's pattern), `description` (an edition that shows patterns only to registered users), or `rule` |
| `hits` | int, null | the filter's hit count when shown |
| `url` | text | the filter's or list's page |
| `read_on` | date | when it was read |

Key: (`wiki`, `rule_kind`, `rule_id`). Read only, from the public fields of the 20 editions
with the most tagged links and of Meta. A spam-list rule that only names a chatbot's own domain
(`chatgpt.com`) blocks links to that site, not tagged links to other sites, so it is counted in
the method, not listed. No abuse-log row, no list comment and no account that added a rule is
kept.

## `snapshots`: one row per edition and run

| column | type | meaning |
|---|---|---|
| `snapshot`, `wiki` | | as above |
| `file_url` | text | the `externallinks` file on dumps.wikimedia.org |
| `file_bytes` | int | its size, as streamed |
| `file_sha1` | text | its SHA-1, computed while streaming |
| `sha1_ok` | bool | the SHA-1 matches the run's status file |
| `dump_completed_at` | timestamp (UTC) | the file's `-- Dump completed on` line |
| `rows_total` | int | rows in the table (the denominator) |
| `rows_tagged` | int | rows whose URL carries a tag (all namespaces) |
| `streamed_on` | text | `mac` or `actions` |

Key: (`snapshot`, `wiki`).

## The usage summary

`data/usage_daily.csv` counts the project's own requests per UTC day, host, kind (`action`,
`analytics`, `dumps`, `stream`, `web`) and HTTP status, with the bytes received. The full usage
log, whose query strings can hold page ids of user pages, stays on the machine that made the
requests.

## The public tables (from 0.1.0)

`python -m chattagcite.release build --version X.Y.Z` writes the public form of six tables
(`links`, `link_snapshots`, `counts`, `enwiki_filter_additions`, `regimes`, `edition_rules`);
`snapshots` stays internal. The internal tables keep the revision ids for the jobs.

- **No revision id and no time finer than a UTC day** in the link tables: `links` drops
  `added_rev_id` and `removed_rev_id`, and `added_at` and `removed_at` become `added_on` and
  `removed_on` (dates); `enwiki_filter_additions` drops `rev_id` and `removed_rev_id`, and
  `timestamp` and `removed_at` become `added_on` and `removed_on`. `edition_rules.last_edit`
  becomes `last_edit_on`. Two rows of `enwiki_filter_additions` can now be equal: the same link
  added to the same page twice on one day.
- **User and project pages counted, never listed.** Rows on pages in namespaces 2 and 3 (user
  pages) and 4 and 5 (project pages, some of whose subpages are named after an account) are left
  out of the link tables, and so are tagged URLs whose target is a page in those namespaces
  (a wiki whose names are not known counts as one: the check fails closed). `counts` keeps every
  namespace, since it lists no page, and the card gives the rows left out.
- `release check` fails on a column whose name holds a revision id or a person, on a time or
  timestamp column, on text that holds a time finer than a day, and on any row in namespaces
  2 to 5; it also checks every file against the manifest and regenerates every CSV copy from
  its Parquet file.

## Files at release

On Hugging Face: `README.md` (the data card), `00_start_here.csv` (the `links` table for
articles, with the article's address) and `00_start_here.xlsx` (with Read me, Start here and
Fields sheets), `fields.csv` (every column), `codebook.csv` (every code), `LICENSES.md`,
`CITATION.cff`, `manifest.json` (every file's rows, bytes and SHA-256), the cover, `data/` (one
Parquet file per table, the main format and the viewer's configurations) and `csv/` (a gzipped
CSV copy of each). In the CSV files yes and no are 1 and 0, dates are YYYY-MM-DD and an empty
cell has no value; the same rows give the same bytes. On Kaggle: one plain CSV file per table,
the start-here files first, `fields.csv`, `codebook.csv` and `LICENSES.md`; no data card file and
no cover file. The data are released under CC0 1.0; a citation is requested (see
`CITATION.cff`), not required. No wikitext ships.
