from types import SimpleNamespace

import src.linkedin_crawler as crawler


class FakePage:
    def __init__(self, goto_effects, url="https://www.linkedin.com/jobs/view/123/"):
        self._goto_effects = list(goto_effects)
        self.url = url

    def goto(self, *args, **kwargs):
        effect = self._goto_effects.pop(0)
        if isinstance(effect, Exception):
            raise effect
        return effect

    def content(self):
        return "<div class='show-more-less-html__markup'>desc</div>"

    def wait_for_selector(self, *args, **kwargs):
        return None


def test_navigate_with_retry_retries_err_aborted(monkeypatch):
    page = FakePage([Exception("Page.goto: net::ERR_ABORTED"), None])
    sleeps = []

    monkeypatch.setattr(crawler.time, "sleep", lambda seconds: sleeps.append(seconds))

    assert crawler._navigate_with_retry(page, "https://example.com", "123") is True
    assert sleeps == [2]


def test_fetch_detail_worker_rebuilds_dead_session(monkeypatch):
    card = {"job_id": "123", "role": "Data Engineer"}
    calls = {"count": 0}
    resets = []

    monkeypatch.setattr(crawler.time, "sleep", lambda *_: None)
    monkeypatch.setattr(crawler.random, "uniform", lambda *_: 0)

    def fake_get_thread_page():
        return SimpleNamespace()

    def fake_fetch(page, job_id):
        calls["count"] += 1
        if calls["count"] == 1:
            return {}
        return {
            "description": "real description",
            "requirements": "real requirements",
            "salary_range": "",
            "applicant_count": "",
        }

    monkeypatch.setattr(crawler, "_get_thread_page", fake_get_thread_page)
    monkeypatch.setattr(crawler, "_reset_thread_page", lambda: resets.append(True))
    monkeypatch.setattr(crawler, "fetch_job_detail_playwright", fake_fetch)

    result = crawler._fetch_detail_worker(card, worker_slot=0)

    assert result["job_id"] == "123"
    assert result["description"] == "real description"
    assert calls["count"] == 2
    assert resets == [True]


def test_fetch_details_concurrent_skips_failed_results(monkeypatch):
    cards = [{"job_id": "1"}, {"job_id": "2"}]

    def fake_worker(card, worker_slot):
        if card["job_id"] == "1":
            return None
        return {"job_id": "2", "description": "ok"}

    monkeypatch.setattr(crawler, "_fetch_detail_worker", fake_worker)

    results = crawler._fetch_details_concurrent(cards)

    assert results == [{"job_id": "2", "description": "ok"}]
