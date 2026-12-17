import asyncio
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from agent_radar import activity, events, hermes_review, permission_prompt, permission_setup
from agent_radar.common import make_task
from agent_radar.island_requests import IslandRequests


def test_island_answer_bound_to_one_live_request():
    app = SimpleNamespace(cfg={}, stop=threading.Event(), ready=threading.Event())
    app.ready.set()
    requests = IslandRequests(app)
    def js(code):
        if code.startswith("AR.ask("):
            assert not requests.answer("stale", "allow")
            assert not requests.answer(requests.active, "always")
            assert requests.answer(requests.active, "deny")
            assert not requests.answer(requests.active, "allow")
    app.js = js
    args = ("Codex", "Bash", "{}", time.monotonic()+5)
    assert requests.ask(*args, lambda: False) == "deny"
    assert requests.ask(*args, lambda: True) == "skip"
    for key in ("privacy", "muted"):
        app.cfg = {key: True}
        assert requests.ask(*args, lambda: False) == "skip"


def job(key, state="working", **kwargs):
    return make_task(id=key, app="Hermes", title="Report", state=state, **kwargs)


def test_warnings_use_real_evidence_and_do_not_repeat():
    tasks = [job("a", detail="error retry backoff"), job("b", last_activity_at=699),
             job("c"), job("d", "waiting", last_activity_at=650)]
    tasks[2].update(activity.tools_recent([("Read", {"file": "a"})]*4))
    activity.annotate(tasks, 1000)
    assert [t.get("warning") for t in tasks] == ["retry", "silent", "repeat", None]
    assert events.diff(tasks, tasks) == []
    assert not activity.tools_recent([("Read", i) for i in range(6)]).get("repeated")


def test_smart_notifications():
    notices = events.Notifications()
    a, b = job("a"), job("b")
    assert not notices.next(events.diff([], [a]), [a], 0)
    done = job("a", "done")
    assert not notices.next(events.diff([a], [done]), [done], 5)
    other = job("b", "done")
    assert not notices.next(events.diff([b], [other]), [done, other], 15)
    assert notices.next([], [done, other], 20)["count"] == 2
    wait = job("a", "waiting")
    assert notices.next(events.diff([a], [wait]), [wait], 21)["kind"] == "waiting"
    assert activity.receipt(done) != activity.receipt(job("a", "done", last_activity_at=2))


def test_hook_only_explicit_single_decisions():
    req = dict(hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "test"})
    assert permission_prompt.describe(req)[0] == "Bash"
    assert permission_prompt.describe(dict(req, hook_event_name="Stop")) is None
    assert permission_prompt.describe(dict(req, tool_input={"command": "x"*35000})) is None
    assert permission_prompt.decision(None) == permission_prompt.decision("always") == {}
    for choice in ("allow", "deny"):
        assert permission_prompt.decision(choice)["hookSpecificOutput"]["decision"] == {"behavior": choice}


def test_settings_round_trip(tmp_path):
    path = tmp_path / "hooks.json"
    script = tmp_path / "my project/permission_prompt.py"
    original = {"hooks": {"Stop": [], "PermissionRequest": [{"hooks": [{"command": "unrelated"}]}]}}
    path.write_text(json.dumps(original))
    for _ in range(2):
        permission_setup.configure(path, "Codex", script, True)
    assert len(json.loads(path.read_text())["hooks"]["PermissionRequest"]) == 2
    permission_setup.configure(path, "Codex", script, False)
    assert json.loads(path.read_text()) == original


def test_hermes_rechecks_exact_prompt_and_generation():
    prompt = dict(prompt_id="p", command="demo", choices=["once", "deny"], execution_generation=1,
                  kind="approval")
    snapshot = dict(session_id="s", execution_generation=1, prompts=[prompt])
    client = AsyncMock()

    def run(*args):
        client.rpc.reset_mock()
        client.rpc.side_effect = [{"sessions": [{"session_id": "s"}]}, snapshot,
                                  {"status": "resolved", "prompt_id": "p"}]
        return asyncio.run(hermes_review.review(client, "s", *args))

    token = run()["token"]
    assert run("once", token)
    assert client.rpc.call_args.kwargs["choice"] == "once"
    assert run("deny", token)
    assert not run("always", token)
    assert client.rpc.call_count == 2
    prompt["command"] = "changed"
    assert not run("once", token)
    assert client.rpc.call_count == 2
    snapshot["execution_generation"] = 2
    assert not run()


def test_island_offers_always_only_when_agent_supports_it():
    app = SimpleNamespace(cfg={}, stop=threading.Event(), ready=threading.Event())
    app.ready.set()
    requests = IslandRequests(app)
    shown = []
    def js(code):
        if code.startswith("AR.ask("):
            shown.append(json.loads(code[7:-1])["always"])
            assert requests.answer(requests.active, "always")
    app.js = js
    rule = [["Bash(npm test:*)", "localSettings"]]
    assert requests.ask("Claude Code", "Bash", "{}", time.monotonic()+5, lambda: False, rule) == "always"
    assert shown == [rule]


def test_island_closes_when_hook_disconnects():
    app = SimpleNamespace(cfg={}, stop=threading.Event(), ready=threading.Event(), js=lambda code: None)
    app.ready.set()
    gone = threading.Event()
    threading.Timer(.3, gone.set).start()
    start = time.monotonic()
    assert IslandRequests(app).ask("Claude Code", "Bash", "{}", time.monotonic()+20, gone.is_set) == "skip"
    assert time.monotonic() - start < 2


def test_always_uses_claude_suggestions_and_safe_fallbacks():
    suggestion = [{"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": "npm test:*"}],
                   "behavior": "allow", "destination": "localSettings"}]
    req = dict(tool_name="Bash", tool_input={"command": "npm test"}, permission_suggestions=suggestion)
    updates = permission_prompt.always_updates("Claude Code", req)
    assert updates == suggestion
    assert permission_prompt.summarize(updates) == [["Bash(npm test:*)", "localSettings"]]
    out = permission_prompt.decision("always", updates)["hookSpecificOutput"]["decision"]
    assert out == {"behavior": "allow", "updatedPermissions": suggestion}
    assert permission_prompt.always_updates("Codex", req) is None
    assert permission_prompt.always_updates("Claude Code", dict(req, permission_suggestions=None)) is None
    edit = permission_prompt.always_updates("Claude Code", dict(tool_name="Edit", tool_input={}))
    assert edit == [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}]
    bypass = [{"type": "setMode", "mode": "bypassPermissions", "destination": "session"}]
    assert permission_prompt.always_updates("Claude Code", dict(req, permission_suggestions=bypass)) is None


def test_hook_notices_answer_given_in_claude(tmp_path):
    path = tmp_path / "t.jsonl"
    def line(role, part):
        return json.dumps({"type": role, "message": {"role": role, "content": [part]}}) + "\n"
    old = line("assistant", {"type": "tool_use", "id": "old", "name": "Bash", "input": {"command": "ls"}})
    old += line("user", {"type": "tool_result", "tool_use_id": "old"})
    path.write_text(old + line("assistant", {"type": "tool_use", "id": "new", "name": "Bash",
                                             "input": {"command": "ls"}}))
    watch = permission_prompt.Transcript(dict(transcript_path=str(path), tool_name="Bash",
                                              tool_input={"command": "ls"}))
    assert not watch.settled()
    with path.open("a") as f:
        f.write(line("user", {"type": "tool_result", "tool_use_id": "other"}))
    assert not watch.settled()
    with path.open("a") as f:
        f.write(line("user", {"type": "tool_result", "tool_use_id": "new"})[:-5])
    assert not watch.settled()
    with path.open("a") as f:
        f.write(line("user", {"type": "tool_result", "tool_use_id": "new"})[-5:])
    assert watch.settled()


def test_hook_notices_approval_before_slow_tool_finishes(tmp_path):
    path = tmp_path / "t.jsonl"
    use = {"message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "x"}}]}}
    path.write_text(json.dumps(use) + "\n")
    watch = permission_prompt.Transcript(dict(transcript_path=str(path), tool_name="Bash",
                                              tool_input={"command": "x"}))
    assert not watch.settled()
    with path.open("a") as f:
        f.write(json.dumps({"type": "call-started", "toolUseId": "a", "name": "Bash"}) + "\n")
    assert watch.settled()


def test_hermes_always_only_when_offered():
    prompt = dict(prompt_id="p", command="demo", choices=["once", "session", "always", "deny"],
                  execution_generation=1, kind="approval")
    snapshot = dict(session_id="s", execution_generation=1, prompts=[prompt])
    client = AsyncMock()
    def run(*args):
        client.rpc.reset_mock()
        client.rpc.side_effect = [{"sessions": [{"session_id": "s"}]}, snapshot,
                                  {"status": "resolved", "prompt_id": "p"}]
        return asyncio.run(hermes_review.review(client, "s", *args))
    review = run()
    assert review["always"]
    assert run("always", review["token"])
    assert client.rpc.call_args.kwargs["choice"] == "always"
