import pytest

from chattagcite import privacy

NAMES = privacy.names_by_host(
    {
        "en.wikipedia.org": ["User", "User talk"],
        "ru.wikipedia.org": ["Участник", "Участница", "Обсуждение участника", "\u0423", "UT"],
        "es.wikipedia.org": ["Usuario", "Usuaria discusión"],
    }
)
TAG = "?utm_source=chatgpt.com"


@pytest.mark.parametrize(
    "url",
    [
        f"https://en.wikipedia.org/wiki/User:Zz_invented{TAG}",
        f"https://en.wikipedia.org/wiki/User_talk:Zz_invented/Sub{TAG}",
        f"https://en.m.wikipedia.org/wiki/user:Zz_invented{TAG}",
        "https://en.wikipedia.org/w/index.php?title=User:Zz_invented&utm_source=chatgpt.com",
        "https://ru.wikipedia.org/wiki/%D0%A3%D1%87%D0%B0%D1%81%D1%82%D0%BD%D0%B8%D1%86%D0%B0:Zz"
        + TAG,
        f"https://es.wikipedia.org/wiki/Usuaria_discusi%C3%B3n:Zz{TAG}",
        f"https://ru.wikipedia.org/wiki/\u0423:Zz{TAG}",
    ],
)
def test_user_pages_are_found(url):
    assert privacy.is_user_page_url(url, NAMES)


@pytest.mark.parametrize(
    "url",
    [
        f"https://en.wikipedia.org/wiki/Usery{TAG}",
        f"https://en.wikipedia.org/wiki/Wikipedia:Reliable_sources{TAG}",
        f"https://en.wikipedia.org/wiki/Help:User{TAG}",
        f"https://upload.wikimedia.org/wikipedia/commons/a/ab/User:x.png{TAG}",
        f"https://example.org/wiki/User:Zz{TAG}",
        f"https://www.reuters.com/world/{TAG}",
        f"https://es.wikipedia.org/wiki/Espa%C3%B1a{TAG}",
    ],
)
def test_other_pages_are_not(url):
    assert not privacy.is_user_page_url(url, NAMES)


def test_unknown_wiki_fails_closed_except_for_canonical_names():
    assert privacy.is_user_page_url(f"https://de.wikipedia.org/wiki/User:Zz{TAG}", NAMES)
    with pytest.raises(privacy.UnknownNamespaces):
        privacy.is_user_page_url(f"https://de.wikipedia.org/wiki/Benutzer:Zz{TAG}", NAMES)
    assert not privacy.is_user_page_url(f"https://de.wikipedia.org/wiki/Berlin{TAG}", NAMES)


def test_redact_keeps_host_namespace_and_tag():
    assert (
        privacy.redact(f"https://en.wikipedia.org/wiki/User_talk:Zz_invented/Sub{TAG}")
        == f"https://en.wikipedia.org/wiki/User_talk:[redacted]{TAG}"
    )
    assert (
        privacy.redact("https://en.wikipedia.org/w/index.php?title=User:Zz&utm_source=openai")
        == "https://en.wikipedia.org/w/index.php?title=User:[redacted]&utm_source=openai"
    )
    url = "https://ru.wikipedia.org/wiki/%D0%A3%D1%87%D0%B0%D1%81%D1%82%D0%BD%D0%B8%D0%BA:Zz#x"
    assert privacy.redact(url) == "https://ru.wikipedia.org/wiki/Участник:[redacted]#x"


def test_wiki_hosts_and_load(tmp_path):
    urls = [f"https://de.wikipedia.org/wiki/Benutzer:Zz{TAG}", "https://de.wikipedia.org/wiki/X"]
    assert privacy.wiki_hosts_in(urls) == {"de.wikipedia.org"}
    assert privacy.load_names(tmp_path / "none.json") == {}
    p = tmp_path / "ns.json"
    p.write_text('{"user_namespaces": {"de.wikipedia.org": ["Benutzer"]}}', encoding="utf-8")
    names = privacy.load_names(p)
    assert privacy.is_user_page_url(urls[0], names)
