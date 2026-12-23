from types import SimpleNamespace

from agent_radar.collectors import apps


def test_direct_helium_task(monkeypatch, tmp_path):
    def proc(pid, *args):
        return SimpleNamespace(pid=pid, info={"name": "agy.EXE"}, create_time=lambda: 90,
                               cmdline=lambda: ["agy.exe", *args])

    jobs = [proc(1, "-p", "private prompt", "--model", "gemini-helium-medium"),
            proc(2, "usage"), proc(3, "-p", "/usage"),
            proc(4, "--input-format", "stream-json", "--model", "gemini-helium-medium"),
            proc(5, "--print=private prompt", "--model=gemini-4-hydrogen-medium")]
    monkeypatch.setattr(apps.psutil, "process_iter", lambda attrs: iter(jobs))
    rows = apps.antigravity(now=100, base=tmp_path)
    assert sorted(t["model"] for t in rows) == ["gemini-4-hydrogen-medium", "gemini-helium-medium"]
    assert all(t["state"] == "working" and t["started_at"] == 90 for t in rows)
    assert "Helium" in str(rows) and "private" not in str(rows)
    jobs.clear()
    assert apps.antigravity(now=101, base=tmp_path) == []
