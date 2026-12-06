# Method

Status: the method of release 0.1.0 (6 December 2026), built from the monthly dumps of March to
December 2026. How later versions are made and checked is in [publishing](publish.md).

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

## 3. Dates and the history

A link that first appears in snapshot *t* was added after the table dump of snapshot *t − 1*
started and before that of *t* completed. A link last seen in *t* was removed between the dumps
of *t* and *t + 1*. The completion time is the file's last line (`-- Dump completed on ...`).
A link present in an edition's first snapshot was added earlier and survived to it
(`survived_to_first_snapshot`): its adding date is real, but links added at the same time and
removed before the first snapshot are not in the table, so those links' lives are long by
selection.

The history narrows both bounds to a revision, for every tagged link in an article
(namespace 0). It works page by page:

- **The window.** A link new in snapshot *t* is searched from the 1st of the month of
  snapshot *t − 1* (the earliest a dump run starts) to the completion of the dump of *t*. A
  link in the edition's first snapshot is searched from 30 November 2022, ChatGPT's public
  release: no chatbot tag is older. A gone link is searched further, to the completion of the
  dump of the first snapshot that no longer holds it.
- **One list, one search, shared.** The page's revisions in the window are listed once (ids,
  times, sizes, edit tags and content hashes; never the user or the edit summary). A search
  then looks, among them, for the change from absent to present: each call fetches the text of
  up to eight revisions, tests each in memory for the link, and narrows the window until one
  revision remains (a nine-way search). On a large page a call asks for fewer revisions, about
  1.5 MB of text at most. Texts stay in memory while the page is worked on, shared by all its
  links, and are never written anywhere.
- **Presence.** A revision holds the link when its text contains the link's path and query as
  the dump gives them, with `&` or `&amp;`, as written or percent-decoded (the URL alone, without
  its scheme, when the path is too short to stand for it).
- **Already there.** When the first revision of the window already holds the link, the search
  goes back, first through the revisions already listed, then down to 30 November 2022: a draft
  moved to the articles keeps its page id and history, so its link can predate the snapshot
  before. When the oldest revision since then holds it, its parent (older than the window)
  decides: if the parent lacks the link, that revision added it (the page was not edited in
  between).
- **The removal.** For a gone link the search continues after the adding revision, for the
  first revision that no longer holds it, and checks that the last revision of the window does
  not hold it either.
- **English shortcut.** When English edit filter 1346 saw a revision add the same URL to the
  same page inside the window (§4), that revision is the adding one, checked to hold the link,
  and the search starts from it.

Each link gets an adding status and, when gone, a removal status ([schema](schema.md)): the
revision was found; the page was created with the link; the text does not hold the link at its
snapshot (a template adds it, or the text writes it differently); a text is hidden; the page no
longer exists. The adding revision is assumed to be the start of the link's life; a link added,
removed and added again is dated by one of its additions.

The history runs as a resumable batch: one job per article, worked through in order (pages
with new or gone links, then the English filter-route links no snapshot holds, then the links
of the first snapshot), one result line per page that is also the progress file, every request
through the shared lock at 0.35 s with `maxlag=5`, the Monday window skipped.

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
- **The filter is broader than the tag.** 1,734 public hits added no tagged link. In a sample
  of 100, the new text held `chatgpt.com` text (31), `oaicite` (30) or `contentReference`
  markers (29), or `turn0search` (5), and 35 showed none of these. Such traces of a chatbot's
  output are not tags and are not counted here.
- **The filter does not see every addition.** The history finds English article links added
  in the filter's tagging era by revisions that the filter neither tagged nor logged (one
  revision of September 2025 added 29 tagged links). The share the filter route saw is in §8.
- **Deletion correction.** A revision on a page deleted since, or hidden, is no longer public,
  so its links cannot be read; older months lose more (20 to 34% of the filter's revisions
  before June 2026, 8 to 10% after). Each month is shown as counted and scaled by the share of
  its filter revisions still public. The scaled figure assumes the revisions no longer public
  added links at the same rate as the others; deleted pages may have carried more, so it is a
  correction, not a ceiling. No before-and-after claim is made from this series; it waits for
  the paper.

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

The `edition_rules` table lists, for the 20 editions with the most tagged links, the public
edit filters whose pattern mentions a tag (`utm_source`, `chatgpt`, `copilot`...) and the spam
list rules that reach a URL's query, with their actions as the filters' public fields give them.
It is read only: the filters' public fields, the spam blacklist and whitelist (rules, never
their comments), the blocked-domains list (domains only), and Meta's global spam blacklist. No
abuse-log row is read and no account is kept.

- A spam-list rule matches from the start of a link's host, so a rule that names a chatbot's
  own domain (`chatgpt.com`) blocks links to that site, not tagged links to other sites. Such
  rules are counted, not listed.
- A private filter's pattern is shown only to its maintainers: private filters whose
  description mentions AI or the tags are counted. Some editions show even their public
  filters only to registered users; for them the table can say nothing about filters.
- Russian Wikipedia's edit filter 187 ("ИИ-текст", "AI text") has tagged edits whose links
  carry `utm_source=chatgpt.com`, `openai`, `copilot.com` or `perplexity` since 9 April 2026,
  about 400 a month. The tagged links found there sit mostly on user and project pages; of the
  few in articles, 96% (48 of 50) are gone by the next snapshot.

## 7a. Removal types and the hand check

A gone article link's removal type comes from the texts just before and after its removing
revision, read in memory ([schema](schema.md) for the types). The first type that fits is
taken, in this order:

1. `article_deleted`: the page no longer exists;
2. `article_redirected`: the text after is a redirect (a `#` magic word and a link, in any
   language);
3. `revert`: the edit carries a revert tag (undo, rollback, manual revert), its text is an
   earlier version's (same content hash), or its summary says it undid or reverted (below);
4. `tag_stripped`: the link without its tag, or its address without the query, is in the page
   as often as before (so a page citing one source twice does not count as stripped when the
   tagged copy goes);
5. `section_removed`: a section heading went with the link, or the paragraph or list that held
   it is gone. The citation is cut out first: the whole reference that holds the link
   (`<ref>...</ref>`, over one line or several), or else the link itself. The line it was in
   is then read without its other references, templates and link targets. When its own words
   are long enough, they decide: the paragraph stayed when at least 60% of its words are still
   there, in the same order, in one line of the text after, however much was added or rewritten
   around them (Chinese, Japanese and Korean text is compared character by character). When
   the line is little more than the citation (a list item), the lines next to it decide;
6. `citation_removed`: the link went while the text around it stays.

**What a stripped tag means.** The link stayed in the article, and only the chatbot's tag was removed from its address. Editors, tools and bots remove tracking parameters as routine cleanup, and some editions' edit filters flag them, so a stripped tag says nothing by itself about whether anyone checked the source. The citation stays, but its trace is gone: later snapshots no longer count it.

**One narrow exception for summaries.** Edit summaries are otherwise never requested. For a
removing revision only, and only when its type would come from the texts (rules 4 to 6), its
summary is requested together with its edit tags (`rvprop=ids|tags|comment`), read in memory
for an undo or a revert, and dropped: only the answer, yes or no, is
kept, and the summary is never stored, logged or printed. It counts as a revert when it holds
English revert words (reverted, rv, undid, restored, rollback and their forms; previous
revision, previous version, prev rev) or the
edition's own undo or rollback summary, taken from its interface messages (`undo-summary`,
`revertpage` and their variants, in the edition's language): every literal part of a message,
in order, as the undo or rollback button writes it ("Undid revision ... by ..."), so a single
common word of a message is not enough. A removal whose summary says so is a `revert`.

**The bot mark (`removed_by_bot`, from 0.1.1).** For every dated removal, the removing edit's
user is asked for by its revision id (`prop=revisions&revids=…&rvprop=ids|user`, 50 revisions a
call, one edition at a time), read in memory only, matched against the edition's bot group
(`list=allusers&augroup=bot`) and the global bot group (`list=globalallusers&agugroup=global-bot`
on Meta), and dropped: only `yes`, `no` or `unknown` is kept, beside the revision id. No request
names a user or a user id, and nothing else about a user is written, logged or printed. A user
hidden by revision deletion, or an edit that cannot be read (deleted, or on a deleted page), is
`unknown`; an IP address or a temporary account is `no`. Membership is the bot group when the
groups were read (each mark keeps that day; the past removals' on 6 December 2026, each month's
new ones that month), not at the time of the edit: an account flagged since counts as a bot, one
whose flag was removed does not. The stream job's mark (`by_bot`, §7c) is the edit's own flag
at the time of the edit. The bot lists are kept (bot accounts are software, not people), and
the bot accounts with the most removals of a type only as counts.

**The hand check is blind.** The author, as the one coder, labels about 100 removals, drawn by
the rules' type from
a fixed seed, in a workbook whose rows are shuffled and show no rules' type: each row gives the
edition, the link to open (the removing edit's diff, or a deleted article's deletion log entry),
the tag and the site the tagged link pointed to. The choices are the seven types above in the
same order, plus `not_removed` (the link is still there after the edit, so the search picked the
wrong edit) and `unknown`, with a "sure" column. The rules' types are kept in a separate key and
compared afterwards: agreement by type, the confusion table and Cohen's kappa.

**Adding dates before the tag.** An adding date before its tag existed is an error to look
into, not a finding: the `chatgpt` tag is taken to start with ChatGPT search (31 October 2024,
in `regimes`); a tag that `regimes` gives no start is taken to exist from 1 January 2024. Such
dates are flagged in `added_before_tag` and counted in §8.

## 7b. Readers

The readers of an article while a tagged link was in it come from Wikimedia's Analytics API
(page views, CC0): daily views, all access, the `user` agent, one call per article, from the
earliest day any of its tagged links is known to be present to the last full day before the
call. `views_while_present` adds the days from the link's adding day up to its removal day, or
through the last full day for a link still present. It stays empty when an end is not dated.

- These are views of the article while the tagged link was in it, not views or clicks of the
  link. For a stripped tag, the citation stays after the end date: the views stop where its
  trace stops, not where the source left the article.
- Wikimedia changed how it tells people from automated traffic three times inside the window,
  so views across these days are not comparable:
  - **15 March 2025** (mid-March; no exact day is published): improvements to bot detection
    reclassified traffic counted as human before as automated
    ([Diff, 19 November 2026](https://diff.wikimedia.org/2026/11/19/the-new-era-of-wikimedia-traffic-thinking-beyond-pageviews/));
  - **20 June 2026**: the first day of the re-processing of past days with KAPOW, the new bot
    detection: the public daily data from this day on use the new classification;
  - **26 October 2026**: KAPOW was deployed (backfilled to 20 June, finished 23 November 2026)
    ([KAPOW on wikitech](https://wikitech.wikimedia.org/wiki/KAPOW_(bot_detection_system)),
    [T442233](https://phabricator.wikimedia.org/T442233)).

  Days before 20 June 2026 count more traffic as human than days after.
- Views are counted by title: an article renamed while its link was present has its earlier
  views under the old title, which redirects; they are not added.
- An article with several tagged links counts once per link.

## 7c. A second source of additions: EventStreams

Half the tagged links that English filter revisions add are gone before the next monthly
snapshot, and the filter covers English only. Wikimedia's EventStreams `page-links-change`
lists, for every change to any page of any wiki, the links added and removed, with the
revision id and time. Its history is kept for a few days: "between 7 and 31 days", by the
service's documentation on wikitech, with Kafka's default of 7. On 5 December 2026 the dense
topic (the active data centre's) reached back 7.75 days and the sparse one 11.3 days.

The pilot replayed one day (3 December 2026, UTC) from the history: every event of every wiki
(the service has no filter by wiki), each event's `performer` and user fields dropped as it was
read, and only the tagged external links added on Wikipedias kept, without page id or revision
on a user page. The stream percent-encodes a link's query separators, so links are compared
decoded. Its counts and the comparison with the filter route for the same hours are in §8.

**The stream job** (from 6 December 2026, `streamjob.py`). A launchd job on the maintainer's
computer checks every night at 01:47 Central whether the store is three days behind, and if so
replays the stream from each topic's position to ten minutes before it started:

- each event's `performer` is read for one fact only, `user_is_bot`, kept as a yes/no `by_bot`
  mark on each kept row, and then dropped with every other user field;
- it keeps the tagged links added to and removed from Wikipedias: edition, namespace, page id,
  the title of an article only, URL and tag, added or removed, and the revision id and event
  time for the jobs (not for publication); changes on user pages and URLs pointing at user
  pages are counted by edition, never listed;
- positions are per topic and by Kafka offset; a connection asks for each topic from a time a
  little before its position and drops what it already has; a window ends only when both
  topics have passed its end, and a topic quiet at the live edge has nothing more before it;
- the service's hourly canary events take offsets too: they move the position and are counted;
  an offset missing between two runs is a gap (the computer was off longer than the stream
  keeps), recorded in the store's coverage file;
- caps: 30 GB for the first replay, then 25 GB a run and 100 GB a calendar month; over a cap
  the run stops cleanly and the next one goes on from where it stopped.

The first replay (6 December 2026) read the dense topic from 28 November and the sparse one
from 24 November: 9.28 million events, 18.9 GB, 2,415 tagged additions and removals kept in 55
editions, 616 changes on user pages counted. The stream's rows join a monthly version only after
a session checks them.

## 7d. Privacy

No table holds a person. Two things are read about removing edits only, each asked for by
revision id and read in memory (§7a): the edit's summary, for a yes or no on reverts, and the
edit's user, matched against the bot lists, for a yes, no or unknown on bots. Only those answers
are kept; no other request asks for a user field or an edit summary. A user page's title is a
username, so a link on a user page is
counted, never listed, and so is a link whose target is a user page, since its URL holds a
username; the names of the user namespaces come from each wiki's `siteinfo`, in every language,
gender form and alias. In the public tables the same holds for project pages (namespaces 4 and
5): some of their subpages are named after an account (investigations, noticeboards, requests
for rights), so their rows, and tagged URLs that point at them, are counted, never listed. Rows whose page's namespace stays unknown (a deleted page no dump read
lists) are counted, never listed: 29% of the deleted pages whose namespace was found were user
pages. The project's own request log stays on the machine that made the requests, since its
query strings can hold page ids of user pages; the repository keeps a daily summary of it.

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
- English additions from the filter route, articles and other pages apart. **Articles** fell
  after English Wikipedia's guideline on [writing articles with large language models](https://en.wikipedia.org/wiki/Wikipedia:Writing_articles_with_large_language_models)
  changed on 20 March 2026: a mean of 619 links a month from March 2025 to February
  2026 and 460 from April to November 2026 as counted, or 830 and 516 scaled for the filter
  revisions no longer public. **Other pages** (drafts, talk pages, templates; user pages are
  counted, never listed) rose from a mean of 21 a month before the guideline to 537 in October
  and 671 in November 2026 (by namespace in the data card). A mean over all namespaces
  mixes the two and is not given. Older months lose more revisions to deletion (20 to 34% are
  no longer public, against 8 to 10% for recent months), so the counted series is a lower bound
  that is lower for older months. This describes the series; it is not an estimate of the guideline's effect: the filter only logged, without tagging, until 19 July 2025 and missed more additions in 2025, and deletions and the chatbots' own tagging changed over the same months.
- Dump and search agree closely: 13,371 articles with `utm_source=chatgpt.com` in the dump of 1
  December against 13,309 search hits on 4 December. The differences are edits between the two,
  tags in comments or `nowiki`, tags in source that is not rendered as a link, and links that
  templates add (Persian Wikipedia: 262 articles in the dump, 23 in search).

## 8b. The history, the removals and the readers (December 2026)

- **Dated.** 26,289 of the 27,524 tagged article links have an adding revision: 10,777 added
  after their edition's first snapshot and 15,512 that survived to it. 650 are not in their
  page's text (templates, or the text writes them differently), 143 meet a hidden text and 433
  sit on pages that no longer exist. In English, 4,162 adding revisions came from the filter
  route, checked to hold the link. The earliest adding dates by tag: `perplexity` 15 July 2024,
  `chatgpt` 1 November 2024 (the day after ChatGPT search launched), `openai` 8 December 2025,
  `copilot` 12 December 2025, `gemini` 11 September 2026; no adding date is before its tag.
- **Removed.** Of the 3,967 gone article links, 3,352 have a removing revision and 422 sit on
  deleted articles. By type (every edition): tag stripped 1,859, citation removed 568, section
  removed 555, deleted article 422, revert 329, redirect 41, unknown 193. Hebrew (206 of 263),
  Ukrainian (176 of 207) and Indonesian (172 of 193) mostly strip the tag; English is mixed
  (421 stripped, 361 citations and 234 sections removed, 218 reverts, of 1,434).
- **The links no snapshot holds.** 7,164 English article links that the filter route saw
  added never reached a monthly snapshot (16 more, added after the last dump, wait for the next
  one). 7,056 of them have a removing revision: 2,852 reverts, 2,309 stripped tags, 979
  citations and 739 sections removed, 177 redirects. Of the links that never reached a
  snapshot, half were gone within 7 hours of being added.
- **Time to removal, English.** Over every article link the filter route saw added (11,524
  followed, whether or not they reached a snapshot; links still present are censored at the
  last day they were seen, Kaplan-Meier), 37% were removed within a day, 45% within a week and
  53% within 30 days. Here a link is removed when it left the page, with its citation or with
  only its tag stripped (PrimeBOT's approved monthly run strips every `utm_` parameter on
  English Wikipedia): stripped tags are 26% of the links removed within a day (1,109 of
  4,274), 27% within a week and 28% within 30 days; the rest left together with their
  citation, most in reverts (46% of the links removed within 30 days). Links that reach a snapshot live
  longer by selection: a median of 123 days
  from adding to removal.
- **The filter route's reach.** Of 3,592 English article links that the history dated in the
  filter's tagging era (from 20 July 2025) and that reached a snapshot, 3,020 (84%) were added
  by a revision the filter route saw: 67 to 79% a month in the second half of 2025 (71%
  pooled) and 84 to 99.5% from July 2026 (94% pooled).
- **The hand check.** Blind, 100 removals: 94 agree, kappa 0.928 (91 of the 94 rows marked
  sure, kappa 0.962); without the two rows whose rules' types had been shown, 92 of 98, kappa
  0.926. Every disagreement involved `citation_removed` (four section/citation, one each with
  revert and stripped tag); with `section_removed` and `citation_removed` merged, the blind
  agreement is 98 of 100. The rules were then refined on these rows (§7a); in-sample on the same
  rows, 96 of 100, kappa 0.952, an in-sample figure and not an estimate.
- **The fresh blind check (out-of-sample).** 40 other removals, drawn after the rules were
  frozen (commit `352d190`) from fixed cells with a seed chosen before the draw: 15
  `section_removed`, 15 `citation_removed` and 10 of the other types, 15 of them from the
  English filter route's links that no snapshot holds. 34 of 40 agree, kappa 0.793 (31 of 35
  rows marked sure, kappa 0.845); 22 of 25 among snapshot links and 12 of 15 among the filter
  route's. The other types agree 10 of 10. Every disagreement involves the paragraph and
  citation rules: 3 between the two, and 3 where the author saw a stripped tag; with the two
  merged, 37 of 40 agree. Weighted by the population's types and pools the agreement is 94.5%,
  a rough figure since the heaviest cells rest on one labelled row each.
- **Bot approvals.** Of the bot approvals in the project pages of the 20 editions with the most
  tagged links, one mentions tracking parameters: PrimeBOT's task 17 on English Wikipedia.
- **Readers.** 26,235 article links have their readers while present: 474 million views in all,
  a median of 851 per link (803 for links still present, 1,166 for gone ones).

## 9. Limits

- A tag is a trace of the interface a link passed through, not of who added it or how the text
  was written.
- Eleven editions with old database names (`bat_smgwiki`, `be_x_oldwiki`, `zh_yuewiki` and
  eight more) list run folders back to 2017 on the dump server. They were left unread: the
  backfill takes the runs each edition keeps under its current name, and those older folders,
  if they hold 2025 files at all, would add about eleven small files for a window before the
  guideline.
- The history assumes a link, once added, stays until it is removed; a link added, removed and
  added again is dated by one of its additions. Links a template adds are not in the page's
  text and are not dated.
- Removal types are rules on two texts; the hand check gives their agreement with the author,
  the one coder.
- Links without a tag that also came from a chatbot are invisible to this method; links whose
  tag was stripped before saving are too.
- The snapshots miss links added and removed between two dumps.
- Namespaces and titles are the pages' current ones, not those at the snapshot.
- Search counts lag edits by minutes to hours, and count rendered and unrendered source alike.
- The filter route sees what the filter matched, as its pattern stood at the time.
