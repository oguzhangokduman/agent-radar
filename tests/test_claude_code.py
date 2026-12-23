import json
import os
import time

from agent_radar.collectors import claude_code


def line(**d):
    return json.dumps(d, separators=(",", ":"), ensure_ascii=False)   # gerçek dosyalar gibi sıkı biçim


def write_session(root, name, lines, age):
    d = root / "C--proj-demo"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.jsonl"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    t = time.time() - age
    os.utime(f, (t, t))
    return f


def ts(offset):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - offset))


USER = lambda off, text: line(type="user", timestamp=ts(off), cwd="C:/x/demo", message={"role": "user", "content": text})
ASSIST_TOOL = lambda off, name="Bash": line(type="assistant", timestamp=ts(off), message={
    "model": "claude-x", "content": [{"type": "tool_use", "name": name, "id": "1", "input": {}}]})
ASSIST_TEXT = lambda off: line(type="assistant", timestamp=ts(off), message={
    "model": "claude-x", "stop_reason": "end_turn", "content": [{"type": "text", "text": "bitti"}]})


def test_states(tmp_path):
    write_session(tmp_path, "w", [USER(60, "Testleri düzelt"), ASSIST_TOOL(20)], age=10)
    write_session(tmp_path, "q", [USER(60, "Soru"), ASSIST_TOOL(20, "AskUserQuestion")], age=400)
    write_session(tmp_path, "d", [USER(300, "Bitir"), ASSIST_TEXT(100)], age=100)
    write_session(tmp_path, "u", [USER(900, "Sessiz"), ASSIST_TOOL(500)], age=300)
    write_session(tmp_path, "i", [USER(9000, "Eski"), ASSIST_TOOL(8000)], age=7000)
    t = {x["id"].split(":", 1)[1]: x for x in claude_code.collect(tmp_path)}
    assert t["w"]["state"] == "working" and t["w"]["title"] == "Testleri düzelt"
    assert t["w"]["model"] == "claude-x" and t["w"]["app"].endswith("demo")
    assert t["q"]["state"] == "waiting"
    assert t["d"]["state"] == "done"
    assert t["u"]["state"] == "unknown"          # sessiz ama emin değiliz -> tahmin yok
    assert t["i"]["state"] == "idle"             # 10 dk üzeri -> asla "çalışıyor" değil
    assert t["w"]["active_seconds"] == 40        # 60 sn önce -> 20 sn önce


def test_skips_system_noise_in_title(tmp_path):
    write_session(tmp_path, "n", [USER(50, "<command-name>/x</command-name>"), USER(40, "Gerçek istek"), ASSIST_TOOL(5)], age=3)
    t = claude_code.collect(tmp_path)
    assert t[0]["title"] == "Gerçek istek"


def test_empty_dir(tmp_path):
    assert claude_code.collect(tmp_path) == []
    assert claude_code.collect(tmp_path / "yok") == []


def test_latest_request_skips_tool_output(tmp_path):
    result = line(type="user", message={"content": [{"type": "tool_result", "content": "log"}]})
    write_session(tmp_path, "a", [USER(90, "Ortak"), USER(40, "Testleri çalıştır"),
                                  ASSIST_TOOL(10), result], age=2)
    assert claude_code.collect(tmp_path)[0]["title"] == "Testleri çalıştır"


def test_unreadable_tail_ages_out_of_unknown_to_idle(tmp_path):
    write_session(tmp_path, "fresh_bad", [line(type="progress", data="x")], age=60)
    write_session(tmp_path, "stale_bad", [line(type="progress", data="x")], age=3600)
    by_id = {x["id"].split(":", 1)[1]: x for x in claude_code.collect(tmp_path)}
    assert by_id["fresh_bad"]["state"] == "unknown"
    assert by_id["stale_bad"]["state"] == "idle"

