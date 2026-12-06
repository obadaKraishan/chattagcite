"""The Pageviews request URL and the answer's parsing."""

from chattagcite import pageviews


class FakeClient:
    def __init__(self, answer):
        self.answer, self.urls = answer, []

    def get_json(self, url):
        self.urls.append(url)
        return self.answer


def test_url_quotes_title() -> None:
    u = pageviews.url("fy.wikipedia", "A b/c", "20260101", "20260131")
    assert u.endswith("/fy.wikipedia/all-access/user/A_b%2Fc/daily/2026010100/2026013100")


def test_daily() -> None:
    items = [{"timestamp": "2026010100", "views": 3}, {"timestamp": "2026010200", "views": 5}]
    c = FakeClient({"items": items})
    assert pageviews.daily(c, "fy.wikipedia", "A", "20260101", "20260102") == [
        ("20260101", 3),
        ("20260102", 5),
    ]
    assert pageviews.daily(FakeClient(None), "fy.wikipedia", "A", "20260101", "20260102") == []


def test_series_done_needs_the_start_and_the_end() -> None:
    from chattagcite.pageviews import series_done

    plan = {"start": "20260301", "end": "20270103"}
    assert series_done({"start": "20260301", "end": "20270103", "status": "ok"}, plan)
    assert not series_done({"start": "20260301", "end": "20261204", "status": "ok"}, plan)
    assert not series_done({"start": "20260401", "end": "20270103", "status": "ok"}, plan)
    assert not series_done({"start": "20260301", "end": "20270103", "status": "error"}, plan)
    assert not series_done(None, plan)
