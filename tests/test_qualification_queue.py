from datetime import datetime, timedelta, timezone
import httpx

from leadfinder.db import LeadDB
from leadfinder.models import SearchCandidate, Verification


def _add_passed_lead(db, index, now):
    url = f'https://www.facebook.com/posts/{index}'
    candidate = SearchCandidate(url, title=f'Lead {index}', source_country='us')
    verification = Verification(
        'PASS', True, False, False, None, 'Google date filter eligibility',
        f'Post {index}: I am looking for a paid beta reader for my novel. ' * 2,
        date_eligibility_basis='google_search_filter', date_confidence='provisional',
    )
    db.upsert(candidate, verification, now=now)
    return url, verification.post_text


def test_queue_enqueues_only_passing_public_leads_and_survives_reopen(tmp_path):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    path = str(tmp_path / 'queue.sqlite3')
    db = LeadDB(path)
    url, post_text = _add_passed_lead(db, 1, now)
    assert db.enqueue_qualification(url, post_text, now)
    assert not db.enqueue_qualification(url, post_text, now)
    assert db.qualification_queue_status()['queued'] == 1

    reopened = LeadDB(path)
    job = reopened.claim_qualification_batch(5, now, lock_seconds=600)
    assert len(job) == 1
    assert job[0]['post_url'] == url
    assert job[0]['post_text'] == post_text
    assert job[0]['attempt_count'] == 1
    assert reopened.qualification_queue_status()['processing'] == 1


def test_worker_lock_prevents_two_processes_claiming_at_once(tmp_path):
    db = LeadDB(str(tmp_path / 'locks.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    assert db.acquire_qualification_worker_lock('worker-a', now, 600)
    assert not db.acquire_qualification_worker_lock('worker-b', now + timedelta(seconds=2), 600)
    db.release_qualification_worker_lock('worker-a')
    assert db.acquire_qualification_worker_lock('worker-b', now + timedelta(seconds=3), 600)


def test_expired_job_lease_is_recovered_and_retry_limits_are_respected(tmp_path):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    db = LeadDB(str(tmp_path / 'recovery.sqlite3'))
    url, text = _add_passed_lead(db, 3, now)
    db.enqueue_qualification(url, text, now)
    claimed = db.claim_qualification_batch(5, now, lock_seconds=30)
    assert claimed[0]['attempt_count'] == 1

    recovered = db.claim_qualification_batch(5, now + timedelta(seconds=31), lock_seconds=30)
    assert recovered[0]['attempt_count'] == 2
    db.fail_qualification_jobs([recovered[0]['id']], '429', max_attempts=2, retry_delay_seconds=300,
                               now=now + timedelta(seconds=32))
    status = db.qualification_queue_status()
    assert status['failed'] == 1
    assert status['queued'] == 0


def test_upsert_without_new_ai_result_does_not_erase_previous_qualification(tmp_path):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    db = LeadDB(str(tmp_path / 'preserve.sqlite3'))
    url, _ = _add_passed_lead(db, 4, now)
    db.save_qualification(url, {
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Paid request',
        'evidence': 'original text', 'score': 80, 'score_breakdown': {'service_fit': 25}, 'confidence': 0.9,
    })
    candidate = SearchCandidate(url, title='Refreshed title')
    verification = Verification('PASS', True, False, False, None, 'Reverified', 'text')
    db.upsert(candidate, verification, qualification=None, now=now + timedelta(hours=1))
    row = db.get_lead(url)
    assert row['lead_score'] == 80
    assert row['service_match'] == 'Beta Reading'
    assert row['score_breakdown'] == '{"service_fit": 25}'


def test_scheduled_slot_is_unique_and_failed_slot_can_retry_after_backoff(tmp_path):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    db = LeadDB(str(tmp_path / 'schedule.sqlite3'))
    slot = now.isoformat()
    assert db.claim_scheduled_run('discovery', slot, now)
    assert not db.claim_scheduled_run('discovery', slot, now)
    db.finish_scheduled_run('discovery', slot, False, 'temporary network issue', now)
    assert not db.claim_scheduled_run('discovery', slot, now + timedelta(minutes=4))
    assert db.claim_scheduled_run('discovery', slot, now + timedelta(minutes=5))
    db.finish_scheduled_run('discovery', slot, True, now=now + timedelta(minutes=5))
    assert not db.claim_scheduled_run('discovery', slot, now + timedelta(minutes=6))


def test_discovery_lock_serializes_manual_and_scheduled_searches(tmp_path):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    db = LeadDB(str(tmp_path / 'discovery-lock.sqlite3'))
    assert db.acquire_discovery_lock('scheduled-run', now, lease_seconds=600)
    assert not db.acquire_discovery_lock('manual-run', now + timedelta(seconds=1), lease_seconds=600)
    db.release_discovery_lock('scheduled-run')
    assert db.acquire_discovery_lock('manual-run', now + timedelta(seconds=2), lease_seconds=600)


def test_operator_request_survives_restart_and_recovers_after_stale_running_state(tmp_path):
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    path = str(tmp_path / 'operator-recovery.sqlite3')
    first = LeadDB(path)
    request_id = first.enqueue_operator_request('SEARCH', {'query_ids': ['Q01'], 'countries': ['us']}, now)
    claimed = first.claim_next_operator_request(now)
    assert claimed['id'] == request_id
    assert claimed['action'] == 'SEARCH'

    reopened = LeadDB(path)
    assert reopened.claim_next_operator_request(now + timedelta(minutes=10)) is None
    recovered = reopened.claim_next_operator_request(now + timedelta(minutes=31))
    assert recovered['id'] == request_id
    assert reopened.get_operator_request(request_id)['status'] == 'RUNNING'


def test_dashboard_schema_extension_preserves_existing_v034_lead_row(tmp_path):
    import sqlite3
    path = tmp_path / 'v034-existing.sqlite3'
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE leads(
        id INTEGER PRIMARY KEY AUTOINCREMENT, post_url TEXT NOT NULL UNIQUE, title TEXT, snippet TEXT,
        query_id TEXT, source_country TEXT, post_date TEXT, post_age_days INTEGER,
        public_access_verified INTEGER NOT NULL DEFAULT 0, date_verified INTEGER NOT NULL DEFAULT 0,
        service_match TEXT, intent TEXT, summary TEXT, evidence TEXT, lead_score INTEGER,
        score_breakdown TEXT, confidence REAL, status TEXT NOT NULL, rejection_reason TEXT,
        first_seen_at TEXT NOT NULL, last_checked_at TEXT NOT NULL, notified_at TEXT,
        verification_http_status INTEGER, verification_requested_url TEXT, verification_final_url TEXT,
        verification_page_type TEXT, verification_evidence TEXT, verification_checked_at TEXT,
        date_eligibility_basis TEXT, search_date_filter_start TEXT, search_date_filter_end TEXT,
        date_confidence TEXT, search_query TEXT, search_executed_at TEXT, search_provider TEXT,
        search_result_date TEXT)""")
    conn.execute("INSERT INTO leads(id,post_url,title,status,first_seen_at,last_checked_at) VALUES(72,?,'Previous qualified lead','PASS','2026-12-20','2026-12-21')",
                 ('https://www.facebook.com/posts/v034-preserved',))
    conn.commit()
    conn.close()

    first = LeadDB(str(path))
    second = LeadDB(str(path))
    row = first.get_lead('https://www.facebook.com/posts/v034-preserved')
    tables = {item['name'] for item in first.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert row['id'] == 72
    assert row['title'] == 'Previous qualified lead'
    assert row['status'] == 'PASS'
    assert {'operator_requests', 'activity_log', 'process_heartbeats', 'operational_settings',
            'discovery_runs', 'discovery_lock'} <= tables
    assert len(second.list_leads()) == 1
