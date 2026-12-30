def test_deep_search_reads_at_the_same_time_and_leaves_a_slow_site_behind(isolated, monkeypatch):
    import time

    from argus import skills

    class Web:
        def text(self, q, max_results=5):
            return [{"title": q, "href": f"https://example.com/{q}", "body": "short"}, {"title": "ad", "href": "/go/v1/ad", "body": ""}]

    def page(url, max_chars=0):
        time.sleep(5 if "slow" in url else 0.2)
        return "the whole page"

    monkeypatch.setattr(skills, "_ddgs", Web)
    monkeypatch.setattr(skills, "fetch_url", page)
    monkeypatch.setattr(skills, "_plan_queries", lambda *a: time.sleep(5))
    monkeypatch.setattr(skills, "READ_WAIT", 1.0)
    monkeypatch.setattr(skills, "PLAN_WAIT", 0.2)
    began = time.time()
    out = skills.deep_search("bikes", queries="fast one\nslow one\nother one")
    assert time.time() - began < 4
    assert "3 sources" in out and out.count("the whole page") == 2 and "/go/v1/ad" not in out
