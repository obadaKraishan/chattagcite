"""The page-level history search on invented histories (no real page text)."""

import json
from typing import Any

from chattagcite import history, linkhistory
from chattagcite.linkhistory import Task

URL = "https://news.example.org/story/123?utm_source=chatgpt.com"
URL2 = "https://other.example.net/a/b/c?x=1&utm_source=chatgpt.com"


def ts(i: int) -> str:
    return f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}T12:00:00Z"


class FakeWiki:
    """One page's revisions: ``texts[i]`` is revision i's text (None: hidden), at ts(i)."""

    def __init__(
        self,
        texts: list[str | None],
        tags: dict[int, tuple[str, ...]] | None = None,
        missing: bool = False,
        page_size: int = 3,
        content_page: int = 50,
        times: list[str] | None = None,
        summaries: dict[int, str | None] | None = None,
    ) -> None:
        self.summaries = summaries or {}
        self.texts, self.tags, self.missing = texts, tags or {}, missing
        self.times = times or [ts(i) for i in range(len(texts))]
        self.page_size, self.content_page = page_size, content_page
        self.calls: list[dict] = []

    def rev(self, i: int) -> dict[str, Any]:
        text = self.texts[i]
        return {
            "revid": 1000 + i,
            "parentid": 999 + i if i else 0,
            "timestamp": self.times[i],
            "size": len(text or "") + 1,
            "tags": list(self.tags.get(i, ())),
            "sha1": f"h{hash(text)}",
        }

    def action(self, host: str, params: dict) -> Any:
        self.calls.append(params)
        props = params.get("rvprop", "").split("|")
        assert "user" not in props and "userid" not in props
        if "comment" in props:  # only the removing revisions' summaries, by revision id
            assert params["rvprop"] == "ids|tags|comment" and "revids" in params
        if self.missing:
            return {
                "query": {"pages": [{"pageid": int(params.get("pageids", 0)), "missing": True}]}
            }
        if params.get("meta") == "allmessages":
            assert params.get("uselang") == "content"
            return {
                "query": {
                    "allmessages": [
                        {"name": "undo-summary", "content": "Zundid edit $1 by [[User:$2|$2]]"},
                        {"name": "revertpage-anon", "missing": True},
                    ]
                }
            }
        if "revids" in params and "comment" in params.get("rvprop", ""):
            assert params["rvprop"] == "ids|tags|comment"
            revs = []
            for x in params["revids"].split("|"):
                text = self.summaries.get(int(x) - 1000, "")
                r = {"revid": int(x), "tags": []}
                r.update({"commenthidden": True} if text is None else {"comment": text})
                revs.append(r)
            return {"query": {"pages": [{"revisions": revs}]}}
        if "revids" in params:
            ids = [int(x) - 1000 for x in params["revids"].split("|")]
            skip = int(params.get("rvcontinue", 0))
            out = []
            for i in ids[skip : skip + self.content_page]:
                main = {"texthidden": True} if self.texts[i] is None else {"content": self.texts[i]}
                out.append({"revid": 1000 + i, "parentid": 999 + i, "slots": {"main": main}})
            data: dict[str, Any] = {"query": {"pages": [{"revisions": out}]}}
            if skip + self.content_page < len(ids):
                data["continue"] = {"rvcontinue": str(skip + self.content_page)}
            return data
        lo, hi = params["rvstart"], params["rvend"]
        idx = [i for i in range(len(self.texts)) if lo <= self.times[i] <= hi]
        skip = int(params.get("rvcontinue", 0))
        chunk = idx[skip : skip + self.page_size]
        data = {"query": {"pages": [{"revisions": [self.rev(i) for i in chunk]}]}}
        if skip + self.page_size < len(idx):
            data["continue"] = {"rvcontinue": str(skip + self.page_size), "continue": "||"}
        return data


def page_texts(n: int, add: int, remove: int | None = None, url: str = URL) -> list[str | None]:
    out: list[str | None] = []
    for i in range(n):
        body = f"== A ==\nrev {i}\n== B ==\nmore"
        if i >= add and (remove is None or i < remove):
            body = f"== A ==\nrev {i} <ref>{url}</ref>\n== B ==\nmore"
        out.append(body)
    return out


def task(**kw: Any) -> Task:
    base = {"key": "k", "url": URL, "add_start": ts(0), "add_end": ts(29)}
    base.update(kw)
    return Task(**base)


def test_adding_revision_found_and_counted() -> None:
    wiki = FakeWiki(page_texts(30, add=17))
    c = linkhistory.Counting(wiki)
    [res] = linkhistory.run_page(c, "xx", 5, [task()])
    assert res.add_status == "found" and res.added_rev == 1017 and res.added_at == ts(17)
    assert res.remove_status == "" and res.revisions == 30
    assert c.calls == len(wiki.calls) <= 10 + 4  # listing pages, then a few content calls


def test_created_with_link_and_link_absent_at_the_end() -> None:
    [res] = linkhistory.run_page(FakeWiki(page_texts(10, add=0)), "xx", 5, [task()])
    assert res.add_status == "created_with_link" and res.added_rev == 1000
    [res] = linkhistory.run_page(FakeWiki(page_texts(10, add=99)), "xx", 5, [task()])
    assert res.add_status == "not_in_source"


def test_removal_found_and_typed() -> None:
    texts = page_texts(40, add=8, remove=21)
    [res] = linkhistory.run_page(
        FakeWiki(texts), "xx", 5, [task(add_end=ts(15), gone=True, remove_end=ts(39))]
    )
    assert (res.added_rev, res.removed_rev) == (1008, 1021)
    assert res.remove_status == "found" and res.removal_type == "citation_removed"
    # the tag was stripped: the same address stays without it
    texts = page_texts(40, add=8, remove=21)
    for i in range(21, 40):
        texts[i] = f"== A ==\nrev {i} <ref>{history.patterns.strip_tag(URL)}</ref>\n== B ==\nmore"
    [res] = linkhistory.run_page(
        FakeWiki(texts), "xx", 5, [task(add_end=ts(15), gone=True, remove_end=ts(39))]
    )
    assert res.removal_type == "tag_stripped"
    # a revert, by its edit tag
    [res] = linkhistory.run_page(
        FakeWiki(page_texts(40, add=8, remove=21), tags={21: ("mw-undo",)}),
        "xx",
        5,
        [task(add_end=ts(15), gone=True, remove_end=ts(39))],
    )
    assert res.removal_type == "revert" and res.removed_tags == "mw-undo"
    # a redirect, in another language
    texts = page_texts(40, add=8, remove=21)
    texts[21:] = ["#ПЕРЕНАПРАВЛЕНИЕ [[Другая статья]]"] * 19
    [res] = linkhistory.run_page(
        FakeWiki(texts), "xx", 5, [task(add_end=ts(15), gone=True, remove_end=ts(39))]
    )
    assert res.removal_type == "article_redirected"


def test_missing_page_hidden_text_and_still_in_source() -> None:
    [res] = linkhistory.run_page(
        FakeWiki(page_texts(5, add=1), missing=True), "xx", 5, [task(gone=True, remove_end=ts(9))]
    )
    assert res.add_status == "page_missing" and res.removal_type == "article_deleted"
    texts = page_texts(30, add=17)
    texts[29] = None
    [res] = linkhistory.run_page(FakeWiki(texts), "xx", 5, [task()])
    assert res.add_status == "hidden_text"
    [res] = linkhistory.run_page(
        FakeWiki(page_texts(30, add=3)),
        "xx",
        5,
        [task(add_end=ts(10), gone=True, remove_end=ts(29))],
    )
    assert res.remove_status == "still_in_source" and res.removal_type == "unknown"


def test_search_goes_back_when_already_there() -> None:
    # the window starts at revision 20, but the link was added at revision 6 (a draft moved)
    wiki = FakeWiki(page_texts(30, add=6))
    [res] = linkhistory.run_page(wiki, "xx", 5, [task(add_start=ts(20))])
    assert res.add_status == "found" and res.added_rev == 1006
    assert any(p.get("rvend") == ts(20) for p in wiki.calls)  # it listed older revisions


def test_known_adding_revision_from_the_filter_route() -> None:
    wiki = FakeWiki(page_texts(30, add=4, remove=9))
    t = task(add_start=ts(4), add_end=ts(4), gone=True, remove_end=ts(20), known_add_rev=1004)
    [res] = linkhistory.run_page(wiki, "xx", 5, [t])
    assert res.add_status == "filter_route" and res.removed_rev == 1009
    t = task(add_start=ts(4), add_end=ts(4), gone=True, remove_end=ts(20), known_add_rev=77)
    [res] = linkhistory.run_page(FakeWiki(page_texts(30, add=4)), "xx", 5, [t])
    assert res.add_status == "add_rev_not_listed" and res.remove_status == "skipped"


def test_links_of_one_page_share_texts() -> None:
    texts = page_texts(60, add=20)
    texts = [
        t.replace("more", f"more <ref>{URL2}</ref>") if i >= 20 else t for i, t in enumerate(texts)
    ]
    one = FakeWiki(list(texts))
    linkhistory.run_page(one, "xx", 5, [task(add_end=ts(59))])
    both = FakeWiki(list(texts))
    res = linkhistory.run_page(
        both, "xx", 5, [task(add_end=ts(59)), task(key="k2", url=URL2, add_end=ts(59))]
    )
    assert [r.added_rev for r in res] == [1020, 1020]
    assert len(both.calls) == len(one.calls)  # the second link costs nothing


def test_k_follows_page_size_and_content_continues() -> None:
    big = page_texts(30, add=12)
    big = [t + "x" * 600_000 for t in big]
    wiki = FakeWiki(big, content_page=1)
    [res] = linkhistory.run_page(wiki, "xx", 5, [task()])
    assert res.added_rev == 1012
    assert linkhistory.choose_k(linkhistory.list_revisions(wiki, "xx", 5, ts(0), ts(29))[0]) == 2
    contents = [c for c in wiki.calls if "revids" in c]
    assert max(len(c["revids"].split("|")) for c in contents) <= 2
    assert any("rvcontinue" in c for c in contents)


def test_no_revisions_and_nothing_after_the_adding_one() -> None:
    [res] = linkhistory.run_page(
        FakeWiki(page_texts(3, add=0)), "xx", 5, [task(add_start=ts(5), add_end=ts(9))]
    )
    assert res.add_status in ("no_revisions", "created_with_link")
    [res] = linkhistory.run_page(
        FakeWiki(page_texts(5, add=4)), "xx", 5, [task(add_end=ts(4), gone=True, remove_end=ts(4))]
    )
    assert res.add_status == "found" and res.remove_status == "no_revision_after"


def test_removal_type_rules_for_bases_and_redirects() -> None:
    rev = history.Rev(9, 8, ts(9), 10, -5, (), "s")
    before = f"a <ref>{URL}</ref> b <ref>https://news.example.org/story/123</ref>"
    after = "a b <ref>https://news.example.org/story/123</ref>"
    assert history.removal_type(before, after, URL, rev) == "citation_removed"
    after2 = "a <ref>https://www.news.example.org/story/123?ref=x</ref> b"
    assert history.removal_type(f"a <ref>{URL}</ref> b", after2, URL, rev) == "tag_stripped"
    assert history.removal_type(before, "#WEITERLEITUNG [[Ziel]]", URL, rev) == (
        "article_redirected"
    )
    assert history.base_needle("https://e.org/?utm_source=chatgpt.com") is None
    rev_tagged = history.Rev(9, 8, ts(9), 10, -5, ("mw-manual-revert",), "s")
    stripped_after = f"a <ref>{history.patterns.strip_tag(URL)}</ref> b"
    assert history.removal_type(f"a <ref>{URL}</ref> b", stripped_after, URL, rev_tagged) == (
        "revert"
    )
    assert history.has_link("x news.example.org/story/123?utm_source=chatgpt.com", URL)
    enc = "https://e.org/%C3%A9t%C3%A9/page?utm_source=chatgpt.com"
    assert history.has_link("see https://e.org/été/page?utm_source=chatgpt.com", enc)


def test_adding_edit_first_in_the_window_with_an_older_parent() -> None:
    # revisions 0-4 are from 2021, before EARLIEST; revision 5 (2025) adds the link
    times = [f"2021-0{i + 1}-01T00:00:00Z" for i in range(5)] + [
        f"2025-0{i + 1}-01T00:00:00Z" for i in range(5)
    ]
    wiki = FakeWiki(page_texts(10, add=5), times=times)
    t = task(add_start=linkhistory.EARLIEST, add_end="2025-12-31T00:00:00Z")
    [res] = linkhistory.run_page(wiki, "xx", 5, [t])
    assert res.add_status == "found" and res.added_rev == 1005
    # present in the parent too: older than EARLIEST
    wiki = FakeWiki(page_texts(10, add=2), times=times)
    [res] = linkhistory.run_page(wiki, "xx", 5, [t])
    assert res.add_status == "added_before_earliest"


def test_removing_edit_summaries_give_reverts_and_are_not_kept(tmp_path) -> None:
    cache = tmp_path / "phrases.json"
    summaries = linkhistory.Summaries(cache)
    gone = task(add_end=ts(15), gone=True, remove_end=ts(39))
    for summary, expect, flag in (
        ("rv unsourced", "revert", True),
        ("Zundid edit 1021 by Someone", "revert", True),
        ("Zundid edit, then a copyedit", "citation_removed", False),
        ("copyedit", "citation_removed", False),
        (None, "citation_removed", None),
    ):
        wiki = FakeWiki(page_texts(40, add=8, remove=21), summaries={21: summary})
        [res] = linkhistory.run_page(wiki, "xx", 5, [gone], summaries)
        assert (res.removal_type, res.summary_revert) == (expect, flag)
        asked = [c for c in wiki.calls if "comment" in c.get("rvprop", "")]
        assert all(c["revids"] == "1021" for c in asked)  # the removing revision only
        assert all("user" not in c.get("rvprop", "") for c in wiki.calls)
        if summary:
            assert summary not in json.dumps(res.as_dict())
    assert json.loads(cache.read_text()) == {"xx": [["Zundid edit", "by"]]}  # not summaries
    # a link still present asks for no summary
    wiki = FakeWiki(page_texts(30, add=17))
    linkhistory.run_page(wiki, "xx", 5, [task()], linkhistory.Summaries())
    assert not [c for c in wiki.calls if "comment" in c.get("rvprop", "") or c.get("meta")]


def test_revert_words_and_message_phrases() -> None:
    assert history.summary_says_revert("Reverted 2 edits by X (talk) to last revision") is True
    assert history.summary_says_revert("rvv") is True
    assert history.summary_says_revert("Restored the lead") is True
    assert history.summary_says_revert("Rolled back") is True
    assert history.summary_says_revert("removed dead link; driver update") is False
    assert history.summary_says_revert("copyedit", [["vorige", "versie"]]) is False
    for yes in (
        "Replaced the lead with prev rev",
        "back to previous revision",
        "restored previous version",
        "prev. version",
        "previous revisions were better",
    ):
        assert history.summary_says_revert(yes) is True, yes
    for no in ("previously reviewed", "previous reviewer's comments", "prevent vandalism"):
        assert history.summary_says_revert(no) is False, no
    # an edition's message: every literal part, in order (one common word is not enough)
    parts = history.message_parts("Отмена {{GENDER:$2|правки}} $1, сделанной [[User:$2|$2]]")
    assert parts == ["Отмена", "сделанной"]
    assert history.summary_says_revert("Отмена правки 123, сделанной кем-то", [parts]) is True
    assert history.summary_says_revert("мелкие правки", [parts, ["правки"]][:1]) is False
    assert history.summary_says_revert("сделанной отмена", [parts]) is False  # wrong order
    assert history.message_parts("$1 $2") == []
    assert history.message_parts("Undid revision [[Special:Diff/$1|$1]] by [[User:$2|$2]]") == [
        "Undid revision",
        "by",
    ]


def test_removals_are_typed_again_from_their_texts() -> None:
    from chattagcite.linkhistory import Result

    texts = page_texts(30, add=5, remove=12)
    # revision 12 keeps the paragraph but rewrites it around a new source (a citation removal)
    texts[12] = texts[11].replace(f"<ref>{URL}</ref>", "<ref>other</ref>")
    wiki = FakeWiki(texts)
    base = {"remove_status": "found", "removed_at": ts(12), "removed_tags": "", "removed_delta": -3}
    results = [
        Result("k", removed_rev=1012, removal_type="section_removed", **base),
        Result("k2", removed_rev=1012, removal_type="tag_stripped", **base),
        Result("k3", removed_rev=1029, removal_type="citation_removed", **base),
    ]
    changed = linkhistory.retype_texts(wiki, "xx", results, {"k": URL, "k2": URL, "k3": URL2})
    assert changed == 1 and results[0].removal_type == "citation_removed"
    assert results[1].removal_type == "tag_stripped"  # not a paragraph decision: untouched
    asked = [c for c in wiki.calls if "revids" in c]
    assert all(len(c["revids"].split("|")) <= linkhistory.RETYPE_CHUNK for c in asked)
    # hidden texts keep the type
    texts[11] = None
    res = [Result("k", removed_rev=1012, removal_type="section_removed", **base)]
    assert linkhistory.retype_texts(FakeWiki(texts), "xx", res, {"k": URL}) == 0
    assert res[0].removal_type == "section_removed"


def test_page_needs_work_for_new_links_new_removals_and_errors() -> None:
    from chattagcite.linkhistory import page_needs_work

    job = {"tasks": [{"key": "a"}, {"key": "b", "gone": True}]}
    line = {"results": [{"key": "a", "remove_status": ""}, {"key": "b", "remove_status": "found"}]}
    assert not page_needs_work(job, line)
    assert page_needs_work({"tasks": [*job["tasks"], {"key": "c"}]}, line)  # a new link
    gone_now = {"tasks": [{"key": "a", "gone": True}, {"key": "b", "gone": True}]}
    assert page_needs_work(gone_now, line)  # a link gone since the last search
    assert page_needs_work(job, {**line, "error": "ApiError: x"})
    assert page_needs_work(job, None)
