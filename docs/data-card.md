<!-- The data card of version 0.1.0 as published on Hugging Face on 6 December 2026
     (https://huggingface.co/datasets/obadakr/chattagcite). The card on the dataset is the one in
     force; this copy is the record. Paths such as `00_start_here.csv` and `data/` are the
     dataset's, not this repository's. -->

# ChatTagCite

Wikipedia citations whose links carry a chatbot's tracking tag (`utm_source=chatgpt.com`,
`utm_source=openai`, `utm_source=copilot.com` and a few probes), in every Wikipedia edition the
monthly dumps cover: when each link appeared and when and how it was removed, the site it
points to, and how many people read the article meanwhile. Version 0.1.0 covers the
monthly dumps from 2026-03-01 to 2026-12-01.

**A tracking tag shows that a link passed through a chatbot's interface. It does not show who added the link, or that any text was written by AI.**

## Start here

- **`00_start_here.csv`** (27,524 rows; it opens in a spreadsheet) and
  **`00_start_here.xlsx`** (the same rows, with a Read me sheet and a Fields sheet): one row per
  tagged link in an article, with the article's address, when the link was first and last seen
  in a monthly dump, the UTC days it was added and removed, how it was removed, and the views
  of the article while it was there.
- **`fields.csv`** says what every column of every file means; **`codebook.csv`** says what
  every code means (removal types, tags, statuses, namespaces).
- In Python, one table in one line:

```python
from datasets import load_dataset

links = load_dataset("obadakr/chattagcite", "links", split="train")
```

On 2026-12-01, the dumps held 35,735 tagged links in
164 editions: 23,557 in articles,
3,769 on other listed pages (talk pages, drafts, templates and the like), and
8,409 on user and project pages or
pages whose namespace is unknown, which are counted, never listed. Over the whole span,
27,524 tagged links sat in 16,508 articles of
162 editions; 3,967 of them were gone by the last
dump.

## What a tag is

A chatbot adds its tag to the links it shows, so that the site it links to can tell where a
visit came from. A link copied from a chatbot's answer into Wikipedia keeps the tag unless
someone removes it.

| tag | chatbot | from | to | what changed |
|---|---|---|---|---|
| `chatgpt` | ChatGPT | 2024-10-31 |  | ChatGPT search launches: answers with links to web sources, the links that carry utm_source=chatgpt.com. Taken as the start of the chatgpt tag. |
| `chatgpt` | ChatGPT (OpenAI API) | 2025-03-11 |  | The developer API's web_search tool returns url_citation links that carry utm_source=chatgpt.com, so a tagged link may come from any product built on the API. |
| `chatgpt` | ChatGPT | 2025-06-16 |  | Links under ChatGPT's 'more' section start carrying the tag as well. |
| `chatgpt` | ChatGPT | 2026-10-09 | 2026-10-15 | Links in ChatGPT's answers lost the tag for some days; it came back, reported as a bug. |
| `gemini` | Google Gemini | 2026-09-01 |  | Gemini starts adding utm_source=gemini to cited links. |
| `gemini` | Google Gemini |  | 2026-09-28 | Gemini stops adding the tag, around 28 September 2026. |

## The tables

| table | rows | Parquet | gzipped CSV |
|---|---:|---:|---:|
| `links` | 32,234 | 2.5 MB | 2.4 MB |
| `link_snapshots` | 187,192 | 9.6 MB | 11.6 MB |
| `counts` | 4,709 | 35 kB | 34 kB |
| `enwiki_filter_additions` | 13,194 | 858 kB | 792 kB |
| `regimes` | 6 | 5 kB | 1 kB |
| `edition_rules` | 11 | 5 kB | 1 kB |

- **`links`** (the default): one row per tagged link over its life, on one page: the snapshots
  that hold it, the UTC days of the edits that added and removed it, how it was removed, and the
  article's views while it was there. Adding and removal days are searched for article links
  only.
- **`link_snapshots`**: one row per tagged link per monthly snapshot (the dump of the 1st).
- **`counts`**: tagged links per edition, snapshot, tag and namespace, with every external
  link of the edition for scale. User and project pages are counted here.
- **`enwiki_filter_additions`**: English only. Each tagged link that an English revision caught
  by edit filter 1346 added, whether or not it lived until a monthly dump.
- **`regimes`**: the dated changes in how each chatbot tags its links, with their sources.
- **`edition_rules`**: the public edit filters that mark links with a chatbot's tag, in the 20
  editions with the most tagged links.

Every table is in `data/` as Parquet and in `csv/` as gzipped CSV. In the CSV files, yes and
no are 1 and 0, dates are YYYY-MM-DD (UTC days), and an empty cell has no value. **No table
holds a revision id or a time finer than a day.**

Editions enter at different dumps: English from 2026-06-01, the
twelve next largest from 2026-05-01, every other edition from
2026-03-01 (the oldest each keeps on the dump server). A link in an
edition's first snapshot **survived to it** (`survived_to_first_snapshot` = 1): its adding day
is real, but links added and removed before that snapshot are missing. Of the
26,289 article links with an adding day, 10,777
were added after their edition's first snapshot and 15,512 survived to it.

## How a link leaves a page

For each gone article link, the edit that removed it was found in the page's history (texts
read in memory, never kept) and typed by rule. The first type that fits, in this order:

- **`article_deleted`**: The article itself was deleted.
- **`article_redirected`**: The article was turned into a redirect to another page.
- **`revert`**: The edit undid earlier edits: it carries a revert tag (undo, rollback, manual revert), its text is an earlier version's, or its summary says it undid or reverted.
- **`tag_stripped`**: The link stayed in the article, and only the chatbot's tag was removed from its address. Editors, tools and bots remove tracking parameters as routine cleanup, and some editions' edit filters flag them, so a stripped tag says nothing by itself about whether anyone checked the source. The citation stays, but its trace is gone: later snapshots no longer count it.
- **`section_removed`**: A whole paragraph, list or section went, with the citation in it.
- **`citation_removed`**: The citation with the link was removed, or replaced by another source, while the text around it stays.
- **`unknown`**: The removing edit could not be read (its text is hidden) or was not found.

Gone article links by edition (editions with at least 30; shares beside counts):

| edition | gone | `tag_stripped` | `revert` | `citation_removed` | `section_removed` | `article_redirected` | `article_deleted` | `unknown` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **all editions** | 3,967 | 1,859 (47%) | 329 (8%) | 568 (14%) | 555 (14%) | 41 (1%) | 422 (11%) | 193 (5%) |
| English | 1,434 | 421 (29%) | 218 (15%) | 361 (25%) | 234 (16%) | 15 (1%) | 151 (11%) | 34 (2%) |
| Persian | 297 | 215 (72%) | 10 (3%) | 16 (5%) | 26 (9%) | 11 (4%) | 7 (2%) | 12 (4%) |
| Hebrew | 263 | 206 (78%) | 0 (0%) | 2 (1%) | 2 (1%) | 0 (0%) | 1 (0%) | 52 (20%) |
| Ukrainian | 207 | 176 (85%) | 1 (0%) | 3 (1%) | 7 (3%) | 1 (0%) | 11 (5%) | 8 (4%) |
| Chinese | 198 | 71 (36%) | 26 (13%) | 15 (8%) | 65 (33%) | 0 (0%) | 6 (3%) | 15 (8%) |
| Indonesian | 193 | 172 (89%) | 1 (1%) | 0 (0%) | 8 (4%) | 1 (1%) | 6 (3%) | 5 (3%) |
| Japanese | 137 | 52 (38%) | 4 (3%) | 20 (15%) | 53 (39%) | 1 (1%) | 2 (1%) | 5 (4%) |
| German | 121 | 57 (47%) | 3 (2%) | 19 (16%) | 7 (6%) | 0 (0%) | 29 (24%) | 6 (5%) |
| Arabic | 112 | 32 (29%) | 19 (17%) | 12 (11%) | 14 (12%) | 9 (8%) | 22 (20%) | 4 (4%) |
| Portuguese | 107 | 63 (59%) | 12 (11%) | 3 (3%) | 9 (8%) | 0 (0%) | 16 (15%) | 4 (4%) |
| French | 86 | 29 (34%) | 2 (2%) | 19 (22%) | 15 (17%) | 0 (0%) | 15 (17%) | 6 (7%) |
| Spanish | 80 | 23 (29%) | 7 (9%) | 11 (14%) | 17 (21%) | 0 (0%) | 19 (24%) | 3 (4%) |
| Dutch | 73 | 40 (55%) | 0 (0%) | 8 (11%) | 16 (22%) | 0 (0%) | 6 (8%) | 3 (4%) |
| Finnish | 63 | 39 (62%) | 0 (0%) | 4 (6%) | 15 (24%) | 0 (0%) | 5 (8%) | 0 (0%) |
| Italian | 50 | 11 (22%) | 2 (4%) | 16 (32%) | 9 (18%) | 0 (0%) | 6 (12%) | 6 (12%) |
| Russian | 48 | 44 (92%) | 1 (2%) | 1 (2%) | 1 (2%) | 0 (0%) | 0 (0%) | 1 (2%) |
| Czech | 46 | 43 (93%) | 0 (0%) | 0 (0%) | 1 (2%) | 0 (0%) | 1 (2%) | 1 (2%) |
| Norwegian | 45 | 35 (78%) | 1 (2%) | 9 (20%) | 0 (0%) | 0 (0%) | 0 (0%) | 0 (0%) |
| Catalan | 39 | 26 (67%) | 0 (0%) | 6 (15%) | 0 (0%) | 0 (0%) | 3 (8%) | 4 (10%) |
| Polish | 33 | 6 (18%) | 4 (12%) | 7 (21%) | 2 (6%) | 0 (0%) | 12 (36%) | 2 (6%) |
| other editions (54) | 335 | 98 (29%) | 18 (5%) | 36 (11%) | 54 (16%) | 3 (1%) | 104 (31%) | 22 (7%) |
| English filter route, never in a snapshot | 7,164 | 2,309 (32%) | 2,852 (40%) | 979 (14%) | 739 (10%) | 177 (2%) | 0 (0%) | 108 (2%) |

A stripped tag is the commonest removal in most editions. The link stayed in the article, and only the chatbot's tag was removed from its address. Editors, tools and bots remove tracking parameters as routine cleanup, and some editions' edit filters flag them, so a stripped tag says nothing by itself about whether anyone checked the source. The citation stays, but its trace is gone: later snapshots no longer count it. Of the bot approvals in the project pages of the 20 editions with the most tagged links, one mentions tracking parameters: PrimeBOT's task 17 on English Wikipedia (Wikipedia:Bots/Requests for approval/PrimeBOT 17), which removes every utm_ parameter from external links and references, about once a month, chatbots' tags among them. The search cannot tell which removals that bot made: a stripped tag may come from an editor, a tool or a bot.

**Time to removal.** Links that reach a monthly snapshot live longer, by selection: a median of
123.3 days from adding to
removal. English shows what the snapshots miss (next sections): over every article link that
English edit filter 1346 saw added, whether or not it reached a snapshot
(11,524 links followed, links still present
censored at the last day they were seen), **37% were removed within a
day, 45% within a week and 53% within 30
days**. Of the links that never reached a snapshot, half were gone within
7.3 hours. Here a link is removed when the tagged link left the page: with its citation, or with only its tag stripped (on English Wikipedia, PrimeBOT's approved monthly run strips every `utm_` parameter). Stripped tags are 26% of the links removed within a day (1,109 of 4,274), 27% within a week and 28% within 30 days; the rest left together with their citation, most of them in reverts (46% of the links removed within 30 days).

## What is counted and never listed

No row of any table names a person. A user page's title is a username, and some project pages
are named after an account (investigations, noticeboards, requests), so:

- tagged links on pages in **namespaces 2 and 3** (user pages) and **4 and 5** (project pages)
  are counted, never listed: they appear in `counts` only;
- so are tagged URLs whose target is a page in those namespaces (their address holds the name);
- so are rows whose page's namespace is unknown (deleted pages that no dump read lists);
  `counts` gives them with an empty namespace.

Rows left out of the listing tables in this version:

| table | counted, never listed |
|---|---|
| `links` | namespace 4 1,718, namespace 5 94 |
| `link_snapshots` | namespace 4 8,788, namespace 5 411 |
| `enwiki_filter_additions` | namespace 2 479, namespace 3 145, namespace 5 1, url to hidden page 5 |

No request ever asked for a user field; the history read edit summaries of removing edits
only, in memory, for a yes or no on reverts.

## How good the removal types are

The author, as the one coder, labelled removals blind, in a workbook whose rows were shuffled and showed no rule's
type: **94 of 100 agree with the rules, Cohen's kappa
0.928** (91 of 94 rows marked sure,
kappa 0.962). Without the two rows whose rules' types had been shown before
labelling: 92 of 98, kappa 0.926. Every
disagreement involved `citation_removed`; with `section_removed` and `citation_removed` merged,
the blind agreement is 98 of 100. The rules were then refined on these rows; on the same rows
they agree 96 of 100 (kappa 0.952), an
in-sample figure, not an estimate.

**The fresh blind check (out-of-sample).** 40 other removals, drawn with a new seed after the rules were frozen and labelled blind by the author, as the one coder (15 `section_removed`, 15 `citation_removed` and 10 of the other types; 15 from the English filter route's links that no snapshot holds): **34 of 40 agree, kappa 0.793** (31 of 35 rows marked sure, kappa 0.845). By pool: 22 of 25 among links a snapshot holds, 12 of 15 among the filter route's. The other types agreed 10 of 10; every disagreement involved `section_removed` or `citation_removed` (3 between the two, the rest where the author saw a stripped tag), and with the two merged 37 of 40 agree. Weighted by the population's types and pools, 94.5% of the typed removals would be typed as the author typed them; the heaviest cells (reverts and stripped tags of the filter route) rest on one labelled row each, so this weighted figure is rough. The sample was drawn mostly from the two types where the first check disagreed, so its plain share is lower by design.

## English: the edit filter route

English edit filter 1346 marks edits that add chatbot-tagged links (it logged them from
1 March to 19 July 2025 and has tagged them since). Read from its public log and the
`change_tag` table, it gives the English additions day by day, including links removed before
any monthly dump: 7,164 article links it saw added never reached a
snapshot (another 16, added after the last
dump, wait for the next one).

It is a lower bound twice over:

- **Misses.** Of the English article links that the history dated in the filter's tagging
  era and that reached a snapshot, the filter saw the adding edit of
  67 to 79% a month in the second
  half of 2025 (71% pooled) and 84 to
  99.5% from July 2026 (94% pooled).
- **Deletions.** Revisions later deleted leave the public log. Scaling each month by the share
  still public gives, for article links, counted → scaled: March 2025 588 → 804,
  January 2026 475 → 718, May 2026 282 → 351, November 2026 707 → 771.
  The scaled figure assumes deleted revisions added links at the same rate: it is a
  correction, not a ceiling.

Articles and other pages apart (other pages counted by namespace; user pages counted, never
listed): article links fell after English Wikipedia's guideline on [writing articles with large language models](https://en.wikipedia.org/wiki/Wikipedia:Writing_articles_with_large_language_models) changed on 20 March 2026, from a mean of
619 a month (March 2025 to February 2026) to
460 (April to November 2026) as counted, or
830 and 516 scaled; other pages rose to 537 in October
and 671 in November 2026. This describes the series; it is not an estimate of the guideline's effect: the filter only logged, without tagging, until 19 July 2025 and missed more additions in 2025, and deletions and the chatbots' own tagging changed over the same months.

| month | articles | other pages | ns 1 | ns 2 | ns 3 | ns 5 | ns 10 | ns 118 | ns 119 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-09 | 519 | 230 | 15 | 16 | 15 | 0 | 0 | 184 | 0 |
| 2026-10 | 523 | 537 | 112 | 193 | 64 | 0 | 0 | 164 | 4 |
| 2026-11 | 707 | 671 | 131 | 227 | 60 | 0 | 0 | 253 | 0 |

## Readers

`views_while_present` adds the article's daily views (Wikimedia's Analytics API: all access,
`user` agent) from the day the link was added to the day it was removed, or to the last full
day for a link still present: 26,235 article links have
it, 474,444,202 views in all, a median of
851 per link.

- These are **views of the article while the tagged link was in it, not views or clicks of the
  link**. For a stripped tag, the citation stays after the end date: the count stops where the
  trace stops.
- An article with several tagged links counts once per link.
- Wikimedia changed how it tells people from automated traffic three times inside the window,
  so views across these days are not comparable: **2025-03-15** (improvements to bot
  detection, mid-March; no exact day is published), **2026-06-20** (the first day re-processed
  with KAPOW, the new bot detection) and **2026-10-26** (KAPOW deployed). Days before 20 June
  2026 count more traffic as human than days after.

## Edit filters and rules (`edition_rules`)

The public edit filters of the 20 editions with the most tagged links
(and Meta's global spam list, 16,955 rules) were read for rules that mark
or block chatbot-tagged links: 11 filters in 7 editions. **7 editions (French, Italian, Polish, Persian, Catalan, Ukrainian, Dutch)
show their filters only to registered users, so for them the table is unknown, not empty.**
No spam-list rule reaches the tag itself.

## What an absent row means

- **No row in `link_snapshots` or `links`:** no tagged link on a listed page in the dumps
  read; or the link was added and removed between two monthly dumps (English additions of that
  kind are in `enwiki_filter_additions`); or it sits on a page that is counted, never listed.
- **No row in `counts`** for an edition, snapshot, tag and namespace: no tagged link there in
  that dump, if the edition's dumps were read from that month (see the entry dates above).
- **An empty adding or removal day:** not searched (outside the article namespace), or the
  search could not date it (`add_status` and `remove_status` say why).
- **An empty `views_while_present`:** an end is not dated, or the article had no views data.
- **No row in `edition_rules`** for an edition: none of its public filters marks the tag, or
  (for the editions above) its filters are not public.

## The stream job

Since 2026-12-06, a job on the maintainer's computer replays Wikimedia's EventStreams `page-links-change` every three days and keeps the tagged links added to and removed from every Wikipedia, with the day, the page and a yes/no mark for edits made by a bot account (nothing else about who edited). Its first replay reached back to 2026-11-28. These rows are **not in 0.1.0**: they join a monthly version after a session checks them (planned with January 2027's), and they will catch links added and removed between two monthly dumps in every edition, not only English.

## How the values were made

**No language model produced any value.** Every value is extracted by rule from Wikimedia's
public data: the monthly dumps of each edition's `externallinks` and `page` tables (every
file's SHA-1 checked), English `change_tag` and edit filter 1346's public log, the Action API
(page ids, titles, revisions read in memory) and the Analytics API (page views). No page text
is kept. Requests followed Wikimedia's API etiquette (one at a time, `maxlag`, a project
User-Agent with a contact page, back-off on errors). The code that builds it is at https://github.com/obadaKraishan/chattagcite (Apache-2.0).

## License and citation

The data are dedicated to the public domain under **CC0 1.0**. `LICENSES.md` says where every
value comes from. Please cite the dataset as:

> Kraishan, O. (2026). *ChatTagCite: Wikipedia citations whose links carry a chatbot's
> tracking tag* (Version 0.1.0) [Data set]. Hugging Face. https://huggingface.co/datasets/obadakr/chattagcite

`CITATION.cff` holds the same. The code and documents that build the dataset (no data table) are archived on Zenodo: <https://doi.org/10.5281/zenodo.24893999> (all versions). Wikipedia and Wikimedia are trademarks of the
Wikimedia Foundation; ChatTagCite is independent of it.
