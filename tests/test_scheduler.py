from datetime import datetime, timezone
from types import SimpleNamespace

import leadfinder.scheduler as scheduler
from leadfinder.db import LeadDB


def test_scheduler_runs_search_at_configured_utc_slot_and_worker_on_five_minute_boundary(tmp_path, monkeypatch):
    cfg = SimpleNamespace(
        search_schedule_utc=('12:00', '21:00'),
        search_misfire_grace_minutes=90,
        ai_batch_interval_minutes=5,
    )
    monkeypatch.setattr(scheduler, 'settings', cfg)
    search_calls, worker_calls = [], []
    monkeypatch.setattr(scheduler, 'run_search', lambda trigger='manual', **kwargs: search_calls.append(trigger) or {'queued': 5})
    monkeypatch.setattr(scheduler, 'process_qualification_batch', lambda now=None: worker_calls.append(now) or {'completed': 5})
    db = LeadDB(str(tmp_path / 'scheduler.sqlite3'))
    now = datetime(2026, 12, 28, 12, 5, 12, tzinfo=timezone.utc)

    first = scheduler.run_due_jobs(db, now)
    second = scheduler.run_due_jobs(db, now)

    assert first == {'search_runs': 1, 'search_errors': 0, 'worker_runs': 1, 'worker_errors': 0, 'operator_runs': 0, 'operator_errors': 0}
    assert second == {'search_runs': 0, 'search_errors': 0, 'worker_runs': 0, 'worker_errors': 0, 'operator_runs': 0, 'operator_errors': 0}
    assert search_calls == ['scheduled']
    assert worker_calls == [now]


def test_scheduler_uses_utc_and_ignores_expired_missed_search_window(monkeypatch):
    monkeypatch.setattr(scheduler, 'settings', SimpleNamespace(
        search_schedule_utc=('12:00', '21:00'), search_misfire_grace_minutes=30,
        ai_batch_interval_minutes=5,
    ))
    now = datetime(2026, 12, 28, 14, 0, tzinfo=timezone.utc)
    assert scheduler._search_slots(now) == []
    assert scheduler._qualification_slot(now).startswith('2026-12-28T14:00:00')


def test_scheduler_runs_evening_search_at_21_utc(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, 'settings', SimpleNamespace(
        search_schedule_utc=('12:00', '21:00'), search_misfire_grace_minutes=90,
        ai_batch_interval_minutes=5,
    ))
    calls = []
    monkeypatch.setattr(scheduler, 'run_search', lambda trigger='manual', **kwargs: calls.append(trigger) or {})
    monkeypatch.setattr(scheduler, 'process_qualification_batch', lambda now=None: {})
    db = LeadDB(str(tmp_path / 'evening.sqlite3'))
    outcome = scheduler.run_due_jobs(db, datetime(2026, 12, 28, 21, 0, 5, tzinfo=timezone.utc))
    assert outcome['search_runs'] == 1
    assert calls == ['scheduled']



def test_dashboard_manual_search_request_is_claimed_and_recorded_by_scheduler(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, 'settings', SimpleNamespace(
        search_schedule_utc=('12:00', '21:00'), search_misfire_grace_minutes=0,
        ai_batch_interval_minutes=5,
    ))
    db = LeadDB(str(tmp_path / 'operator.sqlite3'))
    request_id = db.enqueue_operator_request('SEARCH', {
        'query_ids': ['Q02'], 'countries': ['gb'],
    }, datetime(2026, 12, 28, 10, tzinfo=timezone.utc))
    calls = []
    monkeypatch.setattr(scheduler, 'run_search', lambda query_ids=None, countries=None, trigger='manual':
                        calls.append((query_ids, countries, trigger)) or {'discovered': 3})
    monkeypatch.setattr(scheduler, 'process_qualification_batch', lambda now=None, force=False: {})

    result = scheduler.run_due_jobs(db, datetime(2026, 12, 28, 10, 1, tzinfo=timezone.utc))
    request = db.get_operator_request(request_id)

    assert result['operator_runs'] == 1
    assert calls == [(['Q02'], ['gb'], 'manual')]
    assert request['status'] == 'COMPLETED'
    assert request['result']['discovered'] == 3


def test_dashboard_manual_batch_can_run_while_automatic_qualification_is_paused(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, 'settings', SimpleNamespace(
        search_schedule_utc=('12:00', '21:00'), search_misfire_grace_minutes=0,
        ai_batch_interval_minutes=5,
    ))
    db = LeadDB(str(tmp_path / 'operator-batch.sqlite3'))
    db.set_operational_setting('qualification_paused', 'true')
    request_id = db.enqueue_operator_request('PROCESS_BATCH', {})
    called = []
    monkeypatch.setattr(scheduler, 'process_qualification_batch', lambda now=None, force=False:
                        called.append(force) or {'claimed': 1, 'completed': 1})
    monkeypatch.setattr(scheduler, 'run_search', lambda **kwargs: {})

    result = scheduler.run_due_jobs(db, datetime(2026, 12, 28, 10, 1, tzinfo=timezone.utc))

    assert result['operator_runs'] == 1
    assert called == [True]
    assert db.get_operator_request(request_id)['status'] == 'COMPLETED'
    slot = scheduler._qualification_slot(datetime(2026, 12, 28, 10, 1, tzinfo=timezone.utc))
    assert not db.claim_scheduled_run('qualification_batch', slot, datetime(2026, 12, 28, 10, 1, tzinfo=timezone.utc))


def test_busy_operator_request_is_deferred_not_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, 'settings', SimpleNamespace(
        search_schedule_utc=('12:00', '21:00'), search_misfire_grace_minutes=0,
        ai_batch_interval_minutes=5,
    ))
    db = LeadDB(str(tmp_path / 'operator-wait.sqlite3'))
    request_id = db.enqueue_operator_request('SEARCH', {'query_ids': ['Q01'], 'countries': ['us']})
    monkeypatch.setattr(scheduler, 'run_search', lambda **kwargs: {'lock_busy': True})
    monkeypatch.setattr(scheduler, 'process_qualification_batch', lambda now=None, force=False: {})

    result = scheduler.run_due_jobs(db, datetime(2026, 12, 28, 10, 1, tzinfo=timezone.utc))

    request = db.get_operator_request(request_id)
    assert request['status'] == 'QUEUED'
    assert 'waiting' in request['last_error']
    assert result['operator_runs'] == 0
    assert any(item['event'] == 'operator.deferred' for item in db.list_activity(10))
