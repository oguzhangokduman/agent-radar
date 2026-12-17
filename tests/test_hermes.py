import sqlite3
from agent_radar.collectors import hermes

NOW = 1_800_000_000.0


def make_db(path, sessions, messages=()):
    c = sqlite3.connect(path)
    c.execute("""CREATE TABLE sessions(id TEXT, source TEXT, title TEXT, model TEXT, started_at REAL, ended_at REAL,
        end_reason TEXT, last_activity_at REAL, last_activity_description TEXT, tool_call_count INT,
        message_count INT, cwd TEXT, hidden INT DEFAULT 0)""")
    c.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL)")
    for s in sessions:
        c.execute("INSERT INTO sessions(id,source,title,model,started_at,ended_at,end_reason,last_activity_at,"
                  "last_activity_description,tool_call_count,cwd) VALUES(?,?,?,?,?,?,?,?,?,?,?)", s)
    for m in messages:
        c.execute("INSERT INTO messages(session_id,role,content,timestamp) VALUES(?,?,?,?)", m)
    c.commit(); c.close()


def by_id(tasks):
    return {t["id"].split(":", 1)[1]: t for t in tasks}


def test_states_and_titles(tmp_path):
    db = tmp_path / "state.db"
    make_db(db, [
        ("work", "local", "Canlı iş (m1)", "m1", NOW - 600, None, None, NOW - 5, "receiving stream response", 3, str(tmp_path)),
        ("stale", "local", "Eski", "m1", NOW - 5000, None, None, NOW - 4000, "receiving stream response", 0, ""),
        ("wait", "local", "Onay", "m", NOW - 100, None, None, NOW - 10, "waiting for user approval", 0, ""),
        ("unk", "local", "Boş açıklama", "m", NOW - 100, None, None, NOW - 10, "", 0, ""),
        ("answered", "local", "Yanıtlandı", "m", NOW - 900, None, None, NOW - 400, "", 4, ""),
        ("fin", "cron", "Bitti", "m", NOW - 900, NOW - 600, "cron_complete", NOW - 650, "", 0, ""),
        ("bad", "oneshot", "Hatalı", "m", NOW - 900, NOW - 600, "agent_error", NOW - 650, "", 0, ""),
        ("orph", "oneshot", "Yetim", "m", NOW - 900, NOW - 300, "startup_orphan_reap", NOW - 650, "", 0, ""),
        ("notitle", "oneshot", None, "m", NOW - 100, None, None, NOW - 3, "tool running: x", 0, ""),
    ], [("notitle", "user", "# Genel\n## Görev F13-02: Kompakt evler rehberi\ndetay", NOW - 100)] +
        [("work", "user", "a", NOW - 600 + i * 10) for i in range(6)] + [("work", "assistant", "b", NOW - 100)] +
        [("unk", "assistant", "", NOW - 10), ("answered", "user", "soru", NOW - 500),
         ("answered", "assistant", "Bitti, işte sonuç.", NOW - 400)])
    t = by_id(hermes.collect(db, now=NOW))
    assert t["work"]["state"] == "working" and t["work"]["title"] == "Canlı iş"
    assert t["work"]["open_path"] == str(tmp_path)
    assert t["work"]["active_seconds"] == 50          # 5 ardışık 10 sn aralık; 400 sn'lik boşluk sayılmaz
    assert t["stale"]["state"] == "idle"              # 10 dk üstü etkinlik yok -> boşta
    assert t["wait"]["state"] == "waiting"
    assert t["unk"]["state"] == "unknown"             # yetersiz veri -> tahmin yok
    # Turn ended with a reply: Hermes cleared the activity text. Not Unknown, no silence warning.
    assert t["answered"]["state"] == "done" and t["answered"]["detail"] == "tur bitti"
    assert t["answered"]["quiet"] and not t["fin"].get("quiet")  # no second notification or inbox item
    from agent_radar import activity, events
    busy = dict(t["answered"], state="working")
    assert events.diff([busy], [t["answered"]]) == [] and activity.receipt(t["answered"]) == ""
    assert t["fin"]["state"] == "done" and t["fin"]["last_activity_at"] == NOW - 600
    assert t["bad"]["state"] == "error"
    assert t["orph"]["state"] == "unknown"
    assert t["notitle"]["title"] == "F13-02 · Kompakt evler rehberi"


def test_missing_db(tmp_path):
    assert hermes.collect(tmp_path / "yok.db", now=NOW) == []


def test_assignment_overrides_shared_chat_and_privacy_masks_context(tmp_path):
    from agent_radar.snapshot import apply_privacy
    db = tmp_path / "state.db"
    make_db(db, [(sid, "subagent", "Ortak konu", "m", NOW-60, None, None, NOW-1,
                  "tool running", 1, "") for sid in ("a", "b")],
            [("a", "user", "# Ortak\n## Görev A: Kaynakları kontrol et", NOW-60),
             ("b", "user", "Task: Tabloyu hazırla", NOW-60),
             ("a", "tool", "private output", NOW-5)])
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE messages ADD COLUMN tool_name TEXT")
        conn.execute("UPDATE messages SET tool_name='search_files' WHERE role='tool'")
    tasks = by_id(hermes.collect(db, now=NOW))
    assert tasks["a"]["title"] == "A · Kaynakları kontrol et"
    assert tasks["b"]["title"] == "Tabloyu hazırla"
    assert tasks["a"]["conversation"] == "Ortak konu"
    assert tasks["a"]["last_tool"] == "search_files"
    hidden = apply_privacy({"tasks": [tasks["a"]]})["tasks"][0]
    assert hidden["title"] == "•••" and not hidden["conversation"] and not hidden["last_tool"]


def test_db_opened_read_only(tmp_path):
    db = tmp_path / "state.db"
    make_db(db, [("a", "local", "x", "m", NOW - 10, None, None, NOW - 1, "tool running", 0, "")])
    hermes.collect(db, now=NOW)
    conn = hermes._connect(db)
    try:
        import pytest
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM sessions")
    finally:
        conn.close()
