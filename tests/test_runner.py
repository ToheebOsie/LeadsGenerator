from datetime import datetime, timezone
from types import SimpleNamespace
import json
import leadfinder.run_search as runner
from leadfinder.models import SearchCandidate, Verification


class FakeDB:
    instance = None
    def __init__(self, path):
        self.rows = {}
        self.jobs = []
        FakeDB.instance = self
    def upsert(self, candidate, verification, qualification, now):
        self.rows[candidate.url] = (candidate, verification, qualification)
    def enqueue_qualification(self, url, post_text, now, outreach_context=''):
        row = self.rows[url]
        if row[1].status == 'PASS' and row[1].public_access_verified and post_text:
            self.jobs.append((url, post_text))
            return True
        return False
    def qualification_queue_status(self):
        return {'queued': len(self.jobs), 'processing': 0}
    def close(self):
        pass


class FakeSearch:
    def __init__(self, country, queries=None):
        self.country = country
        self.queries = queries if queries is not None else []
    def search(self, query, query_id, num):
        self.queries.append(query)
        return [SearchCandidate('https://www.facebook.com/posts/shared123', 'title', 'snippet', query_id, self.country)]


def _cfg(tmp_path, countries=('us', 'gb', 'ca', 'au')):
    return SimpleNamespace(
        database_path=str(tmp_path / 'leads.sqlite3'), ai_provider='groq', groq_api_key='test',
        search_provider='serper', search_countries=countries, search_country='us', max_post_age_days=30,
        min_lead_score=60, search_query_limit=6, search_results_per_query=10,
    )


def test_runner_cycles_countries_deduplicates_and_queues_without_calling_ai(tmp_path, monkeypatch):
    config = tmp_path / 'config'
    config.mkdir()
    (config / 'queries.json').write_text(json.dumps([{'id': 'Q1', 'query': 'site:facebook.com test'}]))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, 'settings', _cfg(tmp_path))
    monkeypatch.setattr(runner, 'LeadDB', FakeDB)
    countries, submitted = [], []
    def make_search(settings, country=None):
        countries.append(country)
        return FakeSearch(country, submitted)
    monkeypatch.setattr(runner, 'build_search_provider', make_search)
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(runner, 'verify_public_post', lambda candidate: Verification(
        'PASS', True, False, False, now, 'verified', 'I need a paid beta reader for my novel.'
    ))

    result = runner.run()

    assert countries == ['us', 'gb', 'ca', 'au']
    assert result['countries_searched'] == 4
    assert result['discovered'] == 1
    assert result['duplicates'] == 3
    assert result['qualified'] == 0
    assert result['queued'] == 1
    assert len(FakeDB.instance.jobs) == 1
    assert len(submitted) == 4
    assert all(' after:' in query and ' before:' in query for query in submitted)
    first_candidate = next(iter(FakeDB.instance.rows.values()))[0]
    assert first_candidate.source_country == 'us'
    assert first_candidate.search_provider == 'serper'
    assert first_candidate.search_query == submitted[0]


def _run_one_candidate(tmp_path, monkeypatch, verification):
    config = tmp_path / 'config'
    config.mkdir()
    (config / 'queries.json').write_text(json.dumps([{'id': 'Q1', 'query': 'site:facebook.com beta reader'}]))
    monkeypatch.chdir(tmp_path)
    cfg = _cfg(tmp_path, countries=('us',))
    monkeypatch.setattr(runner, 'settings', cfg)
    monkeypatch.setattr(runner, 'LeadDB', FakeDB)
    submitted = []
    monkeypatch.setattr(runner, 'build_search_provider', lambda settings, country=None: FakeSearch(country, submitted))
    monkeypatch.setattr(runner, 'verify_public_post', lambda candidate: verification)
    result = runner.run()
    return result, submitted


def test_timestamp_less_google_eligible_candidate_is_queued_not_called_inline(tmp_path, monkeypatch):
    verification = Verification(
        'PENDING', True, False, False, None,
        'Public post content exposed, publication date unavailable',
        'I need a paid beta reader for my novel. ' * 5,
    )
    result, submitted = _run_one_candidate(tmp_path, monkeypatch, verification)
    assert result['passed'] == 1 and result['queued'] == 1
    candidate, saved_verification, qualification = FakeDB.instance.rows[next(iter(FakeDB.instance.rows))]
    assert saved_verification.status == 'PASS'
    assert saved_verification.date_eligibility_basis == 'google_search_filter'
    assert saved_verification.date_confidence == 'provisional'
    assert candidate.search_query == submitted[0]
    assert qualification is None
    assert FakeDB.instance.jobs[0][1].startswith('I need a paid beta reader')


def test_runner_never_queues_explicitly_private_candidate(tmp_path, monkeypatch):
    verification = Verification('REJECT', False, False, True, None,
        'Explicit membership restriction', page_type='explicit_membership_restriction')
    result, _ = _run_one_candidate(tmp_path, monkeypatch, verification)
    assert result['rejected'] == 1 and result['passed'] == 0
    assert FakeDB.instance.jobs == []


def test_runner_does_not_queue_candidate_with_incomplete_date_provenance(tmp_path, monkeypatch):
    verification = Verification('PENDING', True, False, False, None,
        'Public post content exposed, publication date unavailable', 'Need a paid beta reader.' * 5)
    # The runner's hard filter changes this to PASS only when complete search provenance exists.
    # Disable provider provenance to reproduce an incomplete search execution context.
    cfg = _cfg(tmp_path, countries=('us',))
    cfg.search_provider = ''
    config = tmp_path / 'config'
    config.mkdir()
    (config / 'queries.json').write_text(json.dumps([{'id': 'Q1', 'query': 'site:facebook.com beta reader'}]))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, 'settings', cfg)
    monkeypatch.setattr(runner, 'LeadDB', FakeDB)
    monkeypatch.setattr(runner, 'build_search_provider', lambda settings, country=None: FakeSearch(country, []))
    monkeypatch.setattr(runner, 'verify_public_post', lambda candidate: verification)
    result = runner.run()
    assert result['pending'] == 1
    assert FakeDB.instance.jobs == []


def test_runner_can_execute_new_query_ids_outside_the_scheduled_default_set(tmp_path, monkeypatch):
    config = tmp_path / 'config'
    config.mkdir()
    queries = [
        {'id': f'Q{i:02d}', 'query': f'site:facebook.com core query {i}'}
        for i in range(1, 7)
    ] + [
        {'id': 'A01', 'query': 'site:facebook.com conflicting beta feedback'}
    ]
    (config / 'queries.json').write_text(json.dumps(queries))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, 'settings', _cfg(tmp_path, countries=('us',)))
    monkeypatch.setattr(runner, 'LeadDB', FakeDB)
    submitted = []
    monkeypatch.setattr(runner, 'build_search_provider', lambda settings, country=None: FakeSearch(country, submitted))
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(runner, 'verify_public_post', lambda candidate: Verification(
        'PASS', True, False, False, now, 'verified', 'Beta readers disagree about my novel.'
    ))

    result = runner.run(query_ids=['A01'], countries=['us'], trigger='manual')

    assert result['discovered'] == 1
    assert len(submitted) == 1
    assert 'conflicting beta feedback' in submitted[0]
    saved_candidate = next(iter(FakeDB.instance.rows.values()))[0]
    assert saved_candidate.query_id == 'A01'


def test_runner_rejects_manual_searches_over_configured_query_limit(tmp_path, monkeypatch):
    config = tmp_path / 'config'
    config.mkdir()
    queries = [{'id': f'Q{i:02d}', 'query': f'site:facebook.com query {i}'} for i in range(1, 8)]
    (config / 'queries.json').write_text(json.dumps(queries))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, 'settings', _cfg(tmp_path, countries=('us',)))

    try:
        runner.run(query_ids=['Q01', 'Q02', 'Q03', 'Q04', 'Q05', 'Q06', 'Q07'], countries=['us'])
    except ValueError as exc:
        assert 'At most 6 queries' in str(exc)
    else:
        raise AssertionError('Expected query limit validation to reject oversized manual run')
