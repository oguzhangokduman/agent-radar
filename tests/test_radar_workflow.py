import asyncio
import json
from unittest.mock import AsyncMock

from agent_radar import activity, events, hermes_review, permission_prompt, permission_setup
from agent_radar.common import make_task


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
