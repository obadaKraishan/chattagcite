# Method (draft)

Status: draft for review; the numbers come from a first measurement on 4 December 2026.
Nothing is released yet.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

ChatTagCite is an independent research project. Wikipedia is a trademark of the Wikimedia
Foundation; the name is used here only to describe the data. The project is not affiliated
with or endorsed by the Wikimedia Foundation or any AI company.

## 1. What is counted

A *tagged link* is a row of an edition's `externallinks` table whose URL carries one of the
tags in [patterns](patterns.md): `utm_source=chatgpt.com` or `utm_source=openai` (ChatGPT) or
`utm_source=copilot.com` (Copilot), in any letter case, after `?`, `&` or `;`, or
percent-encoded inside another URL. Probes for other chatbots are counted in the 20 largest
editions only.

The `externallinks` table lists the external links of each page as MediaWiki rendered it:
links written in the page and links that templates add. Text inside comments or `<nowiki>` is
not rendered and is not in the table.

## 2. The snapshots

Each month, Wikimedia publishes every edition's `externallinks` table as
`<wiki>-<YYYYMMDD>-externallinks.sql.gz` on dumps.wikimedia.org (the run of the 1st). For each
edition the file is streamed once: downloaded, decompressed and filtered on the fly, with
nothing kept but the tagged rows. A cheap byte pattern picks the few lines that can hold a tag;
only those are parsed. The URL is rebuilt from `el_to_domain_index` (the protocol and the host
with its labels reversed, ending in a dot, then the port) and `el_to_path`.

Two file layouts exist: the runs up to November 2026 put many rows on each `INSERT` line; the
runs of December 2026 on put one row per line. The parser reads both and checks the column
names in each file's `CREATE TABLE` statement.

Page ids are mapped to namespaces and titles through the Action API (50 ids per call), for the
tagged rows only. Titles of user pages are dropped.

The run's status file gives each file's size and SHA-1; the stream's SHA-1 is checked against
it.

### Measured on 4 December 2026

| | Frisian (`fywiki`) | Kyrgyz (`kywiki`) | Slovenian (`slwiki`) |
|---|---|---|---|
| file, 1 Dec 2026 | 2.4 MB | 4.0 MB | 43.8 MB |
| external links in the table | 100,723 | 229,733 | 1,995,638 |
| tagged links, 1 Dec 2026 | 79 | 176 | 139 |
| tagged links, 1 Mar 2026 | 62 | 23 | 112 |
| pages with a tagged link, 1 Dec (all namespaces) | 65 | 73 | 65 |
| articles with `utm_source=chatgpt.com`: dump 1 Dec / search 4 Dec | 64 / 65 | 67 / 72 | 23 / 22 |
| articles with `utm_source=copilot.com`: dump 1 Dec / search 4 Dec | 1 / 1 | 0 / 0 | 35 / 35 |

Reading speeds: 20 to 23 MB/s of compressed file from local disk (decompress and filter), and
5.1 MB/s when the same file is streamed from dumps.wikimedia.org over one connection (4.8 MB/s
for a plain download). The network sets the pace.

## 3. Dates

A link that first appears in snapshot *t* was added after the table dump of snapshot *t − 1*
completed and before that of *t* completed. A link last seen in *t* was removed between the
dumps of *t* and *t + 1*. The completion time is the file's last line (`-- Dump completed on
...`).

The history narrows both bounds to a revision. Among the page's revisions inside the window,
the search looks for the change from absent to present: it fetches the text of up to eight
revisions per call, tests each for the link in memory, and narrows the window until one
revision remains (a nine-way search). The text is never written anywhere. What is kept: the
revision id, its time, its size change and its edit tags. Removals are found the same way, and
the texts just before and after the removing revision decide the removal type (see
[schema](schema.md)).

On a sample of 50 tagged links (17 Frisian, 17 Kyrgyz, 16 Slovenian):

- 48 adding revisions found, 15 of them the page's first revision (the page was created with
  the link); 2 links were on pages deleted between March and December;
- 111 calls in all, 2.2 per link; the median window held 3 revisions;
- the adding edits carried the tags `wikieditor` (28), `visualeditor` (18),
  `editcheck-newreference` (12) and, on 2 edits, `editcheck-llm-paste`;
- 1 link was removed after the December dump (a citation removed).

A link that is removed and added again appears as two lives of the same `link_id`; the search
assumes one change inside each window and reports where it cannot find one.

## 4. Readers

The Analytics API (Pageviews, CC0) gives daily user views per article: one call returns every
day of a range. A test on 20 tagged articles, from each link's appearance to 3 December 2026,
took 20 calls and returned 3,201 days of data (median 49 views per article, 0.47 a day).
Calls stay at most 60 a minute.

## 5. The search cross-check

CirrusSearch's `insource:"utm_source=chatgpt.com"` phrase query, in the article namespace,
gives the number of articles whose source holds a tag, as the search index sees it. It is
used each month as a cross-check of the dump counts, not as the ledger: it counts articles,
not links; it has no dates; and it sees text that is not rendered (comments) while missing
links added by templates.

## 6. The natural experiment

On 20 March 2026 English Wikipedia's guideline "Writing articles with large language models"
changed from "Large language models should not be used to generate new Wikipedia articles from
scratch" to "the use of LLMs to generate or rewrite article content is prohibited" (revision
1344380493). The outcome: tagged links added per month in English, per million external links
in the table and per thousand edits, before and after the change, with the other large
editions as comparisons (a difference in differences, edition by month). Threats: changes in
the chatbots' own tagging, edit filters and bots that strip tags, the spread of chatbot search
itself, and Edit Check's paste detection. An unbiased "before" needs snapshots from before
March 2026; dumps.wikimedia.org keeps English runs from June 2026 only, so the earlier months
must come from mirrors (see [sources](sources.md)).

## 7. Limits

- A tag is a trace of the interface a link passed through, not of who added it or how the
  text was written.
- Links without a tag that also came from a chatbot are invisible to this method; links whose
  tag was stripped before saving are too.
- The snapshots miss links added and removed between two dumps.
- Search counts lag edits by minutes to hours, and count rendered and unrendered source alike.
