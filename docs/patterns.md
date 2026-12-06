# Patterns

Status: as used in release 0.1.0 (6 December 2026). A parameter is listed only with a source;
none is guessed.

> A tracking tag shows that a link passed through a chatbot's interface. It does not show who
> added the link, or that any text was written by AI.

## The three core tags (every edition)

| `tag` | the text in a URL | chatbot | documented by | when |
|---|---|---|---|---|
| `chatgpt` | `utm_source=chatgpt.com` | ChatGPT | OpenAI's own examples: its Cookbook "Web Search and States with Responses API" (11 March 2025) shows `url_citation` links ending in `?utm_source=chatgpt.com`; English Wikipedia's Signs of AI writing; [T387903](https://phabricator.wikimedia.org/T387903) (March 2025: through the web-search tool only) | ChatGPT search opened on 31 October 2024; the HumanizeMy.ai census found no tagged document before December 2024; the oldest addition in our sample is January 2025. Trade press reported the tag missing for some days from about 9 October 2026, then back on 15 October ("It was a bug") |
| `openai` | `utm_source=openai` | ChatGPT | Signs of AI writing ("ChatGPT may add ..."); Cite Unseen; German filter 453; Wikimedia's own page-view sample of 16 September 2025 (T406531) | no vendor source found; which feature adds it is unknown |
| `copilot` | `utm_source=copilot.com` | Microsoft Copilot | Signs of AI writing; Cite Unseen; English filter 1346 (added to the filter on 13 January 2026) | no vendor source found; T387903 saw no Copilot tags in March 2025 |

An OpenAI help page ("Publishers and Developers - FAQ") is reported to say that ChatGPT adds
`utm_source=chatgpt.com` to referral URLs; the page could not be read by script (it served
another article) and is listed for a reading by hand.

## The probes (the 20 largest editions)

| `tag` | the text | chatbot | source | found on 4 December 2026 |
|---|---|---|---|---|
| `perplexity` | `utm_source=perplexity` | Perplexity | Cite Unseen; Wikimedia's page-view sample of 16 September 2025 (T406531). Seer Interactive and Suff Digital (2026) found Perplexity's links untagged, so the origin is unclear | 148 articles in 11 editions (English 49, Spanish 42) |
| `perplexity_ai` | `utm_source=perplexity.ai` | Perplexity | Cite Unseen | 0 |
| `gemini` | `utm_source=gemini` | Google Gemini | Search Engine Journal (1 October 2026), Search Engine Roundtable (30 October 2026: tags from early September to about 28 September 2026), Suff Digital (97.3% of Gemini's links on 23 September 2026) | 54 articles in 10 editions (English 28) |
| `gemini_google` | `utm_source=gemini.google.com` | Google Gemini | Cite Unseen | 0 |
| `claude` | `utm_source=claude.ai` | Claude | Cite Unseen only; Anthropic's help pages and Seer Interactive name no tag | 0 |
| `copilot_microsoft` | `utm_source=copilot.microsoft.com` | Copilot | Cite Unseen only | 0 |

Cite Unseen also lists `referrer=grok.com` (Grok), `ref=perplexity`, `source=perplexity`,
`form=chatgpt`, `ocid=bingcopilot`, `utm_source=bing.com`, `utm_source=edgepilot.com`,
`utm_source=m365.cloud.microsoft`, `utm_source=meta.ai`, `utm_source=you.com` and
`utm_source=bard.google.com`. They are candidates for later probes. `utm_source=bing.com` is
not specific to a chatbot.

## Variants

The matcher ignores letter case and accepts a tag:

- after `?` (`first_param`), after `&` or `;` (`later_param`), or after `#` (`fragment`);
- percent-encoded inside another URL, as `%3Futm_source%3Dchatgpt.com` (`nested`), as in
  redirect links (`google.com/url?q=...`);
- inside an archive copy, such as
  `https://web.archive.org/web/2025.../https://example.com/?utm_source=chatgpt.com`
  (`wrapper = archive`), or on an AMP page (`wrapper = amp`).

A value must end at a parameter boundary: `utm_source=openai.com` is not `utm_source=openai`.

Measured on 4 December 2026:

- **English, by search:** `insource:"utm_source=chatgpt.com"` found 3,168 articles; the regular
  expression `utm_source=chatgpt\.com` (case-sensitive) inside that set found 3,164, and the
  same with `/i` also 3,164, so there were no upper-case variants. 6 articles held the
  percent-encoded form `utm_source%3Dchatgpt.com`, and 51 held an archive copy
  (`archive.org`, `archive.today`, `archive.ph` or `archive.is`) of a tagged URL.
- **In the dumps of 1 December 2026** (Frisian, Kyrgyz, Slovenian: 394 tagged links): 362 after
  `?`, 30 after `&`, 1 in a fragment, 1 nested; 5 archive copies, 1 AMP page; every tag in lower
  case.

## How the phrase search and the dump differ

`insource:"utm_source=chatgpt.com"` matches the words `utm_source` and `chatgpt.com` next to
each other in an article's source, ignoring punctuation and case. It counts articles, not links;
it sees text in comments that is never rendered; it misses links that templates add; and it
does not match the percent-encoded form. The dump lists rendered links, one row per distinct URL
per page.
