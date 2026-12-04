# Sources and terms

Status: read on 4 December 2026 on each source's own page. Quotes are copied word for word,
with link markup removed; wiki pages are pinned to the revision read. Nothing here is legal
advice.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

ChatTagCite is an independent research project. Wikipedia is a trademark of the Wikimedia
Foundation; the name is used here only to describe the data. The project is not affiliated
with or endorsed by the Wikimedia Foundation or any AI company.

## 1. The dumps' license, and why the ledger's values are facts

[dumps.wikimedia.org/legal.html](https://dumps.wikimedia.org/legal.html):

> Except as discussed below, all original textual content is licensed under the GNU Free
> Documentation License (GFDL) and the Creative Commons Attribution-Share-Alike 4.0 License.

> All Analytics datasets are available under the Creative Commons Zero (CC0) public domain
> dedication, unless otherwise specified.

The page defers to the Terms of Use ("Those terms are controlling") and says nothing about the
SQL link tables. The [Terms of Use](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use),
section 7 (revision 598588, 25 October 2026):

> Where you own Sui Generis Database Rights covered by CC BY-SA 4.0, you waive these rights. As
> an example, this means facts you contribute to the projects may be reused freely without
> attribution.

**How the project reads this.** The ledger copies no text. It keeps URLs, page ids, titles,
namespaces, revision ids, timestamps, edit tags and counts: facts about pages, not their
expression. The database right over them is waived, so the facts can be released under a
licence of the project's choosing (CC0 1.0 or CC BY 4.0). Page text that the history step
reads stays in memory and is never stored. This reading is the project's, not Wikimedia's.

The same Terms (section 12) make the API documentation binding: the User-Agent policy, the
Robot policy and API:Etiquette.

## 2. The dumps' cadence and how long runs stay

- **One run a month, on the 1st, since January 2026.**
  [Meta, Data dumps](https://meta.wikimedia.org/wiki/Data_dumps) (revision 31231520): "As of
  2026, dumps are produced once per month."
  [T414389](https://phabricator.wikimedia.org/T414389): "The publication cadence of both Dumps 1
  and Dumps 2 artifacts will be reduced to monthly, i.e. mid-month partial updates will no
  longer be provided." The run of 20 January 2026 never started. Older pages that describe two
  runs a month are out of date.
- **`externallinks` is in every run.** [Meta, What's available for
  download](https://meta.wikimedia.org/wiki/Data_dumps/What%27s_available_for_download)
  (revision 30816460) lists `<wikiname>-YYYYMMDD-externallinks.sql.gz`: "Page ids and the
  off-wiki links they contain".
- **The SQL tables stay after the XML sunset of January 2027.** [Legacy content dumps
  sunset](https://wikitech.wikimedia.org/wiki/Legacy_content_dumps_sunset) (revision 2476622):
  "No, this change only affects the XML dumps listed in the summary, across all projects and
  Wikidata." T414389: "All other SQL dumps of various database tables will continue, but on a
  monthly basis."
- **Retention.** Wikimedia's clean-up settings
  ([operations/puppet, `xmldumps.pp`](https://github.com/wikimedia/operations-puppet/blob/production/modules/dumps/manifests/web/cleanups/xmldumps.pp)):
  `'hugewikis.dblist:3:4',  # 7 runs` (English and Wikidata), `'bigwikis.dblist:3:5',   # 8
  runs` (German, Spanish, French, Italian, Japanese, Dutch, Polish, Portuguese, Russian,
  Swedish, Chinese, Korean, Meta, Commons), `'default:3:7',           # 10 runs` (all others).
  Seen on 4 December 2026: English from `20260601` to `20261201`; Frisian, Kyrgyz, Slovenian
  and Simple English from `20260301` to `20261201`.
- **Mirrors keep no more.** [Meta, Mirroring Wikimedia project XML
  dumps](https://meta.wikimedia.org/wiki/Mirroring_Wikimedia_project_XML_dumps) (revision
  31052425) on the Internet Archive: "These seem to be unmaintained, and have not been updated
  since Nov 29,2023." Its `wikimediadownloads` collection holds no run from 2023 to 2026; the
  newest full runs are of 2022 (for example `enwiki-20220501`, whose `externallinks` file is
  5,101,092,578 bytes). Your.org held the same ten runs as dumps.wikimedia.org; C3SL and Umeå
  held five.
- **Limits.** [dumps.wikimedia.org](https://dumps.wikimedia.org/): "Downloads are also rate
  limited and capped at 3 connections per-IP." The project uses one.
- **Status files.** [Meta, Data dumps/Monitoring](https://meta.wikimedia.org/wiki/Data_dumps/Monitoring)
  (revision 29345917): "There is also a json file covering the latest run of all wikis, at
  https://dumps.wikimedia.org/index.json". On 4 December 2026 it was 13,479,769 bytes and gave
  every edition's `externallinks` file of the run of 1 December 2026: 364 editions, all
  finished, 18.75 GB in all, English 5,070,731,103 bytes.

## 3. The `externallinks` table and how a URL is rebuilt

[Manual:Externallinks table](https://www.mediawiki.org/wiki/Manual:Externallinks_table)
(revision 6933400): since MediaWiki 1.41 the table has `el_id`, `el_from` (the page id),
`el_to_domain_index` and `el_to_path`. Of `el_to_domain_index`:

> This is similar to el_index but only includes the protocol specification and domain in
> reverse, so `http://en.wikipedia.org` becomes `http://org.wikipedia.en.`.

`el_to_path` is "Only the path of el_to". The old columns `el_to` and `el_index` were removed in
MediaWiki 1.41 ([T312666](https://phabricator.wikimedia.org/T312666)); Wikimedia's databases
dropped them by 4 June 2024 ([T343718](https://phabricator.wikimedia.org/T343718)). The files of
2026 have exactly the four columns (checked in each file's `CREATE TABLE`).

MediaWiki rebuilds a link as
[`LinkFilter::reverseIndexes( $row->el_to_domain_index ) . $row->el_to_path`](https://github.com/wikimedia/mediawiki/blob/master/includes/ExternalLinks/ExternalLinksLookup.php).
In [`LinkFilter.php`](https://github.com/wikimedia/mediawiki/blob/master/includes/ExternalLinks/LinkFilter.php),
the host is lower-cased, its labels reversed and a dot added ("Reverse the labels in the
hostname, convert to lower case, unless it's an IP."); IPv4 and IPv6 hosts become `V4.` and
`V6.` forms; e-mail addresses become "domain.reversed@localpart"; the port follows the host;
and the path, query and fragment go to `el_to_path` ("Leave out user and password. Add the
port, path, query and fragment"). **A tag such as `utm_source=chatgpt.com` is always in
`el_to_path`.** The table has no time, user or revision column.

Two layouts were seen on 4 December 2026: the runs to November 2026 put many rows on each
`INSERT` line (MariaDB's extended insert); the run of 1 December 2026 puts one row per line.

## 4. The API's rules

- **`list=exturlusage` cannot find a tag.** [Help:Linksearch](https://www.mediawiki.org/wiki/Help:Linksearch)
  (revision 8542708): "All links starting with the specified pattern will be returned." The
  pattern is a host plus a path prefix (`el_to_path LIKE 'prefix%'`), so a query parameter that
  may sit in any URL cannot be searched this way.
- **CirrusSearch `insource:`.** [Help:CirrusSearch](https://www.mediawiki.org/wiki/Help:CirrusSearch)
  (revision 8687474): a phrase search such as `insource:"utm_source=chatgpt.com"` uses the word
  index. Of regular expressions: "The regular expression matches case-sensitively by default;
  case-insensitivity can be opted in with the extra `i`, which is even less efficient." "Regexes
  scan all the textual characters in a given list of pages; they don't have a word index to
  speed things up, and the process is interrupted if it runs for more than twenty seconds."
  "every regex query should include other search terms to limit the number of documents that
  need to be scanned." Paging stops at 10,000 results (`MAX_OFFSET_LIMIT = 10000` in
  CirrusSearch's `Searcher.php`), while `totalhits` is an exact count by default
  (`$trackTotalHits = true`); a timed-out regex can undercount. Regex searches share a
  cluster-wide pool of 10 workers.
- **User-Agent.** [Wikimedia Foundation User-Agent Policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy)
  (revision 564705): "The generic format is `<client name>/<version> (<contact information>)
  <library/framework name>/<version> [<library name>/<version> ...]`." The project sends
  `chattagcite/<version> (https://github.com/obadaKraishan) python-urllib/<version>`.
- **Etiquette and limits.** [API:Etiquette](https://www.mediawiki.org/wiki/API:Etiquette)
  (revision 8373208): "Making your requests in series rather than in parallel, by waiting for
  one request to finish before sending a new request, should result in a safe request rate."
  and "If your task is not interactive, i.e. a user is not waiting for the result, you should
  use the `maxlag` parameter." [Robot policy](https://wikitech.wikimedia.org/wiki/Robot_policy)
  (revision 2391151): "Consider if dumps are more efficient than live requests."; "If
  unauthenticated, keep the concurrency of your requests to 1 at a time, and below 5 requests
  per second overall."; "Avoid using expensive API endpoints: if your request takes more than 1
  second to serve, please wait 5 seconds before making another request."
  [Wikimedia APIs/Rate limits](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits)
  (revision 8703424, "new in 2026 and are subject to experimentation and change"): 200 requests
  a minute for unauthenticated bots with a compliant User-Agent. The project's client keeps one
  request at a time, at least 0.35 s between starts (about 171 a minute), 5 s after any API
  call that took over 1 s, and backs off on 429 and 5xx.

## 5. EventStreams `page-links-change`

[EventStreams HTTP Service](https://wikitech.wikimedia.org/wiki/Event_Platform/EventStreams_HTTP_Service)
(revision 2450267) and the stream's
[schema](https://schema.wikimedia.org/repositories/primary/jsonschema/mediawiki/page/links-change/latest.yaml)
(`/mediawiki/page/links-change/1.0.0`): each event names the page (`page_id`,
`page_namespace`, `page_title`), `rev_id` ("The head revision of the page at the time of this
event."), the time (`meta.dt`), and `added_links` and `removed_links`, each a list of `{link,
external}` ("Whether link is external"). Replay: "a `since` query parameter can be provided in
the stream URL", but "The stream history is not kept indefinitely. Depending on the stream
configuration, there will likely be between 7 and 31 days of history available." The service
"is intended for use by small scale external tool developers"; connections close after 15
minutes. The event also carries a `performer` object (a user name or IP address, user id and
groups): the project drops it on reading and keeps nothing from it.

A 30-second sample on 4 December 2026 had 445 events, all with `rev_id`, listing 908 external
links added and 118 removed (about 1 MB of data). When a change comes from a template or a
maintenance job, `rev_id` is the page's latest revision, not the edit that caused it. The
stream is a candidate for exact dates from the day a listener starts; it cannot fill the past.

## 6. The Pageviews API

[Analytics API access policy](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html):
"Data provided by the API is available under the CC0 1.0 license"; "The API requires an HTTP
User-Agent header for all requests."; "To stay within a safe request rate, wait for each
request to finish before sending another request." Per-article daily data starts on 1 July
2015 ([reference](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/reference/page-views.html)).
The agent `user` excludes self-identified bots (`spider`) and other `automated` traffic. The
project keeps Analytics calls at most 60 a minute.

## 7. Wikimedia Enterprise (read only)

[Meta, Wikimedia Enterprise](https://meta.wikimedia.org/wiki/Wikimedia_Enterprise) (revision
31362761) offers whole-project dumps "updated monthly on a free account", single-article
requests (50,000 a month free, per the [pricing page](https://enterprise.wikimedia.com/pricing/))
and a realtime stream (paid). A free account means accepting the [API License
Agreement](https://enterprise.wikimedia.com/terms/) (last updated 9 April 2026): a "limited and
revocable license ... on a trial basis", no "substitute or similar service", and a duty to keep
content updated. The ledger does not need it: the link tables and page views are public.

## 8. The guideline of 20 March 2026 (English Wikipedia)

English Wikipedia's guideline on AI-written text is
[Wikipedia:Writing articles with large language models](https://en.wikipedia.org/wiki/Wikipedia:Writing_articles_with_large_language_models)
(shortcut WP:NEWLLM; page id 81420154). [Wikipedia:Artificial
intelligence](https://en.wikipedia.org/wiki/Wikipedia:Artificial_intelligence) (page id
72578260) is an information page that summarises it; it was updated the same day.

| page | before | the change | end of 20 March | read on 4 Dec |
|---|---|---|---|---|
| Writing articles with large language models | [1343847249](https://en.wikipedia.org/w/index.php?oldid=1343847249) (16 Mar 2026, 19:24 UTC) | [1344380493](https://en.wikipedia.org/w/index.php?oldid=1344380493) (20 Mar 2026, 02:43 UTC, +516 bytes) | [1344519538](https://en.wikipedia.org/w/index.php?oldid=1344519538) (23:20 UTC) | 1389063595 |
| Artificial intelligence (information page) | [1344209190](https://en.wikipedia.org/w/index.php?oldid=1344209190) (19 Mar 2026, 01:08 UTC) | 1344441225 to 1344446085 (20 Mar 2026, 13:35 to 14:12 UTC) | [1344446085](https://en.wikipedia.org/w/index.php?oldid=1344446085) | 1387395677 |

[The diff](https://en.wikipedia.org/w/index.php?diff=1344519538&oldid=1343847249). The changed
sentence, before:

> Large language models should not be used to generate new Wikipedia articles from scratch.

After:

> For this reason, the use of LLMs to generate or rewrite article content is prohibited, save
> for the exceptions given below.

The exceptions are suggested copyedits of one's own writing and translation under
[Wikipedia:LLM-assisted translation](https://en.wikipedia.org/wiki/Wikipedia:LLM-assisted_translation).
Revision 1344385707 (03:28 UTC) removed the "under discussion" banner. The information page
now reads "Consensus to replace the text of WP:NEWLLM with that of WP:Writing articles with large
language models/March 2026 proposal". The guideline is a guideline, not a policy.

**The vote, as reported by others** (not counted by this project):

- GIGAZINE, 27 March 2026,
  [gigazine.net/gsc_news/en/20260327-wikipedia-llm-article-text-ban](https://gigazine.net/gsc_news/en/20260327-wikipedia-llm-article-text-ban):
  "discussions and voting closed on March 20, 2026. The voting results showed 44 votes in favor
  and 2 against, indicating 'clear and strong support.'"
- MediaNama, 26 March 2026,
  [medianama.com/2026/03/223-english-wikipedia-bans-ai-generated-text-allows-limited-use-copyediting-translation/](https://www.medianama.com/2026/03/223-english-wikipedia-bans-ai-generated-text-allows-limited-use-copyediting-translation/):
  "The policy passed a Request for Comment (RfC) with 44 votes in favour and two opposed; it
  closed on 20 March 2026."
- The Signpost, 21 April 2026, [News and
  notes](https://en.wikipedia.org/wiki/Wikipedia:Wikipedia_Signpost/2026-04-21/News_and_notes)
  (revision 1355495260), wiki links removed: "on March 20 English Wikipedia officially updated
  their guideline on writing articles with large language models, effectively banning the use
  of LLMs to write or expand articles, bar a few exceptions."

The project did not count the vote; the figure is the two reports'.
