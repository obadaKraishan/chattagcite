"""The tag patterns: what counts as a tag, where it sits, and how it is stripped."""

import pytest

from chattagcite import patterns


@pytest.mark.parametrize(
    ("url", "tag", "placement", "exact"),
    [
        ("https://example.com/a?utm_source=chatgpt.com", "chatgpt", "first_param", True),
        ("https://example.com/a?x=1&utm_source=chatgpt.com", "chatgpt", "later_param", True),
        ("https://example.com/a?x=1;utm_source=openai", "openai", "later_param", True),
        ("https://example.com/a?UTM_SOURCE=ChatGPT.com", "chatgpt", "first_param", False),
        ("https://example.com/a?utm_source=copilot.com&b=2", "copilot", "first_param", True),
        ("https://example.com/a#x?utm_source=chatgpt.com", "chatgpt", "fragment", True),
        ("https://example.com/a?utm_source=perplexity.ai", "perplexity_ai", "first_param", True),
        ("https://example.com/a?utm_source=perplexity", "perplexity", "first_param", True),
        ("https://example.com/a?utm_source=claude.ai", "claude", "first_param", True),
        (
            "https://example.com/a?utm_source=copilot.microsoft.com",
            "copilot_microsoft",
            "first_param",
            True,
        ),
    ],
)
def test_find(url: str, tag: str, placement: str, exact: bool) -> None:
    (m,) = patterns.find(url)
    assert (m.tag, m.placement, m.exact_case, m.wrapper) == (tag, placement, exact, "none")


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/a?utm_source=openai.com",  # a different value
        "https://example.com/a?utm_source=chatgpt",  # not a documented value
        "https://example.com/a?xutm_source=chatgpt.com",  # not a parameter boundary
        "https://example.com/utm_source=chatgpt.com",  # in the path, not a parameter
        "https://example.com/a?utm_source=twitter",
        "https://example.com/a?utm_medium=chatgpt.com",
    ],
)
def test_no_match(url: str) -> None:
    assert patterns.find(url) == []


def test_archive_copy() -> None:
    url = "https://web.archive.org/web/2025/https://example.com/a?utm_source=chatgpt.com"
    (m,) = patterns.find(url)
    assert (m.tag, m.wrapper, m.placement) == ("chatgpt", "archive", "first_param")


def test_nested_redirect() -> None:
    url = "https://www.google.com/url?q=https://example.com/a%3Futm_source%3Dchatgpt.com"
    (m,) = patterns.find(url)
    assert (m.tag, m.placement, m.wrapper) == ("chatgpt", "nested", "redirect")


def test_amp() -> None:
    (m,) = patterns.find("https://example.com/amp/story?utm_source=chatgpt.com")
    assert m.wrapper == "amp"
    (m,) = patterns.find("https://amp.example.com/story?utm_source=chatgpt.com")
    assert m.wrapper == "amp"
    (m,) = patterns.find("https://example-com.cdn.ampproject.org/c/x?utm_source=chatgpt.com")
    assert m.wrapper == "amp"


def test_core_only() -> None:
    assert patterns.find("https://e.com/?utm_source=claude.ai", core_only=True) == []
    assert len(patterns.find("https://e.com/?utm_source=openai", core_only=True)) == 1


def test_two_tags() -> None:
    found = patterns.find("https://e.com/?utm_source=chatgpt.com&utm_source=openai")
    assert [m.tag for m in found] == ["chatgpt", "openai"]


@pytest.mark.parametrize(
    ("url", "stripped"),
    [
        ("https://e.com/a?utm_source=chatgpt.com", "https://e.com/a"),
        ("https://e.com/a?utm_source=chatgpt.com&b=1", "https://e.com/a?b=1"),
        ("https://e.com/a?b=1&utm_source=chatgpt.com", "https://e.com/a?b=1"),
        ("https://e.com/a?b=1&utm_source=openai&c=2", "https://e.com/a?b=1&c=2"),
        ("https://e.com/a?utm_source=copilot.com#top", "https://e.com/a#top"),
        ("https://e.com/a?b=1", "https://e.com/a?b=1"),
    ],
)
def test_strip_tag(url: str, stripped: str) -> None:
    assert patterns.strip_tag(url) == stripped


def test_prefilter_bytes() -> None:
    assert patterns.PREFILTER.search(b"/a?utm_source=ChatGPT.com")
    assert patterns.PREFILTER.search(b"/a%3Futm_source%3Dchatgpt.com")
    assert not patterns.PREFILTER.search(b"/a?utm_source=twitter")


def test_tag_text() -> None:
    tag = patterns.BY_KEY["chatgpt"]
    assert tag.text == "utm_source=chatgpt.com"
    assert tag.search_phrase == 'insource:"utm_source=chatgpt.com"'
    assert {t.key for t in patterns.CORE} == {"chatgpt", "openai", "copilot"}
