from agent_radar import position as p
from agent_radar.config import Config


def test_config_round_trip(tmp_path):
    path = tmp_path / 'config.json'
    cfg = Config(path)
    assert cfg.get('position_mode') == 'manual'
    cfg.set('position_mode', 'follow')
    cfg.set('position_locked', True)
    cfg.save_position('SECOND', (80, 120))
    cfg.save_position('MAIN', (400, 500))
    again = Config(path)
    assert again.get('position_mode') == 'follow'
    assert again.get('position_locked') is True
    assert again.get('positions') == {'SECOND': [80, 120], 'MAIN': [400, 500]}
    assert again.get('monitor') == 'MAIN'


def test_monitor_selection_and_crossing_negative_origin():
    a = p.Monitor('MAIN', (0, 0, 1920, 1080), (0, 0, 1920, 1080), True)
    b = p.Monitor('SECOND', (-2560, -360, 0, 1080), (-2560, -360, 0, 1080), False, 1.25)
    assert p.select_monitor([b, a], 'gone') == a
    assert p.select_monitor([a, b], 'SECOND') == b
    assert p.monitor_at([a, b], (-1, 100)) == b
    assert p.monitor_at([a, b], (0, 100)) == a


def test_auto_hide_full_and_live_bounds():
    rect = (0, 0, 1920, 1080)
    assert p.taskbar_bounds(rect, 'bottom', (0, 1078, 1920, 1120), full=True) == (0, 0, 1920, 1038)
    assert p.taskbar_bounds(rect, 'bottom', (0, 1078, 1920, 1120)) == rect
    assert p.taskbar_bounds(rect, 'bottom', (0, 1058, 1920, 1100)) == (0, 0, 1920, 1058)
    assert p.taskbar_bounds(rect, 'left', (-20, 0, 20, 1080), full=True) == (40, 0, 1920, 1080)


def test_panel_flips_at_top_left_and_stays_on_screen():
    bounds = (-1280, -100, 0, 900)
    assert p.expanded_rect((-1270, -90, -1160, -60), (400, 620), bounds) == (-1270, -90, -870, 530)
    assert p.expanded_rect((-130, 850, -10, 880), (400, 620), bounds) == (-410, 260, -10, 880)
    assert p.expanded_rect((-1000, 380, -890, 410), (400, 620), bounds)[1] == 280


def test_spring_keeps_intermediate_positions_and_settles():
    y, velocity = 1070, 0
    values = []
    for _ in range(60):
        y, velocity = p.spring_step(y, 1030, velocity, 1/60)
        values.append(y)
    assert 1030 < values[0] < 1070
    assert values[-1] == 1030 and velocity == 0


def test_panel_shape_morph_never_undershoots_mini():
    start, rest = (400, 620, 28), (120, 30, 15)
    frames = [p.morph_shape(start, rest, i / 60) for i in range(26)]
    assert frames[0] == start and frames[-1] == rest
    assert all(rest[1] <= b[1] <= a[1] for a, b in zip(frames, frames[1:]))
    assert 30 < frames[6][1] < 620


def test_morph_lands_softly_and_can_reverse_mid_flight():
    mini, panel = (125, 30, 15), (400, 640, 28)
    for start, end in ((mini, panel), (panel, mini)):
        mid = p.morph_shape(start, end, p.MORPH_SECONDS / 2)
        assert p.morph_shape(mid, start, 0) == mid
        assert p.morph_shape(mid, start, p.MORPH_SECONDS) == start
        for hz in (60, 120):
            last = p.morph_shape(start, end, p.MORPH_SECONDS - 1/hz)
            assert abs(last[1] - end[1]) < 1


def test_follow_top_and_right_taskbars_with_monitor_offset():
    m = (-1920, -1100, 0, -20)
    assert p.taskbar_bounds(m, 'top', (-1920, -1146, 0, -1098)) == m
    assert p.taskbar_bounds(m, 'top', (-1920, -1100, 0, -1052)) == (-1920, -1052, 0, -20)
    assert p.taskbar_bounds(m, 'right', (-2, -1100, 46, -20), full=True) == (-1920, -1100, -48, -20)
    assert p.taskbar_bounds(m, 'right', (-2, -1100, 46, -20)) == m
