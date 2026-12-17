from types import SimpleNamespace
from unittest.mock import Mock

from agent_radar import watchdog


def test_unexpected_clean_exit_and_crash_restart_with_backoff(monkeypatch):
    monkeypatch.setattr(watchdog.winutil, "user32", SimpleNamespace(GetSystemMetrics=lambda _: 0))
    delays = []
    signal = SimpleNamespace(wait=lambda delay: bool(delay and (delays.append(delay) or len(delays) == 7)))
    launch = Mock(side_effect=[0, 1, OSError("startup"), 2, 3, 1, 1])
    watchdog.supervise(["radar"], signal, launch)
    assert delays == [3, 6, 12, 24, 48, 60, 60]
    assert launch.call_count == 7
    assert launch.call_args_list[0].args[0] == ["radar"]
    assert launch.call_args_list[1].args[0] == ["radar", "--restarted"]


def test_manual_exit_stops_supervisor():
    signal = Mock()
    signal.wait.side_effect = [False, True]
    launch = Mock(return_value=0)
    watchdog.supervise(["radar"], signal, launch)
    launch.assert_called_once()


def test_shutdown_does_not_restart(monkeypatch):
    monkeypatch.setattr(watchdog.winutil, "user32", SimpleNamespace(GetSystemMetrics=lambda _: 1))
    signal = Mock()
    signal.wait.side_effect = lambda delay: delay == 1
    launch = Mock(return_value=0)
    watchdog.supervise(["radar"], signal, launch)
    launch.assert_called_once()


def test_update_resumes_when_shutdown_flag_clears(monkeypatch):
    metrics = Mock(side_effect=[1, 1, 0])
    monkeypatch.setattr(watchdog.winutil, "user32", SimpleNamespace(GetSystemMetrics=metrics))
    launch = Mock(return_value=0)
    signal = Mock()
    signal.wait.side_effect = lambda delay: launch.call_count == 2
    watchdog.supervise(["radar"], signal, launch)
    assert launch.call_args_list[1].args[0] == ["radar", "--restarted"]
    assert [c.args[0] for c in signal.wait.call_args_list if c.args[0]] == [3, 1, 1]
