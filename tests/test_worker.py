from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import httpx

from leadfinder.db import LeadDB
from leadfinder.models import SearchCandidate, Verification
import leadfinder.worker as worker


class FakeQualifier:
    def __init__(self, omit=()):
        self.calls = []
        self.omit = set(omit)
    def qualify_batch(self, candidates):
        self.calls.append(candidates)
        return {
            item['candidate_id']: {
                'service_match': 'Beta Reading', 'intent': 'explicit_request',
                'summary': f'Paid beta reading request {item["candidate_id"]}',
                'score': 82, 'score_breakdown': {
                    'explicit_buying_intent': 28, 'service_fit': 24,
                    'problem_specificity': 13, 'willingness_to_pay': 12,
                    'readiness_urgency': 0, 'target_market_fit': 0,
                },
                'evidence_quotes': {
                    'buying_intent': 'paid beta reader', 'service_fit': 'beta reader',
                    'problem_specificity': "my novel's middle is dragging", 'willingness_to_pay': 'I can pay $250',
                    'readiness_urgency': '', 'author_location': '',
                },
                'confidence': 0.9, 'evidence': item['post_text'],
            }
            for item in candidates if item['candidate_id'] not in self.omit
        }


class FakeNotifier:
    def __init__(self): self.sent = []
    def send_lead(self, lead):
        self.sent.append(lead)
        return True


def _settings(monkeypatch):
    cfg = SimpleNamespace(
        ai_provider='groq', groq_api_key='key', gemini_api_key='',
        ai_batch_size=5, ai_worker_lock_seconds=900, ai_max_attempts=4,
        ai_retry_base_seconds=300, ai_batch_interval_minutes=5,
        telegram_bot_token='token', telegram_chat_id='chat', min_lead_score=60,
    )
    monkeypatch.setattr(worker, 'settings', cfg)


def _seed(db, count=7, now=None):
    now = now or datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    for index in range(count):
        url = f'https://www.facebook.com/posts/worker-{index}'
        text = f"Post {index}: seeking a paid beta reader because my novel's middle is dragging; I can pay $250."
        db.upsert(SearchCandidate(url, title=f'Lead {index}'), Verification(
            'PASS', True, False, False, None, 'eligible', text,
            date_eligibility_basis='google_search_filter', date_confidence='provisional',
        ), now=now)
        assert db.enqueue_qualification(url, text, now)


def test_worker_sends_five_candidates_in_one_request_and_leaves_rest_queued(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'worker.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 7, now)
    qualifier, notifier = FakeQualifier(), FakeNotifier()

    result = worker.process_qualification_batch(db, qualifier, notifier, now)

    assert result['claimed'] == 5
    assert result['completed'] == 5
    assert len(qualifier.calls) == 1
    assert len(qualifier.calls[0]) == 5
    assert result['notifications_sent'] == 5
    assert db.qualification_queue_status()['queued'] == 2
    assert db.qualification_queue_status()['completed'] == 5
    completed_jobs = db.conn.execute("SELECT post_text FROM qualification_jobs WHERE status='COMPLETED'").fetchall()
    assert all(row['post_text'] == '' for row in completed_jobs)
    assert len(notifier.sent) == 5


def test_worker_retries_only_candidate_missing_from_partial_batch_result(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'partial.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 3, now)
    jobs = db.claim_qualification_batch(3, now)
    omitted_id = str(jobs[1]['id'])
    # Avoid double-claim: return the rows to the queue before using the worker.
    for job in jobs:
        db.fail_qualification_jobs([job['id']], 'reset', 5, 1, now)
    qualifier = FakeQualifier(omit=[omitted_id])
    result = worker.process_qualification_batch(db, qualifier, FakeNotifier(), now + timedelta(seconds=2))
    assert result['completed'] == 2
    assert result['retried'] == 1
    status = db.qualification_queue_status()
    assert status['completed'] == 2
    assert status['queued'] == 1


def test_worker_respects_retry_after_on_provider_rate_limit(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / '429.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 2, now)

    class RateLimited:
        def qualify_batch(self, candidates):
            response = httpx.Response(429, headers={'retry-after': '900'}, request=httpx.Request('POST', 'https://api.test'))
            raise httpx.HTTPStatusError('429 Too Many Requests', request=response.request, response=response)

    result = worker.process_qualification_batch(db, RateLimited(), FakeNotifier(), now)
    assert result['retried'] == 2
    assert db.qualification_queue_status()['queued'] == 2
    next_time = datetime.fromisoformat(db.qualification_queue_status()['next_attempt_at'])
    assert (next_time - now).total_seconds() == 900


def test_worker_lock_busy_does_not_claim_jobs(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'busy.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 1, now)
    db.acquire_qualification_worker_lock('other', now, 900)
    result = worker.process_qualification_batch(db, FakeQualifier(), FakeNotifier(), now)
    assert result['lock_busy'] is True
    assert db.qualification_queue_status()['queued'] == 1


def test_notification_failure_does_not_reopen_completed_ai_job(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'notify.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 1, now)

    class BrokenNotifier:
        def send_lead(self, lead): raise RuntimeError('Telegram offline')

    result = worker.process_qualification_batch(db, FakeQualifier(), BrokenNotifier(), now)
    assert result['completed'] == 1
    assert db.qualification_queue_status()['completed'] == 1
    assert len(db.list_pending_notifications(60)) == 1


def test_automatic_worker_respects_dashboard_pause_but_manual_force_runs(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'paused.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 1, now)
    db.set_operational_setting('qualification_paused', 'true')
    qualifier = FakeQualifier()

    automatic = worker.process_qualification_batch(db, qualifier, FakeNotifier(), now)
    manual = worker.process_qualification_batch(db, qualifier, FakeNotifier(), now, force=True)

    assert automatic['paused'] is True
    assert automatic['claimed'] == 0
    assert manual['completed'] == 1
    assert len(qualifier.calls) == 1


def test_paused_worker_still_retries_pending_telegram_notifications(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'paused-notification.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 1, now)
    from leadfinder.qualify import normalise_qualification
    source = "Post 0: seeking a paid beta reader because my novel's middle is dragging; I can pay $250."
    db.save_qualification('https://www.facebook.com/posts/worker-0', normalise_qualification({
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Paid request',
        'score_breakdown': {
            'explicit_buying_intent': 28, 'service_fit': 24, 'problem_specificity': 13,
            'willingness_to_pay': 12, 'readiness_urgency': 0, 'target_market_fit': 0,
        },
        'evidence_quotes': {
            'buying_intent': 'paid beta reader', 'service_fit': 'beta reader',
            'problem_specificity': "my novel's middle is dragging", 'willingness_to_pay': 'I can pay $250',
            'readiness_urgency': '', 'author_location': '',
        },
        'confidence': 0.9,
    }, source, source_url='https://www.facebook.com/author/posts/worker-0'))
    db.set_operational_setting('qualification_paused', 'true')
    notifier = FakeNotifier()

    result = worker.process_qualification_batch(db, FakeQualifier(), notifier, now)

    assert result['paused'] is True
    assert result['notifications_sent'] == 1
    assert len(notifier.sent) == 1


class MultiRecipientNotifier:
    def __init__(self, fail=()):
        self.fail = set(fail)
        self.attempts = []

    def send_lead_to(self, chat_id, lead):
        self.attempts.append(chat_id)
        if chat_id in self.fail:
            raise RuntimeError(f'temporary failure for {chat_id}')
        return True


def test_multi_recipient_delivery_retries_only_failed_recipient(tmp_path, monkeypatch):
    _settings(monkeypatch)
    worker.settings.telegram_chat_ids = ('chat-a', 'chat-b', 'chat-c')
    db = LeadDB(str(tmp_path / 'multi-recipient.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    _seed(db, 1, now)

    first_notifier = MultiRecipientNotifier(fail=('chat-b',))
    first = worker.process_qualification_batch(db, FakeQualifier(), first_notifier, now)

    url = 'https://www.facebook.com/posts/worker-0'
    assert first['completed'] == 1
    assert first['notifications_sent'] == 0  # not complete until every recipient succeeds
    assert first_notifier.attempts == ['chat-a', 'chat-b', 'chat-c']
    assert db.get_lead(url)['notified_at'] is None
    assert db.list_telegram_delivered_recipients(url) == {'chat-a', 'chat-c'}
    failed = db.conn.execute(
        'SELECT attempts,last_error FROM telegram_deliveries WHERE post_url=? AND chat_id=?',
        (url, 'chat-b'),
    ).fetchone()
    assert failed['attempts'] == 1
    assert 'temporary failure' in failed['last_error']

    second_notifier = MultiRecipientNotifier()
    second = worker.process_qualification_batch(
        db, FakeQualifier(), second_notifier, now + timedelta(minutes=5)
    )

    assert second['claimed'] == 0
    assert second['notifications_sent'] == 1
    assert second_notifier.attempts == ['chat-b']
    assert db.get_lead(url)['notified_at'] is not None
    assert db.list_telegram_delivered_recipients(url) == {'chat-a', 'chat-b', 'chat-c'}
    retried = db.conn.execute(
        'SELECT attempts,delivered_at,last_error FROM telegram_deliveries WHERE post_url=? AND chat_id=?',
        (url, 'chat-b'),
    ).fetchone()
    assert retried['attempts'] == 2
    assert retried['delivered_at'] is not None
    assert retried['last_error'] is None


def test_worker_rechecks_and_blocks_provider_claim_for_free_exchange(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'provider-bypass.sqlite3'))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    url = 'https://www.facebook.com/author/posts/free-swap'
    source = 'I need a free beta reader for my novel and can swap reads in return.'
    db.upsert(SearchCandidate(url), Verification(
        'PASS', True, False, False, None, 'eligible', source,
        date_eligibility_basis='google_search_filter', date_confidence='provisional',
    ), now=now)
    db.enqueue_qualification(url, source, now)

    class DishonestProvider:
        def qualify_batch(self, candidates):
            return {candidates[0]['candidate_id']: {
                'service_match': 'Beta Reading', 'intent': 'explicit_request',
                'summary': 'This is a paid customer',
                'score_breakdown': {
                    'explicit_buying_intent': 30, 'service_fit': 25,
                    'problem_specificity': 15, 'willingness_to_pay': 15,
                    'readiness_urgency': 10, 'target_market_fit': 5,
                },
                'evidence_quotes': {
                    'buying_intent': 'I need a free beta reader',
                    'service_fit': 'beta reader', 'problem_specificity': 'my novel',
                    'willingness_to_pay': 'free beta reader',
                    'readiness_urgency': 'my novel', 'author_location': '',
                },
                'confidence': 0.99, 'notification_eligible': True,
            }}

    notifier = FakeNotifier()
    result = worker.process_qualification_batch(db, DishonestProvider(), notifier, now)

    stored = db.get_lead(url)
    assert result['completed'] == 1
    assert stored['qualification_classification'] == 'not_qualified'
    assert stored['notification_eligible'] == 0
    assert stored['qualification_block_reason'].startswith('Free, unpaid')
    assert db.list_pending_notifications(60) == []
    assert notifier.sent == []


def test_worker_persists_recovered_paraphrase_evidence_and_recomputed_score(tmp_path, monkeypatch):
    import json
    from leadfinder.qualify import _parse_results

    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'evidence-recovery-worker.sqlite3'))
    now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    url = 'https://www.facebook.com/posts/paraphrased-evidence'
    source = "I am seeking a paid beta reader because my novel’s middle is dragging; I can pay $250."
    db.upsert(SearchCandidate(url, title='Paraphrased evidence case'), Verification(
        'PASS', True, False, False, None, 'eligible', source,
        date_eligibility_basis='google_search_filter', date_confidence='provisional',
    ), now=now)
    db.enqueue_qualification(url, source, now)

    class ParaphrasedProvider:
        def qualify_batch(self, candidates):
            return _parse_results({'results': [{
                'candidate_id': candidates[0]['candidate_id'],
                'service_match': 'Beta Reading',
                'intent': 'explicit_request',
                'summary': 'The author seeks paid beta reading.',
                'score_breakdown': {
                    'explicit_buying_intent': 0, 'service_fit': 0,
                    'problem_specificity': 0, 'willingness_to_pay': 0,
                    'readiness_urgency': 0, 'target_market_fit': 0,
                },
                'evidence_quotes': {
                    'buying_intent': 'The author is seeking a paid beta reader.',
                    'service_fit': 'beta reader',
                    'problem_specificity': "The novel's middle is dragging.",
                    'willingness_to_pay': 'I can pay $250.',
                    'readiness_urgency': '',
                    'author_location': '',
                },
                'confidence': 0.95,
            }]}, candidates)

    notifier = FakeNotifier()
    result = worker.process_qualification_batch(db, ParaphrasedProvider(), notifier, now)
    stored = db.get_lead(url)

    assert result['completed'] == 1
    assert result['notifications_sent'] == 1
    assert stored['lead_score'] == 85
    assert stored['qualification_classification'] == 'qualified_lead'
    assert stored['qualification_completed_at'] is not None
    assert stored['notification_eligible'] == 1
    assert json.loads(stored['evidence_quotes'])['buying_intent'] == 'seeking a paid beta reader'
    explanations = json.loads(stored['score_explanations'])
    assert 'Model wording was approximate' in explanations['explicit_buying_intent']
    assert notifier.sent[0]['score'] == 85


def test_worker_recovers_empty_model_evidence_quotes_from_original_post_and_persists_score(tmp_path, monkeypatch):
    _settings(monkeypatch)
    db = LeadDB(str(tmp_path / 'worker-empty-evidence.sqlite3'))
    now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    url = 'https://www.facebook.com/posts/worker-empty-evidence'
    source = (
        "I am seeking a paid beta reader because my novel's middle is dragging; "
        "I can pay $250."
    )
    db.upsert(SearchCandidate(url, title='Empty evidence quote case'), Verification(
        'PASS', True, False, False, None, 'eligible', source,
        date_eligibility_basis='google_search_filter', date_confidence='provisional',
    ), now=now)
    # Simulate the v0.3.10 historical zero-score row, then exercise the operator
    # recovery queue rather than simply inserting a brand-new job.
    db.save_qualification(url, {
        'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'Historical zero score',
        'evidence': source, 'score': 0, 'score_breakdown': {}, 'score_explanations': {},
        'confidence': 0.95, 'qualification_classification': 'not_qualified',
        'notification_eligible': False, 'qualification_review_required': False,
        'qualification_block_reason': 'Historical scoring result.',
        'qualification_prompt_version': '3',
    })
    assert db.requeue_zero_score_qualifications(limit=500, now=now) == 1

    class EmptyEvidenceProvider:
        def qualify_batch(self, candidates):
            item = candidates[0]
            return {item['candidate_id']: {
                'service_match': 'Beta Reading',
                'intent': 'explicit_request',
                'summary': 'The author is seeking paid beta reading.',
                'score_breakdown': {key: 0 for key in (
                    'explicit_buying_intent', 'service_fit', 'problem_specificity',
                    'willingness_to_pay', 'readiness_urgency', 'target_market_fit',
                )},
                'evidence_quotes': {key: '' for key in (
                    'buying_intent', 'service_fit', 'problem_specificity',
                    'willingness_to_pay', 'readiness_urgency', 'author_location',
                )},
                'confidence': 0.95,
            }}

    notifier = FakeNotifier()
    result = worker.process_qualification_batch(db, EmptyEvidenceProvider(), notifier, now)
    stored = db.get_lead(url)

    assert result['completed'] == 1
    assert stored['lead_score'] == 85
    assert stored['qualification_classification'] == 'qualified_lead'
    assert stored['notification_eligible'] == 1
    assert stored['qualification_completed_at'] is not None
    assert stored['qualification_prompt_version'] == '8'
    assert notifier.sent and notifier.sent[0]['score'] == 85
    import json
    explanations = json.loads(stored['score_explanations'])
    assert 'deterministic rule located' in explanations['explicit_buying_intent']
    assert json.loads(stored['evidence_quotes'])['buying_intent'] in source
