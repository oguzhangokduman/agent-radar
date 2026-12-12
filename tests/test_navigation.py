import json

import pytest

from agent_radar import navigation as nav
from agent_radar.plugins import collect_queues

SID = "12345678-1234-1234-1234-123456789abc"


@pytest.mark.parametrize("task_id,expected", [
    ("hermes:local-abc", "hermes://open/local-abc"),
    ("codex:" + SID, "codex://threads/" + SID),
])
def test_session_links(monkeypatch, task_id, expected):
    opened = []
    monkeypatch.setattr(nav, "registered", lambda scheme: True)
    monkeypatch.setattr(nav.os, "startfile", opened.append, raising=False)
    task = {"id": task_id, "open_path": "shared"}
    assert nav.perform(task, task_id.partition(":")[0])
    assert opened == [expected]
    monkeypatch.setattr(nav, "registered", lambda scheme: False)
    assert not nav.perform(task, task_id.partition(":")[0])
    assert not nav.perform(task, "shared")
    assert not nav.session_uri("hermes:../settings")
    assert not nav.session_uri("codex:new?prompt=abc")


def test_read_only_session_preview(tmp_path):
    log = tmp_path / "session.jsonl"
    msg = {"role": "assistant", "content": [{"type": "text", "text": "Result"}]}
    log.write_text(json.dumps({"type": "assistant", "message": msg}) +
                   '\n{"message":{"role":"user","content":"hidden"}}\n{', encoding="utf-8")
    task = {"id": "claude-code:" + SID, "transcript": str(log)}
    assert nav.perform(task, "reply") == "Result"
    assert nav.perform(task, "resume") == "claude --resume " + SID
    assert not nav.perform(task, "reply", private=True)
    assert not nav.perform(task, "resume", private=True)


def test_pixel_output_bound_to_project_and_task(tmp_path, monkeypatch):
    root = tmp_path / "pixel"
    queue = root / "research/loop/queue.json"
    queue.parent.mkdir(parents=True)
    output = root / "result.md"
    output.write_text("ok")
    (tmp_path / "other.md").touch()
    (root / "script.exe").touch()
    queue.write_text(json.dumps({"items": [{"id": k, "output": v} for k, v in
                      [("A", "result.md"), ("B", "../other.md"), ("C", "script.exe")]]}))
    jobs = [dict(id=k, title=k+" · report", open_path=str(root)) for k in "ABC"]
    jobs.append(dict(id="other", title="A · report", open_path=str(tmp_path)))
    collect_queues({"pixel_queue": {"path": str(queue), "enabled": True}}, jobs)
    assert [t.get("output_file") for t in jobs] == [str(output), None, None, None]
    opened = []
    monkeypatch.setattr(nav.os, "startfile", opened.append, raising=False)
    job = jobs[0]
    assert nav.perform(job, "output")
    assert opened == [str(output)]
    output.unlink()
    assert not nav.perform(job, "output")
