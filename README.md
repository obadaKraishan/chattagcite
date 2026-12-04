# ChatTagCite

ChatTagCite will be a monthly, multilingual ledger of Wikipedia citations whose links carry a
chatbot's tracking tag: `utm_source=chatgpt.com` or `utm_source=openai` (ChatGPT) and
`utm_source=copilot.com` (Copilot). For each such link it will record when it appeared, when and
how it was removed, the site it points to, and how many people read the article in the
meantime, across Wikipedia's language editions.

**Work in progress: nothing is released yet.**

## Who it is for
- Researchers who study Wikipedia, its sourcing and the spread of AI tools.
- Wikipedia editors who look after citations.
- Journalists and teachers who want counts rather than single examples.

## What it is not
- **A tag is a trace, not proof of authorship.** A tracking tag shows that a link passed through
  a chatbot's interface. It does not show who added the link, or that any text was written by
  AI.
- It holds no data about people: no usernames, user ids or IP addresses.
- It does not edit Wikipedia, and it does not copy article text. It records links, page and
  revision identifiers, dates, edit tags and counts.

## Independence
ChatTagCite is an independent research project. It is not affiliated with or endorsed by the
Wikimedia Foundation or any AI company. Wikipedia is a trademark of the Wikimedia Foundation;
the name is used here only to describe the data.

## Documents
- [Sources and terms](docs/sources.md): the dumps, the APIs, their rules, and the guideline of
  20 March 2026.
- [Prior art](docs/prior-art.md): what exists already, and what it cannot do.
- [Patterns](docs/patterns.md): the tags and their variants.
- [Schema](docs/schema.md) and [method](docs/method.md): the tables, the keys, the dates and
  the limits.

## Development
```bash
uv sync
uv run pytest
```

## License
The code is licensed under the Apache License 2.0 (see [LICENSE](LICENSE)). The data will be
released under CC0 1.0; please cite them (see [CITATION.cff](CITATION.cff)).
