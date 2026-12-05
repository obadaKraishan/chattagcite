"""The history search and the removal types, on synthetic revisions (no real page text)."""

from typing import Any

import pytest

from chattagcite import history

URL = "https://news.example.org/story/123?utm_source=chatgpt.com"


class FakeClient:
    """Serves revision lists and texts from dicts; records the calls."""

    def __init__(self, revs: list[dict], texts: dict[int, str | None]) -> None:
        self.revs, self.texts = revs, texts
        self.calls: list[dict] = []

    def action(self, host: str, params: dict) -> Any:
        self.calls.append(params)
        if "revids" in params:
            ids = [int(x) for x in params["revids"].split("|")]
            revs = []
            for i in ids:
                main: dict = {"content": self.texts[i]}
                if self.texts[i] is None:
                    main = {"texthidden": True}
                revs.append({"revid": i, "slots": {"main": main}})
            return {"query": {"pages": [{"revisions": revs}]}}
        if "rvcontinue" not in params:
            return {
                "query": {"pages": [{"revisions": self.revs[:2]}]},
                "continue": {"rvcontinue": "x", "continue": "||"},
            }
        return {"query": {"pages": [{"revisions": self.revs[2:]}]}}


def test_list_revisions_follows_continue_and_asks_no_user() -> None:
    revs = [
        {
            "revid": i,
            "parentid": i - 1,
            "timestamp": f"2026-0{i}-01T00:00:00Z",
            "size": 100 * i,
            "tags": ["mw-undo"] if i == 3 else [],
            "sha1": f"h{i}",
        }
        for i in range(1, 5)
    ]
    c = FakeClient(revs, {})
    out, calls = history.list_revisions(c, "fy.wikipedia.org", 7, "2024-01-01", "2026-12-01")
    assert calls == 2 and [r.revid for r in out] == [1, 2, 3, 4]
    assert out[0].delta is None and out[1].delta == 100 and out[2].tags == ("mw-undo",)
    assert "user" not in c.calls[0]["rvprop"]


def test_contents_and_has_link() -> None:
    c = FakeClient([], {1: "x " + URL + " y", 2: None, 3: "nothing"})
    texts = history.contents(c, "h", [1, 2, 3])
    assert history.has_link(texts[1], URL) is True
    assert history.has_link(texts[2], URL) is None
    assert history.has_link(texts[3], URL) is False
    amp = "https://e.org/a?b=1&utm_source=chatgpt.com"
    assert history.has_link("url=https://e.org/a?b=1&amp;utm_source=chatgpt.com", amp)
    short = "https://e.org/?utm_source=chatgpt.com"
    assert history.needles(short)[0] == "e.org/?utm_source=chatgpt.com"


@pytest.mark.parametrize("first_true", [0, 1, 5, 37, 99])
def test_kary_search_finds_first_true(first_true: int) -> None:
    calls = []

    def probe(idx: list[int]) -> dict[int, bool | None]:
        calls.append(idx)
        assert len(idx) <= 8
        return {i: i >= first_true for i in idx}

    found, rounds = history.kary_search(100, probe, k=8)
    assert found == first_true
    assert rounds == len(calls) <= 4


def test_kary_search_unknown_and_single() -> None:
    assert history.kary_search(10, lambda idx: dict.fromkeys(idx), k=4) == (None, 1)
    assert history.kary_search(1, lambda idx: {}, k=4) == (0, 0)


def _rev(tags: tuple[str, ...] = (), sha1: str = "s") -> history.Rev:
    return history.Rev(9, 8, "2026-06-01T00:00:00Z", 10, -5, tags, sha1)


def test_removal_types() -> None:
    before = f"== A ==\ntext {URL}\n== B ==\nmore"
    assert history.removal_type(before, None, URL, _rev()) == "unknown"
    stripped = before.replace("?utm_source=chatgpt.com", "")
    assert history.removal_type(before, stripped, URL, _rev()) == "tag_stripped"
    gone = "== A ==\ntext\n== B ==\nmore"
    assert history.removal_type(before, gone, URL, _rev(("mw-rollback",))) == "revert"
    assert history.removal_type(before, gone, URL, _rev(sha1="p"), "p") == "revert"
    assert history.removal_type(before, "#REDIRECT [[X]]", URL, _rev()) == "article_redirected"
    assert history.removal_type(before, "== B ==\nmore", URL, _rev()) == "section_removed"
    assert history.removal_type(before, gone, URL, _rev()) == "citation_removed"


def test_paragraph_list_and_order_rules() -> None:
    rev = _rev()
    para = (
        "Intro line that stays.\n\nThe river floods every spring and the town built a long "
        f"wall in 1890.<ref>{{{{cite web |url={URL} |title=X}}}}</ref>\n\nNext paragraph stays."
    )
    ref_only = para.replace(f"<ref>{{{{cite web |url={URL} |title=X}}}}</ref>", "")
    no_para = "Intro line that stays.\n\nNext paragraph stays."
    assert history.removal_type(para, ref_only, URL, rev) == "citation_removed"
    assert history.removal_type(para, no_para, URL, rev) == "section_removed"
    # a copy-edit of the sentence with the citation gone still keeps the text around it
    edited = ref_only.replace("long wall", "long stone wall")
    assert history.removal_type(para, edited, URL, rev) == "citation_removed"
    # one item of a list goes; the list stays
    items = f"== Links ==\n* [{URL} One]\n* [https://b.org/two Two]\n* [https://c.org/3 Three]"
    one_gone = "== Links ==\n* [https://b.org/two Two]\n* [https://c.org/3 Three]"
    assert history.removal_type(items, one_gone, URL, rev) == "citation_removed"
    # the whole list goes (its heading stays)
    assert history.removal_type(items, "== Links ==\n", URL, rev) == "section_removed"
    # a redirect comes before a revert; any earlier version's hash is a revert
    tagged = history.Rev(9, 8, "2026-06-01T00:00:00Z", 10, -5, ("mw-undo",), "s")
    assert history.removal_type(para, "#REDIRECT [[Y]]", URL, tagged) == "article_redirected"
    old = history.Rev(9, 8, "2026-06-01T00:00:00Z", 10, -5, (), "h3")
    assert history.removal_type(para, no_para, URL, old, None, frozenset({"h3"})) == "revert"


def test_containment_keeps_an_expanded_or_rewritten_paragraph() -> None:
    rev = _rev()
    old = (
        "The bridge opened in 1932 after four years of work and carried the main road across "
        f"the valley.<ref>{{{{cite web |url={URL}}}}}</ref>"
    )
    expanded = (
        "The bridge, designed by a regional office, opened in 1932 after four years of work "
        "and carried the main road across the wide valley until a new crossing was built in "
        "1988.<ref>{{cite book |title=Bridges}}</ref>"
    )
    before = f"Intro.\n\n{old}\n\nNext."
    assert history.removal_type(before, f"Intro.\n\n{expanded}\n\nNext.", URL, rev) == (
        "citation_removed"
    )
    rewritten = "A ferry served the valley for decades before any fixed crossing existed there."
    assert history.removal_type(before, f"Intro.\n\n{rewritten}\n\nNext.", URL, rev) == (
        "section_removed"
    )
    assert history.containment("a b c d e", "x a b y c d z e") == 1.0
    assert history.containment("a b c d e", "e d c b a") == 0.2
    assert history.containment("", "a") == 0.0
    # Chinese, Japanese and Korean text is compared character by character
    assert history.words("橋は1932年に開通した") == [
        "橋",
        "は",
        "1932",
        "年",
        "に",
        "開",
        "通",
        "し",
        "た",
    ]
    assert history.containment("大桥于1932年通车", "这座大桥于1932年正式通车") == 1.0


def test_a_multiline_reference_is_the_citation() -> None:
    rev = _rev()
    ref = (
        "<ref>Sources:\n# [https://a.org/1?utm_source=chatgpt.com One]\n"
        f"# [{URL} Two]\n# [https://c.org/3?utm_source=chatgpt.com Three]\n</ref>"
    )
    before = f"== Early life ==\nShe was born in the north of the country in 1901.{ref} More.\n"
    after = "== Early life ==\nShe was born in the north of the country in 1901. More.\n"
    assert history.removal_type(before, after, URL, rev) == "citation_removed"
    # the sentence went with its reference: a removed paragraph
    gone = "== Early life ==\nShe grew up abroad and returned later in life.\n"
    assert history.removal_type(before, gone, URL, rev) == "section_removed"
    # a list in the text (not in a reference) that goes as a whole is still a section
    items = f"== Links ==\n* [{URL} One]\n* [https://b.org/two Two]\n* [https://c.org/3 Three]"
    assert history.removal_type(items, "== Links ==\n", URL, rev) == "section_removed"
