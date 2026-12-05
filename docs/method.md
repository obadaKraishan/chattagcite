# Method

Status: the method of the first backfill (December 2026). Nothing is released yet.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

ChatTagCite is an independent research project. Wikipedia is a trademark of the Wikimedia
Foundation; the name is used here only to describe the data. The project is not affiliated
with or endorsed by the Wikimedia Foundation or any AI company.

## 1. What is counted

A *tagged link* is a row of an edition's `externallinks` table whose URL carries one of the
tags in [patterns](patterns.md): `utm_source=chatgpt.com` or `utm_source=openai` (ChatGPT),
`utm_source=copilot.com` (Copilot), and the probes (`utm_source=perplexity`,
`utm_source=gemini` and others), in any letter case, after `?`, `&`, `;` or `#`, or
percent-encoded inside another URL. Every tag is looked for in every edition; the release
decides which tags it carries.

The `externallinks` table lists the external links of each page as MediaWiki rendered it:
links written in the page and links that templates add. Text inside comments or `<nowiki>` is
not rendered and is not in the table.

## 2. The snapshots

Wikimedia publishes every edition's `externallinks` table once a month, on the 1st, as
`<wiki>-<YYYYMMDD>-externallinks.sql.gz` on dumps.wikimedia.org, and keeps 7 runs for English,
8 for the 12 big editions and 10 for the others. The backfill took every run still online in
December 2026: from March 2026 for the smaller editions, May 2026 for the 12 big ones and June
2026 for English, at most 158.1 GB for 3,596 files of 364 editions. Older runs leave the server
from about 1 January 2027 and no mirror keeps them, so the ledger starts there.

Each file is streamed once: downloaded, decompressed and filtered on the fly, with nothing kept
but the tagged rows. The filter works on blocks of about a megabyte: a plain byte search finds
`utm_source`, a short pattern checks the value, and only the row around each hit is parsed. The
URL is rebuilt from `el_to_domain_index` (the protocol and the host with its labels reversed,
ending in a dot, then the port) and `el_to_path`. On six test files the block filter gives the
same rows and counts as a line-by-line reader, about 2.5 times faster (50 to 57 MB/s of
compressed file on a laptop), so the network sets the pace.

Two file layouts exist: up to November 2026 a dump puts many rows on each `INSERT` line; from
December 2026 it puts one row per line. The parser reads both, checks the column names in each
file's `CREATE TABLE` statement, and refuses a file whose columns differ.

Every file is checked: its SHA-1, computed on the stream, and its size must match the run's
status file (`dumpstatus.json`), or nothing is written. The tagged rows of each file are
written once, read-only, with a manifest line (file, SHA-1, bytes, rows read, tagged rows, the
dump's completion time). The manifest is also the job's progress file, so a stopped job
resumes where it stopped.

**Where it ran.** dumps.wikimedia.org serves one connection at about 5 MB/s, wherever the
client is: 5.09 MB/s to a laptop in the United States and 4.98 MB/s to a GitHub Actions runner
(one 1.03 GB file). The server allows three connections per address; the backfill used at most
two, on one laptop, so the whole stream took several hours.

Page ids are mapped to their current namespace and title through the Action API (50 ids per
call), for the tagged rows only. A page that no longer exists keeps its id with the namespace
unknown. A user page's title is a username, so the rows of namespaces 2 and 3 are counted and
never listed.

## 3. Dates

A link that first appears in snapshot *t* was added after the table dump of snapshot *t − 1*
completed and before that of *t* completed. A link last seen in *t* was removed between the
dumps of *t* and *t + 1*. The completion time is the file's last line (`-- Dump completed on
...`). A link present in an edition's first snapshot was added earlier and survived to it
(`in_first_snapshot`).

The history narrows both bounds to a revision (next version). Among the page's revisions inside
the window, a search looks for the change from absent to present: it fetches the text of up to
eight revisions per call, tests each for the link in memory, and narrows the window until one
revision remains (a nine-way search). The text is never written anywhere. On a first sample of
50 links it took 2.2 calls per link.

## 4. English additions since March 2025: edit filter 1346

The snapshots start in June 2026 for English. Before that, English Wikipedia's edit filter 1346
("Possible AI-sourced citations") is the record: since 1 March 2025 it has looked at every edit
for links carrying `utm_source=chatgpt.com`, with values added later (Copilot's on 13 January
2026, Gemini's on 23 October 2026).

- **Until 19 July 2025 the filter only logged its hits**; from 20 July 2025 it also tags the
  revision "possible AI-generated citations" (tag id 713 in the `change_tag_def` table). The
  `change_tag` dump therefore reaches back only to July 2025. The filter's public log reaches
  back to March 2025 and gives, for each hit, the revision it saved (if any), its time and the
  filter's action. Only the ids, times, actions and results of the log are read.
- Every revision from either source is compared with its parent revision once
  (`action=compare`, never asking for the user or the edit summary). The diff is read in
  memory: the tagged URLs on each side are counted, and a link counts as added when the
  revision's side holds it more often than the parent's. A page creation is compared with an
  empty page.
- The filter's hits and the tagged revisions differ, and the log explains why. On 4 December
  2026 the filter counted 15,806 hits, of which its public log shows 15,764 (42 are hidden):
  3,303 from the months when it only logged, 1,140 later hits on edits that were never saved
  (the filter only tags, so another check stopped them), and 11,321 saved, tagged edits. The
  `change_tag` dump of 1 December 2026 holds the tag on 11,301 revisions: 11,268 of them are in
  the log, and 33 are not (the hidden entries). Together the two sources name 14,358 revisions.

## 5. The search cross-check

CirrusSearch's `insource:"utm_source=chatgpt.com"` phrase query, in the article namespace,
gives the number of articles whose source holds a tag, as the search index sees it. It is used
each month as a cross-check of the dump counts, not as the ledger: it counts articles, not
links; it has no dates; and it sees text that is not rendered (comments, `nowiki`) while missing
links that templates add.

## 6. The natural experiment

On 20 March 2026 English Wikipedia's guideline "Writing articles with large language models"
changed from "Large language models should not be used to generate new Wikipedia articles from
scratch" to "the use of LLMs to generate or rewrite article content is prohibited" (revision
1344380493). The English series is the tagged links added per month from the filter-1346 route,
from March 2025; the comparison series are the new tagged links per month in editions without
such a guideline, from their snapshots (March 2026 on). Threats: the chatbots' own changes of
tagging (dated in the `regimes` table), the filter's own changes (log-only until 19 July 2025;
Copilot's tag added 13 January 2026; Gemini's 23 October 2026), deletions and hidden revisions,
the spread of chatbot search itself, and Edit Check's paste detection.

## 7. Other editions' rules

Some editions mark these links. Russian Wikipedia's edit filter 187 ("ИИ-текст", "AI text")
has tagged edits whose links carry `utm_source=chatgpt.com`, `openai`, `copilot.com` or
`perplexity` since 9 April 2026, about 400 a month; no spam-list rule of Russian Wikipedia or
Meta blocks the tags. The tagged links found there sit mostly on user and project pages; of the
few in articles, 96% are gone by the next snapshot. German Wikipedia's filter 453 matches
`source=openai`.

## 8. First numbers (the backfill of December 2026)

- 3,594 files of 364 editions, 152.4 GB, 6.80 billion external-link rows read, 243,788 tagged
  rows, every SHA-1 matching; ten snapshots, March to December 2026.
- On 1 December 2026: 35,735 tagged links in 164 editions, of which 23,557 sit in 14,198
  articles and 6,873 on user pages (counted, never listed); `utm_source=chatgpt.com` makes up
  about 93% of the listed links.
- Between consecutive snapshots, 2.8% of the tagged article links are gone, pooled over all
  editions: 5.0% in English, 0.6% in Spanish, 33.6% in Hebrew, 96% in Russian (on a small base).
- About half the tagged links that English filter revisions added to articles from June to
  October 2026 never reach a monthly snapshot: they are removed within weeks. The snapshots
  alone undercount additions.
- English additions from the filter route fell to about 330 a month in April and May 2026,
  after the guideline of 20 March, and rose to 1,061 in October and 1,381 in November; older
  months lose more revisions to deletion (20 to 34% are no longer public, against 8 to 10% for
  recent months), so the series is a lower bound that is lower for older months.
- Dump and search agree closely: 13,371 articles with `utm_source=chatgpt.com` in the dump of 1
  December against 13,309 search hits on 4 December. The differences are edits between the two,
  tags in comments or `nowiki`, tags in source that is not rendered as a link, and links that
  templates add (Persian Wikipedia: 262 articles in the dump, 23 in search).

## 9. Limits

- A tag is a trace of the interface a link passed through, not of who added it or how the text
  was written.
- Links without a tag that also came from a chatbot are invisible to this method; links whose
  tag was stripped before saving are too.
- The snapshots miss links added and removed between two dumps.
- Namespaces and titles are the pages' current ones, not those at the snapshot.
- Search counts lag edits by minutes to hours, and count rendered and unrendered source alike.
- The filter route sees what the filter matched, as its pattern stood at the time.
