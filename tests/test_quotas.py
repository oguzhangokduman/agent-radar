from agent_radar.collectors import quotas

SAMPLE = """Anthropic usage
Current session: 77% remaining (23% used) • resets in 3h 46m (2026-12-12 19:00 +03)
Weekly: 26% remaining (74% used) • resets in 3d 2h (2026-12-16 16:00 +03)
Some other line without percent
Gemini 7d: 0% remaining (100% used) • resets in 21h 59m (2026-12-13 13:14 +03)
Session: 11% remaining (89% used) • resets in 1h 5m (2026-12-12 17:49)
Current week: 74% remaining (26% used) • resets in 6d (2026-12-19 15:00)
"""


def test_parse_lines():
    r = quotas.parse_usage(SAMPLE, "anthropic")
    assert len(r) == 5
    assert (r[0]["label"], r[0]["window"], r[0]["used_pct"], r[0]["reset_in"]) == ("Current session", "session", 23, "3h 46m")
    assert r[0]["reset_at"] is not None and r[0]["provider"] == "Claude"
    assert r[1]["window"] == "week" and r[1]["used_pct"] == 74
    assert r[2]["label"] == "Gemini 7d" and r[2]["used_pct"] == 100 and r[2]["window"] == "week"
    assert r[3]["used_pct"] == 89 and r[3]["window"] == "session"
    assert r[4]["window"] == "week" and r[4]["used_pct"] == 26


def test_parse_garbage():
    assert quotas.parse_usage("", "x") == []
    assert quotas.parse_usage("hata: 100% emin değilim", "x") == []


def test_store_refresh_and_cache(tmp_path):
    calls = []

    def fake(p):
        calls.append(p)
        if p == "openai-codex":
            raise RuntimeError("boom")      # bir sağlayıcı çökerse diğerleri yine gelir
        return quotas.parse_usage("Session: 50% remaining (50% used)", p)
    cache = tmp_path / "q.json"
    s = quotas.QuotaStore(cache_path=cache, fetcher=fake)
    s.refresh()
    assert len(calls) == 3 and len(s.get()) == 2
    s2 = quotas.QuotaStore(cache_path=cache, fetcher=fake)     # önbellekten açılır
    assert len(s2.get()) == 2 and s2.updated_at
