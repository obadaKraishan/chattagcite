# Schema

Status: the tables below are built and validated; nothing is released yet. Names may still
change before release 0.1.0.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

ChatTagCite records facts only: URLs, page ids, titles, namespaces, dates, revision ids and
counts. It holds no article text and no data about people: no usernames, user ids or IP
addresses, hashed or not. A page in the user namespaces (2 and 3) has a username for a title, so
no table keeps the title or the page id of such a page; links on user pages are only counted.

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

## `links`: one row per link over its life in the snapshots

| column | type | meaning |
|---|---|---|
| `link_id` | text | the first 16 hex digits of SHA-1 of `wiki` + tab + `page_id` + tab + `url` |
| `wiki`, `page_id`, `namespace`, `title`, `url`, `host`, `tag` | | as in `link_snapshots` |
| `first_seen` | date | the first snapshot that holds the link |
| `last_seen` | date | the last snapshot that holds the link |
| `snapshots` | int | how many snapshots hold it (fewer than the span when it left and came back) |
| `in_first_snapshot` | bool | the link is in the edition's first snapshot: it was added earlier and survived to it |
| `status` | text | `present` (in the edition's newest snapshot) or `gone` |
| `page_exists` | bool | as in `link_snapshots` |

Key: `link_id`. The revisions that added and removed each link, the removal type and the
page's readers come in the next version:

| removal type | rule (tested on the texts just before and after the removing revision, in memory) |
|---|---|
| `tag_stripped` | the same URL without the tag is still on the page (this may mean the source was checked) |
| `revert` | the removing edit carries `mw-undo`, `mw-rollback` or `mw-manual-revert`, or restores the content hash of the revision before the adding edit |
| `citation_removed` | the link is gone and none of the other rules applies |
| `section_removed` | a section heading went with the link |
| `article_redirected` | the page became a redirect |
| `article_deleted` | the page no longer exists |
| `unknown` | a text is hidden, or the removing revision was not found |

No removal is attributed to an account, bot or human. An edit tag that names a tool (for
example AutoWikiBrowser) may be kept as an edit tag.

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

Key: `regime_id`. Version 1 holds: the developer API's tags (a vendor example of 11 March 2025,
primary), more tagged links in ChatGPT (June 2025, secondary), the ChatGPT gap of about 9 to 15
October 2026 (secondary), and Gemini's tags from early September to about 28 September 2026
(secondary, two rows).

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

## Files at release

Parquet and CSV (UTF-8) for each table, a data card, this schema and the method. The data are
released under CC0 1.0; a citation is requested (see `CITATION.cff`), not required. No wikitext
ships.
