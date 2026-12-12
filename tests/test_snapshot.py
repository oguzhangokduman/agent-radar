import pytest

from agent_radar.collectors import hermes
from agent_radar.snapshot import partition_tasks, summarize_state


def test_active_waiting_and_error_sections_use_the_same_counts_as_header():
    now = 2000
    states = [('working', 'task', 1999), ('waiting', 'task', 1999),
              ('unknown', 'task', 1999), ('unknown', 'app', 1999),
              ('working', 'app', 1999), ('error', 'task', 1999),
              ('error', 'task', 200), ('done', 'task', 1999),
              ('idle', 'task', 1999)]
    tasks = [dict(id=i, state=s, kind=k, last_activity_at=t) for i, (s,k,t) in enumerate(states)]
    groups = partition_tasks(tasks, now)
    summary = summarize_state(tasks, now)
    assert {key: [t['id'] for t in group] for key, group in groups.items()} == {
        'working': [0], 'waiting': [1], 'unknown': [2, 3],
        'error': [5], 'done': [6, 7], 'idle': [4, 8]}
    assert {s: summary[s] for s in ('working', 'waiting', 'error', 'unknown')} == {
        s: len(groups[s]) for s in ('working', 'waiting', 'error', 'unknown')}
    assert summary['count'] == 3


@pytest.mark.parametrize(('raw', 'expected'), [
    ('receiving stream response', 'Yanıt alınıyor'),
    ('concurrent tools running', 'Araçlar paralel çalışıyor'),
    ('terminal command running (20s elapsed)', 'Terminal komutu çalışıyor (20 sn)'),
    ('starting new turn', 'Yeni tur başlıyor'),
    ('unrecognized status', 'Çalışıyor'),
])
def test_hermes_activity_is_localized_but_english_stays_verbatim(raw, expected):
    assert hermes.activity_label(raw, 'tr') == expected
    assert hermes.activity_label(raw, 'en') == raw


def test_concurrent_hermes_tools_are_classed_as_working():
    assert hermes.classify(dict(ended_at=None, end_reason=None, started_at=100,
                               last_activity_at=100, last_activity_description='concurrent tools running'), 110)[0] == 'working'
