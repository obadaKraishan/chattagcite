# Schema (draft)

Status: draft for review; nothing is released yet. The tables, keys and names below may change
before release 0.1.0.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

ChatTagCite records facts only: URLs, page ids, titles, namespaces, dates, revision ids, edit
tags and counts. It holds no article text and no data about people: no usernames, user ids or
IP addresses, hashed or not. Titles of user pages (namespaces 2 and 3) are never kept, because
a user page's title is a username; links on those pages are only counted.

Every row carries `provenance = human_written`: no language model writes or judges any value.
The values are copied from Wikimedia's files and APIs, or computed from them by fixed rules.

## Tags

| `tag` | parameter | chatbot | tracked in |
|---|---|---|---|
| `chatgpt` | `utm_source=chatgpt.com` | ChatGPT | every edition |
| `openai` | `utm_source=openai` | ChatGPT | every edition |
| `copilot` | `utm_source=copilot.com` | Copilot | every edition |
| probes (`perplexity`, `gemini`, ...) | see [patterns](patterns.md) | others | the 20 largest editions |

## Table 1: `link_snapshots`, one row per tagged link per snapshot

| column | type | meaning |
|---|---|---|
| `snapshot` | date | the dump run (the 1st of the month), e.g. `2026-12-01` |
| `wiki` | text | the edition's database name, e.g. `fywiki` |
| `page_id` | int | the page's id (stable across renames) |
| `namespace` | int | the page's namespace (0 = article) |
| `title` | text | the page's title at the snapshot; empty for namespaces 2 and 3 |
| `url` | text | the link, rebuilt from `el_to_domain_index` and `el_to_path` |
| `host` | text | the link's host, lower case |
| `tag` | text | `chatgpt`, `openai`, `copilot` or a probe; several joined by `\|` |
| `placement` | text | `first_param` (after `?`), `later_param` (after `&` or `;`), `fragment`, `nested` (percent-encoded inside another URL) |
| `wrapper` | text | `none`, `archive` (an archive copy of a tagged URL), `amp`, `redirect` |
| `exact_case` | bool | the tag was written in lower case |
| `el_id` | int | the row id in the dump's `externallinks` table (not stable; for tracing only) |
| `provenance` | text | `human_written` |

Key: (`snapshot`, `wiki`, `page_id`, `url`). Rows in namespaces 2 and 3 are not written; they
are counted in Table 3.

## Table 2: `links`, one row per link over its life

| column | type | meaning |
|---|---|---|
| `link_id` | text | the first 16 hex digits of SHA-1 of `wiki` + tab + `page_id` + tab + `url` |
| `wiki`, `page_id`, `url`, `host`, `tag` | | as in Table 1 |
| `namespace`, `title` | | from the latest snapshot that holds the link |
| `first_seen` | date | the first snapshot that holds the link |
| `last_seen` | date | the last snapshot that holds the link |
| `appeared_after` | timestamp | when the previous snapshot's table dump completed (empty if `first_seen` is the first snapshot) |
| `added_revid`, `added_at` | int, timestamp | the revision that added the link, from the history (may be empty) |
| `added_delta` | int | that revision's size change in bytes |
| `added_tags` | text | that revision's edit tags, joined by `\|` |
| `removed_before` | timestamp | when the first snapshot without the link completed (empty while present) |
| `removed_revid`, `removed_at` | int, timestamp | the revision that removed the link (may be empty) |
| `removed_delta`, `removed_tags` | int, text | that revision's size change and edit tags |
| `removal_type` | text | see below; empty while present |
| `views_while_present` | int | user page views of the page from `added_at` (or `first_seen`) to removal or the latest snapshot |
| `provenance` | text | `human_written` |

Key: `link_id`.

### Removal types (proposed)

| `removal_type` | rule (tested on the texts just before and after the removing revision, in memory) |
|---|---|
| `tag_stripped` | the same URL without the tag is still on the page |
| `revert` | the removing edit carries `mw-undo`, `mw-rollback` or `mw-manual-revert`, or restores the content hash of the revision before the adding edit |
| `citation_removed` | the link is gone and none of the other rules applies |
| `section_removed` | a section heading went with the link |
| `article_redirected` | the page became a redirect |
| `article_deleted` | the page no longer exists |
| `unknown` | a text is hidden, or the removing revision was not found |

## Table 3: `counts`, by edition, snapshot, tag and namespace

| column | type | meaning |
|---|---|---|
| `snapshot`, `wiki`, `tag` | | as above |
| `namespace` | int | including 2 and 3 (counted, never listed) |
| `links` | int | tagged links |
| `pages` | int | pages holding at least one |
| `hosts` | int | distinct hosts |
| `new_links` | int | links not in the previous snapshot |
| `removed_links` | int | links of the previous snapshot that are gone |
| `all_links` | int | every external link in the edition's table (the denominator) |

Key: (`snapshot`, `wiki`, `tag`, `namespace`).

## Table 4: `snapshots`, one row per edition and run

`snapshot`, `wiki`, `file_url`, `file_bytes`, `file_sha1` (from the run's status file, checked
while streaming), `dump_completed_at` (the file's last line), `rows_total`, `rows_tagged`,
`parser_version`.

## Files at release

CSV (UTF-8) and Parquet for each table; a data card; this schema; the method; the counts as a
small spreadsheet. The license is chosen at release (CC0 1.0 or CC BY 4.0).
