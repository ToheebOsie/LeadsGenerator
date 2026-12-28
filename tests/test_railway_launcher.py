from pathlib import Path
import threading

import pytest

import start_railway
from leadfinder import scheduler


def test_railway_environment_defaults_database_inside_volume(monkeypatch, tmp_path):
    mount = tmp_path / 'volume'
    monkeypatch.setattr(start_railway, 'ROOT', tmp_path)
    monkeypatch.setenv('DASHBOARD_API_TOKEN', 'x' * 40)
    monkeypatch.setenv('RAILWAY_VOLUME_MOUNT_PATH', str(mount))
    monkeypatch.delenv('DATABASE_PATH', raising=False)

    env = start_railway.configure_environment()

    assert env['DATABASE_PATH'] == str(mount / 'leads.sqlite3')
    assert (mount).is_dir()


def test_railway_environment_rejects_missing_or_weak_dashboard_token(monkeypatch):
    monkeypatch.delenv('DASHBOARD_API_TOKEN', raising=False)
    with pytest.raises(RuntimeError, match='DASHBOARD_API_TOKEN'):
        start_railway.configure_environment()

    monkeypatch.setenv('DASHBOARD_API_TOKEN', 'too-short')
    with pytest.raises(RuntimeError, match='at least 32 characters'):
        start_railway.configure_environment()


def test_railway_environment_rejects_sqlite_path_outside_volume(monkeypatch, tmp_path):
    mount = tmp_path / 'volume'
    monkeypatch.setenv('DASHBOARD_API_TOKEN', 'x' * 40)
    monkeypatch.setenv('RAILWAY_VOLUME_MOUNT_PATH', str(mount))
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'ephemeral.sqlite3'))

    with pytest.raises(RuntimeError, match='must be inside the Railway volume'):
        start_railway.configure_environment()


def test_railway_commands_bind_web_api_to_railway_port(monkeypatch):
    commands = start_railway.build_commands('4567')

    assert commands['scheduler'][-2:] == ['-m', 'leadfinder.scheduler']
    assert '0.0.0.0' in commands['api']
    assert commands['api'][commands['api'].index('--port') + 1] == '4567'
    assert commands['api'][commands['api'].index('--workers') + 1] == '1'


def test_scheduler_stops_cleanly_when_stop_event_is_set(monkeypatch, tmp_path):
    db_path = tmp_path / 'railway_scheduler.sqlite3'
    monkeypatch.setattr(scheduler, 'settings', type('Settings', (), {
        'database_path': str(db_path),
        'search_schedule_utc': ('12:00', '21:00'),
        'ai_batch_size': 5,
        'ai_batch_interval_minutes': 5,
        'scheduler_poll_seconds': 1,
    })())
    stop_event = threading.Event()
    stop_event.set()

    scheduler.run_forever(stop_event=stop_event, install_signal_handlers=False)

    assert db_path.exists()


def test_supervisor_exits_nonzero_when_a_required_child_exits(monkeypatch):
    class FakeEvent:
        def __init__(self):
            self.stopped = False

        def wait(self, _timeout):
            return self.stopped

        def set(self):
            self.stopped = True

    class FakeProcess:
        def __init__(self, code=None, pid=123):
            self.code = code
            self.pid = pid

        def poll(self):
            return self.code

    scheduler_process = FakeProcess(code=7, pid=100)
    api_process = FakeProcess(code=None, pid=101)
    processes = iter((scheduler_process, api_process))
    monkeypatch.setattr(start_railway, 'configure_environment', lambda: {
        'PORT': '8000', 'DATABASE_PATH': '/app/data/leads.sqlite3',
        'RAILWAY_VOLUME_MOUNT_PATH': '/app/data',
    })
    monkeypatch.setattr(start_railway, 'build_commands', lambda port: {
        'scheduler': ['python', '-m', 'leadfinder.scheduler'],
        'api': ['python', '-m', 'uvicorn'],
    })
    monkeypatch.setattr(start_railway.subprocess, 'Popen', lambda *args, **kwargs: next(processes))
    monkeypatch.setattr(start_railway.threading, 'Event', FakeEvent)
    monkeypatch.setattr(start_railway.signal, 'signal', lambda *args, **kwargs: None)
    monkeypatch.setattr(start_railway, '_stop_children', lambda children: None)

    assert start_railway.main() == 7
