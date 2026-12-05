import io
import json

from chattagcite import eventstream


def event(ns=0, links=None, domain="en.wikipedia.org", db="enwiki"):
    return {
        "$schema": "/mediawiki/page/links-change/1.0.0",
        "database": db,
        "meta": {"domain": domain, "dt": "2026-12-03T01:02:03Z", "id": "x"},
        "page_id": 7,
        "page_namespace": ns,
        "page_title": "Zz invented",
        "rev_id": 99,
        "performer": {"user_text": "Zz invented", "user_id": 1},
        "added_links": links
        if links is not None
        else [
            {"link": "https://a.org/x?utm_source=chatgpt.com", "external": True},
            {"link": "https://b.org/y", "external": True},
            {"link": "/wiki/Other?utm_source=chatgpt.com", "external": False},
        ],
    }


def test_sse_events_skip_comments_and_errors() -> None:
    raw = (
        b": ok\n\n"
        b'event: message\nid: [1]\ndata: {"a": 1}\n\n'
        b'event: error\ndata: {"e": 1}\n\n'
        b'event: message\nid: [2]\ndata: {"a":\ndata:  2}\n\n'
        b'event: message\ndata: {"unfinished"'
    )
    got = list(eventstream.sse_events(io.BytesIO(raw), chunk=7))
    assert got == [("[1]", '{"a": 1}'), ("[2]", '{"a":\n 2}')]


def test_tagged_adds_drop_people_and_user_pages() -> None:
    ev = event()
    [add] = eventstream.tagged_adds(ev)
    assert "performer" not in ev
    assert (add.wiki, add.page_id, add.rev_id, add.tag) == ("enwiki", 7, 99, "chatgpt")
    [user] = eventstream.tagged_adds(event(ns=2))
    assert user.page_id is None and user.rev_id is None and user.namespace == 2
    assert not hasattr(user, "title")
    assert eventstream.tagged_adds(event(domain="www.wikidata.org", db="wikidatawiki")) == []
    assert eventstream.tagged_adds(event(links=[])) == []


def test_parse_drops_canary_and_people() -> None:
    assert eventstream.parse("not json") is None
    assert eventstream.parse(json.dumps(event(domain="canary"))) is None
    ev = eventstream.parse(json.dumps(event()))
    assert ev is not None and "performer" not in ev
