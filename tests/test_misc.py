import json
import time

from agent_radar import plugins
from agent_radar.collectors import cron
from agent_radar.common import active_seconds_from_ts, make_task
from agent_radar.config import Config
from agent_radar.demo import demo_snapshot
from agent_radar.snapshot import apply_privacy, summarize_state
from agent_radar.collectors import apps


def test_active_seconds():
    assert active_seconds_from_ts([]) is None
    assert active_seconds_from_ts([10]) == 0
    assert active_seconds_from_ts([0, 10, 20, 2000, 2010]) == 30


def test_cron(tmp_path):
    now = time.time()
    iso = lambda o: time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now + o))
    p = tmp_path / "jobs.json"
    p.write_text(json.dumps({"jobs": [
        {"id": "a", "name": "Yakın", "enabled": True, "next_run_at": iso(600)},
        {"id": "b", "name": "Kapalı", "enabled": False, "next_run_at": iso(300)},
        {"id": "c", "name": "Çok uzak", "enabled": True, "next_run_at": iso(10 * 86400)},
        {"id": "d", "name": "Daha yakın", "enabled": True, "next_run_at": iso(120)}]}), encoding="utf-8")
    r = cron.collect(p, now=now)
    assert [x["title"] for x in r] == ["Daha yakın", "Yakın"]
    assert cron.collect(tmp_path / "yok.json") == []


def test_pixel_plugin(tmp_path):
    q = tmp_path / "queue.json"
    q.write_text(json.dumps({"items": [{"id": "1", "status": "done"}, {"id": "2", "status": "running", "title": "İş 2"},
                                        {"id": "3", "status": "queued"}]}), encoding="utf-8")
    on = {"pixel_queue": {"enabled": True, "path": str(q)}}
    r = plugins.collect_queues(on)
    assert r[0]["done"] == 1 and r[0]["total"] == 3 and r[0]["running"] == ["İş 2"]
    assert plugins.collect_queues({"pixel_queue": {"enabled": False, "path": str(q)}}) == []
    assert plugins.collect_queues({"pixel_queue": {"enabled": True, "path": str(tmp_path / "x")}}) == []


def test_summary_priority():
    mk = lambda s, la=None: make_task(id=s, app="a", title="t", state=s, last_activity_at=la or time.time())
    assert summarize_state([], time.time())["status"] == "grey"
    assert summarize_state([mk("working")], time.time())["status"] == "green"
    assert summarize_state([mk("working"), mk("waiting")], time.time())["status"] == "amber"
    assert summarize_state([mk("waiting"), mk("error")], time.time())["status"] == "red"
    old_err = summarize_state([mk("error", la=time.time() - 7200)], time.time())
    assert old_err["status"] == "grey"             # eski hata kırmızı yapmaz


def test_privacy_hides_titles():
    snap = demo_snapshot()
    v = apply_privacy(snap)
    assert all(t["title"] in ("•••", t["app"]) for t in v["tasks"])
    assert snap["tasks"][0]["title"] != "•••"      # orijinal bozulmaz


def test_config_roundtrip(tmp_path):
    c = Config(tmp_path / "c.json")
    assert c.get("island_visible") is True
    assert c.toggle("muted") is True
    assert Config(tmp_path / "c.json").get("muted") is True


def _ag_conversation(base, cid, statuses, title=None):
    import sqlite3
    (base / "conversations").mkdir(exist_ok=True)
    with sqlite3.connect(base / "conversations" / f"{cid}.db") as c:
        c.execute("CREATE TABLE steps (idx integer, status integer)")
        c.executemany("INSERT INTO steps VALUES (?, ?)", enumerate(statuses))
    if title:
        with sqlite3.connect(base / "conversation_summaries.db") as c:
            c.execute("CREATE TABLE IF NOT EXISTS conversation_summaries "
                      "(conversation_id text, title text, preview text, source text)")
            c.execute("INSERT INTO conversation_summaries VALUES (?, ?, '', '')", (cid, title))


def test_apps_no_evidence_means_nothing(tmp_path):
    assert apps.antigravity(running=False, base=tmp_path) == []
    # CLI runs (quota checks, delegations) rewrite shared files; that is not app activity.
    (tmp_path / "conversation_summaries.db").write_bytes(b"x")
    (tmp_path / "agyhub_summaries_proto.pb").write_bytes(b"x")
    r = apps.antigravity(running=True, base=tmp_path)
    assert [t["state"] for t in r] == ["idle"] and r[0]["kind"] == "app"
    assert apps.antigravity(running=False, base=tmp_path) == []


def test_antigravity_states_from_step_log(tmp_path):
    import os, time
    (tmp_path / "conversation_summaries.db").unlink(missing_ok=True)
    _ag_conversation(tmp_path, "a", [3, 2], title="Raporu yaz")
    _ag_conversation(tmp_path, "b", [3, 9, 3])
    _ag_conversation(tmp_path, "c", [3, 7])
    _ag_conversation(tmp_path, "d", [2, 3])
    _ag_conversation(tmp_path, "e", [3, 2])
    old = time.time() - 3600
    os.utime(tmp_path / "conversations" / "e.db", (old, old))
    r = {t["id"]: t for t in apps.antigravity(running=False, base=tmp_path)}
    assert r["antigravity:a"]["state"] == "working" and r["antigravity:a"]["title"] == "Raporu yaz"
    assert r["antigravity:b"]["state"] == "waiting"
    assert r["antigravity:c"]["state"] == "error"
    assert r["antigravity:d"]["state"] == "done"
    assert "antigravity:e" not in r  # stale "running" with the app closed
    r = {t["id"]: t for t in apps.antigravity(running=True, base=tmp_path)}
    assert r["antigravity:e"]["state"] == "unknown" and "app:antigravity" not in r
    assert apps.claude_desktop(running=True, dirs=[]) [0]["state"] == "idle"
