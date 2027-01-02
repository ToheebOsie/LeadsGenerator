from fastapi.testclient import TestClient
from types import SimpleNamespace

import leadfinder.app as dashboard
from leadfinder.db import LeadDB


def _settings(tmp_path, token='test-dashboard-token'):
    return SimpleNamespace(
        database_path=str(tmp_path / 'dashboard.sqlite3'),
        max_post_age_days=30,
        search_provider='serper',
        dashboard_api_token=token,
        search_schedule_utc=('12:00', '21:00'),
        search_countries=('us', 'gb', 'ca', 'au'),
        search_country='us',
        search_query_limit=6,
        scheduler_heartbeat_stale_seconds=60,
        scheduler_poll_seconds=10,
        ai_provider='gemini',
        gemini_model='gemini-test',
        groq_model='groq-test',
        ai_batch_size=5,
        ai_batch_interval_minutes=5,
    )


def test_dashboard_root_serves_operator_ui():
    client = TestClient(dashboard.app)
    response = client.get('/')
    assert response.status_code == 200
    assert 'Lead discovery, under control.' in response.text
    assert client.get('/static/dashboard.css').status_code == 200
    js = client.get('/static/dashboard.js')
    assert js.status_code == 200
    assert 'View breakdown' in js.text
    assert 'score_explanations' in js.text
    assert 'qualification_review_status' in js.text
    assert 'Recheck queued' in js.text
    assert 'diagnostic_opportunity' in js.text
    assert 'lead-outreach' in js.text
    css = client.get('/static/dashboard.css')
    assert '.score-inspector' in css.text
    assert '.qualification-diagnostic_opportunity' in css.text
    assert '.lead-outreach' in css.text
    assert '(() =>' not in css.text


def test_admin_routes_require_dashboard_token(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    client = TestClient(dashboard.app)

    assert client.get('/admin/overview').status_code == 401
    response = client.get('/admin/overview', headers={'X-Admin-Token': 'test-dashboard-token'})
    assert response.status_code == 200
    assert response.json()['qualification']['provider'] == 'gemini'
    health = client.get('/health').json()
    assert health['version'] == '0.4.0'
    assert health['qualification_policy_version'] == '8'


def test_manual_search_is_persisted_and_country_query_selection_validated(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    monkeypatch.setattr(dashboard, '_load_query_templates', lambda: [
        {'id': 'Q01', 'category': 'direct_editor', 'query': 'site:facebook.com editor'},
        {'id': 'Q02', 'category': 'beta', 'query': 'site:facebook.com beta reader'},
    ])
    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}

    invalid = client.post('/admin/search', headers=headers, json={'query_ids': ['NOT_REAL'], 'countries': ['gb']})
    assert invalid.status_code == 422

    response = client.post('/admin/search', headers=headers, json={'query_ids': ['Q02'], 'countries': ['gb']})
    assert response.status_code == 200
    request_id = response.json()['request_id']

    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    request = db.get_operator_request(request_id)
    assert request['action'] == 'SEARCH'
    assert request['payload'] == {'query_ids': ['Q02'], 'countries': ['gb']}
    assert request['status'] == 'QUEUED'


def test_dashboard_pause_resume_and_retry_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}

    paused = client.post('/admin/qualification/pause', headers=headers, json={})
    assert paused.status_code == 200 and paused.json()['paused'] is True
    resumed = client.post('/admin/qualification/resume', headers=headers, json={})
    assert resumed.status_code == 200 and resumed.json()['paused'] is False

    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    assert db.get_operational_setting('qualification_paused') == 'false'
    assert len(db.list_activity(10)) >= 2


def test_dashboard_token_missing_is_a_clear_configuration_error(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path, token=''))
    client = TestClient(dashboard.app)
    response = client.get('/admin/overview', headers={'X-Admin-Token': 'anything'})
    assert response.status_code == 503
    assert 'DASHBOARD_API_TOKEN' in response.json()['detail']


def test_failed_job_can_be_retried_through_admin_api(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from leadfinder.models import SearchCandidate, Verification

    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    url = 'https://www.facebook.com/posts/dashboard-retry'
    text = 'I am seeking a paid developmental editor for my novel manuscript.'
    db.upsert(SearchCandidate(url, title='Retry me'), Verification(
        'PASS', True, False, False, None, 'eligible', text,
        date_eligibility_basis='google_search_filter', date_confidence='provisional',
    ), now=datetime(2026, 12, 28, 10, tzinfo=timezone.utc))
    assert db.enqueue_qualification(url, text, datetime(2026, 12, 28, 10, tzinfo=timezone.utc))
    job = db.claim_qualification_batch(1, datetime(2026, 12, 28, 10, tzinfo=timezone.utc))[0]
    db.fail_qualification_jobs([job['id']], 'provider limit reached', max_attempts=1,
                               retry_delay_seconds=300, now=datetime(2026, 12, 28, 10, tzinfo=timezone.utc))

    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}
    failed = client.get('/admin/jobs?status=FAILED', headers=headers)
    assert failed.status_code == 200 and failed.json()['jobs'][0]['id'] == job['id']
    retried = client.post(f"/admin/jobs/{job['id']}/retry", headers=headers, json={})
    assert retried.status_code == 200
    assert db.qualification_queue_status()['queued'] == 1


def test_dashboard_overview_reports_scheduler_heartbeat_and_next_search(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    now = datetime.now(timezone.utc)
    db.update_process_heartbeat('scheduler', 'scheduler-test', now.isoformat(), {'phase': 'idle'}, now)
    client = TestClient(dashboard.app)
    response = client.get('/admin/overview', headers={'X-Admin-Token': 'test-dashboard-token'})
    assert response.status_code == 200
    payload = response.json()
    assert payload['scheduler']['online'] is True
    assert payload['discovery']['next_search_utc']
    assert payload['qualification']['queue']['total'] == 0


def test_admin_query_catalog_exposes_new_author_lead_searches_beyond_scheduled_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    catalog = [
        {'id': f'Q{i:02d}', 'group': 'core', 'query': f'site:facebook.com core {i}'}
        for i in range(1, 11)
    ] + [
        {'id': f'A{i:02d}', 'group': 'author_pain_points', 'group_label': 'Author pain-point searches',
         'name': f'Pain point {i}', 'query': f'site:facebook.com pain point {i}'}
        for i in range(1, 11)
    ]
    monkeypatch.setattr(dashboard, '_load_query_templates', lambda: catalog)
    client = TestClient(dashboard.app)
    response = client.get('/admin/queries', headers={'X-Admin-Token': 'test-dashboard-token'})

    assert response.status_code == 200
    payload = response.json()
    assert len(payload['queries']) == 20
    assert payload['default_query_ids'] == [f'Q{i:02d}' for i in range(1, 7)]
    assert payload['max_queries_per_run'] == 6
    assert payload['queries'][-1]['id'] == 'A10'


def test_manual_search_can_select_expansion_query_and_enforces_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    monkeypatch.setattr(dashboard, '_load_query_templates', lambda: [
        {'id': f'Q{i:02d}', 'query': f'site:facebook.com core {i}'} for i in range(1, 7)
    ] + [
        {'id': 'A01', 'query': 'site:facebook.com conflicting beta feedback'}
    ])
    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}

    accepted = client.post('/admin/search', headers=headers, json={'query_ids': ['A01'], 'countries': ['gb']})
    assert accepted.status_code == 200

    too_many = client.post('/admin/search', headers=headers, json={
        'query_ids': ['Q01', 'Q02', 'Q03', 'Q04', 'Q05', 'Q06', 'A01'], 'countries': ['gb']
    })
    assert too_many.status_code == 422
    assert 'At most 6 queries' in too_many.json()['detail']


def test_admin_leads_api_returns_newest_first_25_row_pages_and_filtered_totals(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from leadfinder.models import SearchCandidate, Verification

    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    base = datetime(2026, 12, 29, 8, tzinfo=timezone.utc)
    for index in range(27):
        url = f'https://www.facebook.com/posts/page-{index:02d}'
        db.upsert(
            SearchCandidate(url, title=f'Lead {index:02d}', source_country='gb'),
            Verification('PASS', True, False, False, None, 'eligible', f'Public text {index}'),
            now=base + timedelta(minutes=index),
        )

    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}
    first = client.get('/admin/leads?limit=25&offset=0', headers=headers)
    assert first.status_code == 200
    first_payload = first.json()
    assert first_payload['total'] == 27
    assert first_payload['limit'] == 25
    assert first_payload['offset'] == 0
    assert len(first_payload['leads']) == 25
    assert first_payload['leads'][0]['title'] == 'Lead 26'
    assert first_payload['leads'][-1]['title'] == 'Lead 02'
    assert first_payload['leads'][0]['discovered_at'] == '2026-12-29T08:26:00+00:00'

    second = client.get('/admin/leads?limit=25&offset=25', headers=headers)
    assert second.status_code == 200
    assert second.json()['total'] == 27
    assert [lead['title'] for lead in second.json()['leads']] == ['Lead 01', 'Lead 00']

    filtered = client.get('/admin/leads?status=PASS&q=Lead%2001', headers=headers)
    assert filtered.status_code == 200
    assert filtered.json()['total'] == 1
    assert [lead['title'] for lead in filtered.json()['leads']] == ['Lead 01']


def test_admin_leads_api_caps_page_size_at_25(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}

    response = client.get('/admin/leads?limit=30', headers=headers)
    assert response.status_code == 422


def test_admin_leads_api_exposes_score_breakdown_and_completed_zero_score(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    from leadfinder.models import SearchCandidate, Verification

    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    url = 'https://www.facebook.com/posts/dashboard-zero-score'
    db.upsert(
        SearchCandidate(url, title='Reviewed, but not qualified'),
        Verification('PASS', True, False, False, None, 'eligible', 'General writing discussion.'),
        now=datetime(2026, 12, 29, 11, tzinfo=timezone.utc),
    )
    explanations = {'explicit_buying_intent': 'No commercial request in the source.'}
    db.save_qualification(url, {
        'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'No relevant request.',
        'evidence': 'General writing discussion.', 'score': 0,
        'score_breakdown': {'explicit_buying_intent': 0, 'service_fit': 0},
        'score_explanations': explanations, 'evidence_quotes': {}, 'confidence': 0.9,
        'qualification_classification': 'not_qualified', 'notification_eligible': False,
        'qualification_review_required': False, 'qualification_block_reason': 'No relevant service match.',
        'qualification_provider': 'gemini', 'qualification_model': 'gemini-test',
        'qualification_prompt_version': '3',
    })

    response = TestClient(dashboard.app).get(
        '/admin/leads', headers={'X-Admin-Token': 'test-dashboard-token'}
    )
    assert response.status_code == 200
    lead = next(item for item in response.json()['leads'] if item['post_url'] == url)
    assert lead['lead_score'] == 0
    assert lead['qualification_review_status'] == 'completed'
    assert lead['qualification_completed_at']
    assert json.loads(lead['score_explanations']) == explanations


def test_admin_can_queue_completed_zero_score_leads_for_requalification(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from leadfinder.models import SearchCandidate, Verification

    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    url = 'https://www.facebook.com/posts/dashboard-zero-recheck'
    text = 'I am seeking a paid beta reader for my novel.'
    db.upsert(SearchCandidate(url, title='Zero score lead'), Verification(
        'PASS', True, False, False, None, 'eligible', text,
    ), now=datetime(2026, 12, 29, 12, tzinfo=timezone.utc))
    db.save_qualification(url, {
        'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'Old zero score',
        'evidence': text, 'score': 0, 'score_breakdown': {}, 'score_explanations': {},
        'confidence': 0.9, 'qualification_classification': 'not_qualified',
        'notification_eligible': False, 'qualification_review_required': False,
        'qualification_block_reason': 'Old policy result',
    })

    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}
    response = client.post('/admin/leads/requalify-zero-scores', headers=headers, json={})
    assert response.status_code == 200
    assert response.json()['queued'] == 1
    assert client.get('/admin/leads', headers=headers).json()['leads'][0]['qualification_job_status'] == 'QUEUED'
    assert client.post('/admin/leads/requalify-zero-scores', headers=headers, json={}).json()['queued'] == 0


def test_overview_counts_diagnostic_opportunities_and_admin_leads_include_outreach_routes(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    from leadfinder.models import SearchCandidate, Verification

    monkeypatch.setattr(dashboard, 'settings', _settings(tmp_path))
    db = LeadDB(str(tmp_path / 'dashboard.sqlite3'))
    url = 'https://www.reddit.com/r/writing/comments/diagnostic/post/'
    db.upsert(SearchCandidate(url, title='Manuscript feedback'), Verification(
        'PASS', True, False, False, datetime(2026, 12, 29, tzinfo=timezone.utc),
        'verified', 'My novel needs developmental feedback.',
    ))
    pathways = {'emails': ['author@novelmail.co.uk'], 'google_docs': [], 'dm_invited': False,
                'public_comment_platform': None}
    db.save_qualification(url, {
        'service_match': 'Manuscript Diagnostic', 'intent': 'problem_discussion',
        'summary': 'A diagnostic opportunity.', 'score': 40, 'confidence': 0.9,
        'qualification_classification': 'diagnostic_opportunity',
        'qualification_review_required': True, 'notification_eligible': True,
        'has_actionable_pathway': True, 'outreach_pathways': pathways,
        'recommended_action': 'Send a personalized email.',
    })

    client = TestClient(dashboard.app)
    headers = {'X-Admin-Token': 'test-dashboard-token'}
    overview = client.get('/admin/overview', headers=headers).json()
    leads = client.get('/admin/leads', headers=headers).json()['leads']
    assert overview['leads']['diagnostic_opportunities'] == 1
    assert leads[0]['has_actionable_pathway'] == 1
    assert json.loads(leads[0]['outreach_pathways_json'])['emails'] == ['author@novelmail.co.uk']
    assert leads[0]['recommended_action'] == 'Send a personalized email.'
