from agent_radar import events
from agent_radar.common import make_task


def T(id, state, kind="task"):
    return make_task(id=id, app="App", title=f"T{id}", state=state, kind=kind)


def kinds(evs):
    return sorted((e["kind"], e["id"]) for e in evs)


def test_first_snapshot_silent():
    assert events.diff(None, [T("1", "working")]) == []


def test_duplicate_agents_have_stable_labels_in_batch():
    from agent_radar.snapshot import distinguish_tasks
    tasks = [dict(T(i, "working"), title="Ortak") for i in ("a", "b")]
    reverse = [dict(t) for t in reversed(tasks)]
    distinguish_tasks(tasks)
    distinguish_tasks(reverse)
    assert tasks == reverse[::-1]
    assert tasks[0]["title"] != tasks[1]["title"]
    note = events.summarize(events.diff([], tasks))
    assert all(t["title"] in note["title"] for t in tasks)


def test_transitions():
    prev = [T("1", "working"), T("2", "working"), T("3", "idle"), T("4", "working")]
    cur = [T("1", "done"), T("2", "waiting"), T("3", "working"), T("4", "error"), T("5", "working")]
    assert kinds(events.diff(prev, cur)) == [("error", "4"), ("finished", "1"), ("started", "3"),
                                               ("started", "5"), ("waiting", "2")]


def test_no_change_no_events_and_apps_ignored():
    s = [T("1", "working")]
    assert events.diff(s, s) == []
    assert events.diff([], [T("a", "unknown", kind="app")]) == []


def test_working_to_idle_is_finished():
    assert kinds(events.diff([T("1", "working")], [T("1", "idle")])) == [("finished", "1")]


def test_summarize_priority_and_batch():
    evs = events.diff([], [T("1", "working"), T("2", "working"), T("3", "waiting")])
    n = events.summarize(evs)
    assert n["kind"] == "waiting" and n["count"] == 1
    evs = events.diff([], [T("1", "working"), T("2", "working")])
    n = events.summarize(evs)
    assert n["kind"] == "started" and n["count"] == 2
    assert events.summarize([]) is None
