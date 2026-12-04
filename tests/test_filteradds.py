"""Tagged links added by a revision, from a compare diff (invented diffs, no network)."""

from chattagcite import filteradds
from chattagcite.http import ApiError


def cell(cls: str, text: str) -> str:
    return f'<td class="{cls}"><div>{text}</div></td>'


OLD = "diff-deletedline diff-side-deleted"
NEW = "diff-addedline diff-side-added"
CTX_OLD = "diff-context diff-side-deleted"
CTX_NEW = "diff-context diff-side-added"


def body(*cells: str) -> str:
    return "<tr>" + "".join(cells) + "</tr>"


def compare(body_html: str, created: bool = False, **extra) -> dict:
    c = {
        "toid": 7,
        "torevid": 100,
        "tons": 0,
        "totitle": "Page",
        "totimestamp": "2026-01-02T03:04:05Z",
    }
    if not created:
        c.update({"fromid": 7, "fromrevid": 99, "fromns": 0, "fromtitle": "Page"})
    c["body"] = body_html
    c.update(extra)
    return {"compare": c}


def test_added_tagged_link_in_changed_line() -> None:
    diff = body(
        cell(OLD, "A fact.&lt;ref&gt;{{cite web |url=https://a.org/x}}&lt;/ref&gt;"),
        cell(
            NEW,
            'A fact.&lt;ref&gt;{{cite web |url=https://a.org/x <ins class="diffchange">'
            "|url2=https://b.org/y?utm_source=chatgpt.com}}</ins>&lt;/ref&gt;",
        ),
    ) + body(
        cell(CTX_OLD, "[https://c.org/z?utm_source=openai old]"),
        cell(CTX_NEW, "[https://c.org/z?utm_source=openai old]"),
    )
    r = filteradds.from_compare(100, compare(diff))
    assert r.status == "ok" and r.parent_id == 99 and r.page_id == 7 and r.namespace == 0
    assert [(a.url, a.host, a.tag, a.placement) for a in r.added] == [
        ("https://b.org/y?utm_source=chatgpt.com", "b.org", "chatgpt", "first_param")
    ]


def test_moved_link_is_not_added_and_second_copy_is() -> None:
    url = "https://e.com/a?x=1&amp;utm_source=copilot.com"
    diff = body(cell(OLD, url), cell(NEW, f"{url} and again {url}."))
    r = filteradds.from_compare(100, compare(diff))
    assert [a.url for a in r.added] == ["https://e.com/a?x=1&utm_source=copilot.com"]
    assert r.added[0].placement == "later_param"


def test_creation_user_page_and_hidden() -> None:
    diff = body(cell(NEW, "(https://f.org/p?utm_source=chatgpt.com)"))
    r = filteradds.from_compare(100, compare(diff, created=True, tons=2, totitle="User:Someone"))
    assert r.status == "created" and r.parent_id is None and r.title == ""
    assert [a.url for a in r.added] == ["https://f.org/p?utm_source=chatgpt.com"]
    hidden = filteradds.from_compare(100, compare("", totexthidden=True))
    assert hidden.status == "not_public"
    wrong = filteradds.from_compare(5, compare(""))
    assert wrong.status == "error"


class FakeClient:
    def __init__(self, answer) -> None:
        self.answer = answer
        self.params: list[dict] = []

    def action(self, host, params):
        self.params.append(params)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_check_revision_never_asks_for_user_or_comment() -> None:
    fake = FakeClient(compare(body(cell(NEW, "no links"))))
    r = filteradds.check_revision(fake, "en.wikipedia.org", 100)
    assert r.status == "ok" and r.added == ()
    p = fake.params[0]
    assert p["action"] == "compare" and p["torelative"] == "prev"
    assert "user" not in p["prop"] and "comment" not in p["prop"]
    gone = filteradds.check_revision(FakeClient(ApiError("h", "nosuchrevid")), "h", 1)
    assert gone.status == "not_public" and gone.error == "nosuchrevid"
    other = filteradds.check_revision(FakeClient(ApiError("h", "internal_api_error")), "h", 1)
    assert other.status == "error"


def test_clean_and_protocol_relative() -> None:
    text = "see //g.org/q?utm_source=chatgpt.com), and (https://h.org/(a)?utm_source=openai)"
    urls = [u for u, _ in filteradds.tagged_urls(text)]
    assert urls == ["//g.org/q?utm_source=chatgpt.com", "https://h.org/(a)?utm_source=openai"]
