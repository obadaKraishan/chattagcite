# ChatTagCite

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24893999.svg)](https://doi.org/10.5281/zenodo.24893999)

ChatTagCite is a monthly, multilingual ledger of Wikipedia citations whose links carry a
chatbot's tracking tag: `utm_source=chatgpt.com` or `utm_source=openai` (ChatGPT),
`utm_source=copilot.com` (Copilot) and a few probes. For each such link it records when it
appeared and when and how it was removed, the site it points to, and how many people read the
article in the meantime, in every Wikipedia language edition that the monthly dumps cover.

**A tracking tag shows that a link passed through a chatbot's interface. It does not show who
added the link, or that any text was written by AI.**

## The data
Version 0.1.0 (6 December 2026) is published on Hugging Face, `obadakr/chattagcite`
(https://huggingface.co/datasets/obadakr/chattagcite, tag `v0.1.0`), with a copy on Kaggle
(https://www.kaggle.com/datasets/obadakraishan/chattagcite), under CC0 1.0. It covers the monthly
dumps from 1 March to 1 December 2026; a new patch version comes each month on Hugging Face.
Start with `00_start_here.csv`: one row per tagged link in an article, which opens in a
spreadsheet. The data card describes every table, what
each removal type means, how good the types are, and what is counted but never listed.

```python
from datasets import load_dataset

links = load_dataset("obadakr/chattagcite", "links", split="train")
```

## Who it is for
- Researchers who study Wikipedia, its sourcing and the spread of AI tools.
- Wikipedia editors who look after citations.
- Journalists and teachers who want counts rather than single examples.

## What it is not
- **A tag is a trace, not proof of authorship.** It does not show who added a link.
- It holds no data about people: no usernames, user ids or IP addresses. Links on user and
  project pages, and links that point at such pages, are counted, never listed.
- It does not edit Wikipedia, and it does not copy article text. It records links, page
  identifiers, titles, dates (UTC days), removal types and counts.
- No language model produced any value: every value is extracted by rule from Wikimedia's
  public data.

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
- [The data card of 0.1.0](docs/data-card.md), as published on Hugging Face.
- [Publishing](docs/publish.md): versions, the monthly update, and what is checked before a
  monthly version is merged.

## The code
`src/chattagcite/` reads the dumps (`sqldump.py`, `backfill.py`), builds and validates the
tables (`tables.py`, `models.py`), follows each link's history (`linkhistory.py`,
`history.py`), keeps people out (`privacy.py`), replays EventStreams (`streamjob.py`), and builds
and checks a release (`release.py`, `card.py`, `cover.py`). Every request to Wikimedia goes
through `http.py`: one at a time, paced, logged, with a project User-Agent.

```bash
uv sync
uv run pytest
uv run python -m chattagcite.release build --version X.Y.Z   # then: release check
```

## License
The code is licensed under the Apache License 2.0 (see [LICENSE](LICENSE) and
[NOTICE](NOTICE)). The data are released under CC0 1.0; please cite them (see
[CITATION.cff](CITATION.cff)).

The code and documents of each release are archived on Zenodo:
<https://doi.org/10.5281/zenodo.24893999> (all versions; 0.1.0 is <https://doi.org/10.5281/zenodo.24894000>).
