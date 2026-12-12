import json
import os
import time
from datetime import datetime

from agent_radar.collectors import codex


def iso(off):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - off))


def make(root, name, events, age):
    d = datetime.now()
    day = root / f"{d:%Y}" / f"{d:%m}" / f"{d:%d}"
    day.mkdir(parents=True, exist_ok=True)
    f = day / f"rollout-{name}.jsonl"
    meta = {"timestamp": iso(500), "type": "session_meta", "payload": {"id": name, "cwd": "C:/x/proj"}}
    rows = [meta, {"timestamp": iso(490), "type": "event_msg", "payload": {"type": "user_message", "message": "Kodu düzelt"}}]
    rows += [{"timestamp": iso(o), "type": "event_msg", "payload": {"type": t}} for o, t in events]
    rows.append({"timestamp": iso(age), "type": "turn_context", "payload": {"model": "gpt-x"}})
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    t = time.time() - age
    os.utime(f, (t, t))


def test_codex_states(tmp_path):
    make(tmp_path, "run", [(60, "task_started")], age=20)
    make(tmp_path, "end", [(60, "task_started"), (30, "task_complete")], age=30)
    make(tmp_path, "old", [(9000, "task_started")], age=5000)
    t = {x["id"].split(":", 1)[1]: x for x in codex.collect(tmp_path)}
    assert t["run"]["state"] == "working" and t["run"]["title"] == "Kodu düzelt"
    assert t["run"]["app"] == "Codex · proj" and t["run"]["model"] == "gpt-x"
    assert t["end"]["state"] == "done"
    assert t["old"]["state"] == "idle"


def test_latest_task_without_attachment_metadata(tmp_path):
    make(tmp_path, "run", [(60, "task_started")], age=20)
    with next(tmp_path.rglob("*.jsonl")).open("a") as file:
        file.write(json.dumps({"type": "event_msg", "payload": {"type": "user_message",
                   "message": "# Files mentioned by the user:\nfile.png\n## My request:\n**Paneli düzelt**"}}))
    assert codex.collect(tmp_path)[0]["title"] == "Paneli düzelt"


def test_open_writer_with_old_mtime_and_large_output(tmp_path):
    make(tmp_path, "live", [(3000, "task_started")], age=2900)
    path = next(tmp_path.rglob("*.jsonl"))
    old = time.time() - 90000
    assert codex.collect(tmp_path)[0]["state"] == "idle"
    with path.open("a", encoding="utf-8") as stream:
        for payload in [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Yeni görev"}]},
            {"type": "function_call_output", "output": "x" * (codex.TAIL_BYTES * 2)},
        ]:
            stream.write(json.dumps({"timestamp": iso(3), "type": "response_item", "payload": payload}) + "\n")
    os.utime(path, (old, old))
    task = codex.collect(tmp_path)[0]
    assert task["state"] == "working" and task["title"] == "Yeni görev"
    assert time.time() - task["last_activity_at"] < 10
    with path.open("a") as stream:
        stream.write(json.dumps({"timestamp": iso(1), "type": "event_msg", "payload": {"type": "task_complete"}}))
    os.utime(path, (old, old))
    assert codex.collect(tmp_path)[0]["state"] == "done"
