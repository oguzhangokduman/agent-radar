import json
import os
import sqlite3
import time

import pytest

from agent_radar import navigation as nav
from agent_radar.activity import TOOL_GROUPS
from agent_radar.collectors import apps
from agent_radar.snapshot import apply_privacy


def _write_db(base, cid, statuses, title=None, mtime=None):
    (base / "conversations").mkdir(parents=True, exist_ok=True)
    db = base / "conversations" / f"{cid}.db"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE IF NOT EXISTS steps (idx integer, status integer)")
        c.execute("DELETE FROM steps")
        c.executemany("INSERT INTO steps VALUES (?, ?)", enumerate(statuses))
    if mtime is not None:
        os.utime(db, (mtime, mtime))
    if title:
        with sqlite3.connect(base / "conversation_summaries.db") as c:
            c.execute("CREATE TABLE IF NOT EXISTS conversation_summaries "
                      "(conversation_id text, title text, preview text, source text)")
            c.execute("INSERT INTO conversation_summaries VALUES (?, ?, '', '')", (cid, title))
    return db


def _write_transcript(base, cid, events):
    log = base / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return log


def test_tool_groups_include_antigravity_tools():
    assert "edit_file" in TOOL_GROUPS["writes"]
    assert "search_web" in TOOL_GROUPS["searches"]
    assert "run_command" in TOOL_GROUPS["commands"]


def test_antigravity_transcript_enrichment_and_subagent_linking(tmp_path):
    now = time.time()
    parent_id = "11111111-1111-1111-1111-111111111111"
    child_id = "22222222-2222-2222-2222-222222222222"
    fallback_id = "33333333-3333-3333-3333-333333333333"

    iso = lambda delta: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - delta))

    _write_db(tmp_path, parent_id, [3, 2], mtime=now - 5)
    _write_db(tmp_path, child_id, [3, 2], mtime=now - 2)
    _write_db(tmp_path, fallback_id, [2, 3], mtime=now - 10)

    parent_log = _write_transcript(tmp_path, parent_id, [
        {"created_at": iso(600), "type": "USER_INPUT",
         "content": "<USER_REQUEST>\nUpgrade Antigravity collector\n</USER_REQUEST>"},
        {"created_at": iso(580), "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-medium",
         "tool_calls": [
             {"name": "read_file", "args": {"Path": '"a.py"'}},
             {"name": "search_web", "args": {"query": '"agent radar"'}},
             {"name": "edit_file", "args": {"Path": '"a.py"'}},
             {"name": "run_command", "args": {"CommandLine": '"pytest"'}},
             {"name": "invoke_subagent", "args": {"Role": '"Calendar Engine Engineer"'}},
             {"name": "update_focus", "args": {"focus": '"Shipping Antigravity details"'}},
         ]},
        {"created_at": iso(500), "type": "GENERIC",
         "content": "Created At: 2026-12-23T18:11:57+03:00\nCreated the following subagent:\n{\n"
                    f'  "conversationId":  "{child_id}",\n  "logAbsoluteUri":  "file:///tmp/x"\n}}'},
        {"created_at": iso(40), "type": "PLANNER_RESPONSE", "model": "gemini-helium-high",
         "content": "All set! Details upgraded."},
    ])

    _write_transcript(tmp_path, child_id, [
        {"created_at": iso(490), "type": "SYSTEM_MESSAGE", "content": "Task started"},
        {"created_at": iso(450), "type": "PLANNER_RESPONSE", "model": "gemini-helium-high",
         "tool_calls": [
             {"name": "edit_file", "args": {"Path": '"cal.py"'}},
             {"name": "update_focus", "args": {"focus": '"Editing calendar parser"'}},
         ]},
    ])

    _write_transcript(tmp_path, fallback_id, [
        {"created_at": iso(120), "type": "USER_INPUT",
         "content": "<USER_REQUEST>\nFix layout glitch\n</USER_REQUEST>"},
        {"created_at": iso(60), "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-medium",
         "content": "Layout fixed."},
    ])

    rows = {t["id"]: t for t in apps.antigravity(now=now, running=True, base=tmp_path)}
    parent = rows[f"antigravity:{parent_id}"]
    child = rows[f"antigravity:{child_id}"]
    fb = rows[f"antigravity:{fallback_id}"]

    # Parent enrichment
    assert parent["title"] == "Upgrade Antigravity collector"
    assert parent["model"] == "gemini-helium-high"
    assert parent["started_at"] is not None
    assert parent["active_seconds"] == pytest.approx(100.0, abs=2.0)  # 20s + 80s (gap 460s skipped)
    assert parent["session_seconds"] == pytest.approx(595.0, abs=2.0)
    assert parent["tool_calls"] == 6
    assert parent["last_tool"] == "invoke_subagent"  # cosmetic update_focus skipped
    assert parent["steps"] == {"reads": 1, "writes": 1, "searches": 1, "commands": 1}
    assert parent["recent_count"] == 5
    assert parent["detail"] == "Shipping Antigravity details"
    assert parent["transcript"] == str(parent_log)

    # Child subagent linking and Role title replacing generic title
    assert child["parent_id"] == f"antigravity:{parent_id}"
    assert child["title"] == "Calendar Engine Engineer"
    assert child["last_tool"] == "edit_file"
    assert child["detail"] == "Editing calendar parser"
    assert child["model"] == "gemini-helium-high"
    assert child["tool_calls"] == 2

    # Prompt title fallback when neither summary DB nor subagent role exists
    assert fb["title"] == "Fix layout glitch"
    assert "parent_id" not in fb

    # Navigation reply action
    assert "reply" in nav.actions(parent)
    assert nav.perform(parent, "reply") == "All set! Details upgraded."
    assert "reply" not in nav.actions(parent, private=True)
    assert not nav.perform(parent, "reply", private=True)

    # Privacy mode masking
    masked = apply_privacy({"tasks": [parent, child, fb]})
    for t in masked["tasks"]:
        assert t["title"] == "•••"
        assert t["detail"] == ""
        assert t["tool_calls"] == 0
        assert t["last_tool"] == ""
        assert t["steps"] == {}
        assert t["recent_count"] == 0


def test_antigravity_skips_oversized_transcript(tmp_path, monkeypatch):
    now = time.time()
    cid = "44444444-4444-4444-4444-444444444444"
    _write_db(tmp_path, cid, [2, 3], mtime=now - 1)
    log = _write_transcript(tmp_path, cid, [
        {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 10)),
         "type": "PLANNER_RESPONSE", "model": "gemini-helium-high", "content": "hi"},
    ])
    monkeypatch.setattr(apps, "MAX_FULL_SCAN", 1)
    apps._antigravity_cache.pop(str(log), None)
    rows = apps.antigravity(now=now, running=True, base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["title"] == "Antigravity görevi"
    assert rows[0]["model"] == ""
    assert "transcript" not in rows[0]


def test_antigravity_summary_title_takes_precedence_over_subagent_role(tmp_path):
    now = time.time()
    parent_id = "55555555-5555-5555-5555-555555555555"
    child_id = "66666666-6666-6666-6666-666666666666"
    _write_db(tmp_path, parent_id, [2, 3], mtime=now - 1)
    _write_db(tmp_path, child_id, [2, 3], title="Explicit Summary Title", mtime=now - 1)
    _write_transcript(tmp_path, parent_id, [
        {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 10)),
         "type": "PLANNER_RESPONSE",
         "tool_calls": [{"name": "invoke_subagent", "args": {"Role": '"Fallback Role"'}}]},
        {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 9)),
         "type": "GENERIC",
         "content": f'Created the following subagent:\n{{"conversationId": "{child_id}"}}'},
    ])
    rows = {t["id"]: t for t in apps.antigravity(now=now, running=True, base=tmp_path)}
    assert rows[f"antigravity:{child_id}"]["parent_id"] == f"antigravity:{parent_id}"
    assert rows[f"antigravity:{child_id}"]["title"] == "Explicit Summary Title"


def test_subagent_last_reply_prefers_send_message_over_closing_note(tmp_path):
    from agent_radar import navigation

    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text("\n".join([
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{
                "name": "send_message",
                "args": {
                    "Recipient": '"parent-1"',
                    "Message": json.dumps("Detailed report:\n- Fixed parser\n- 116 passed"),
                },
            }],
        }),
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "content": "Done — sent the summary and verification results to the parent agent.",
        }),
    ]), encoding="utf-8")

    sub_task = {"id": "antigravity:child-1", "parent_id": "antigravity:parent-1", "transcript": str(transcript)}
    assert navigation.last_reply(sub_task) == "Detailed report:\n- Fixed parser\n- 116 passed"

    parent_task = {"id": "antigravity:parent-1", "transcript": str(transcript)}
    assert navigation.last_reply(parent_task) == "Done — sent the summary and verification results to the parent agent."

