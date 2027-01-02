from datetime import datetime, timezone
from leadfinder.db import LeadDB
from leadfinder.models import SearchCandidate, Verification


def test_db_persists_country_and_ai_confidence(tmp_path):
    db = LeadDB(str(tmp_path / 'leads.sqlite3'))
    candidate = SearchCandidate('https://www.facebook.com/post/1', query_id='Q01', source_country='gb')
    verification = Verification('PASS', True, False, False, datetime.now(timezone.utc), 'passed', 'Post text')
    db.upsert(candidate, verification, {'service_match': 'Beta Reading', 'intent': 'explicit_request',
              'summary': 'Paid request', 'evidence': 'Post text', 'score': 82, 'score_breakdown': {'service_fit': 25}, 'confidence': 0.9})
    row = db.list_leads()[0]
    assert row['source_country'] == 'gb'
    assert row['lead_score'] == 82
    assert row['confidence'] == 0.9
    assert 'service_fit' in row['score_breakdown']
    assert db.should_notify(candidate.url)


def test_db_persists_verification_audit_fields_and_migrates_existing_schema(tmp_path):
    import sqlite3
    path = tmp_path / 'existing.sqlite3'
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE leads(id INTEGER PRIMARY KEY, post_url TEXT NOT NULL UNIQUE, title TEXT, snippet TEXT, query_id TEXT, source_country TEXT, post_date TEXT, post_age_days INTEGER, comment_count INTEGER, public_access_verified INTEGER NOT NULL DEFAULT 0, date_verified INTEGER NOT NULL DEFAULT 0, comments_verified INTEGER NOT NULL DEFAULT 0, service_match TEXT, intent TEXT, summary TEXT, evidence TEXT, lead_score INTEGER, score_breakdown TEXT, confidence REAL, status TEXT NOT NULL, rejection_reason TEXT, first_seen_at TEXT NOT NULL, last_checked_at TEXT NOT NULL)')
    conn.execute("INSERT INTO leads(post_url,status,first_seen_at,last_checked_at) VALUES('https://www.facebook.com/old/1','REJECT','2026-01-01','2026-01-01')")
    conn.commit(); conn.close()
    db = LeadDB(str(path))
    old = db.list_leads()[0]
    assert old['post_url'] == 'https://www.facebook.com/old/1'
    assert 'verification_http_status' in old
    v = Verification('PENDING', False, None, None, None, '403 inconclusive',
                     http_status=403, requested_url='https://www.facebook.com/new/2',
                     final_url='https://www.facebook.com/new/2', page_type='http_access_block',
                     verification_evidence='HTTP 403; inconclusive', verified_at='2026-12-28T00:00:00+00:00')
    db.upsert(SearchCandidate('https://www.facebook.com/new/2'), v)
    row = next(x for x in db.list_leads() if x['post_url'].endswith('/new/2'))
    assert row['verification_http_status'] == 403
    assert row['verification_page_type'] == 'http_access_block'
    assert row['verification_evidence'] == 'HTTP 403; inconclusive'


def test_db_persists_google_date_and_search_provenance_without_fabricating_post_date(tmp_path):
    from leadfinder.models import SearchCandidate

    db = LeadDB(str(tmp_path / 'provisional.sqlite3'))
    candidate = SearchCandidate(
        'https://www.facebook.com/post/provisional',
        title='Author needs editorial help',
        query_id='Q01',
        source_country='gb',
        search_query='site:facebook.com beta reader after:2026-11-28 before:2026-12-29',
        search_provider='serper',
        search_executed_at='2026-12-28T06:00:00+00:00',
        search_date_filter_start='2026-11-28',
        search_date_filter_end='2026-12-29',
        search_result_date='Dec 27, 2026',
    )
    verification = Verification(
        'PASS', True, False, False, None, 'Provisional date eligibility',
        'Public post text',
        date_eligibility_basis='google_search_filter',
        date_confidence='provisional',
    )
    db.upsert(candidate, verification)

    row = db.list_leads()[0]
    assert row['post_date'] is None
    assert row['post_age_days'] is None
    assert row['date_verified'] == 0
    assert row['date_eligibility_basis'] == 'google_search_filter'
    assert row['date_confidence'] == 'provisional'
    assert row['search_date_filter_start'] == '2026-11-28'
    assert row['search_date_filter_end'] == '2026-12-29'
    assert row['search_query'] == candidate.search_query
    assert row['source_country'] == 'gb'
    assert row['search_executed_at'] == candidate.search_executed_at
    assert row['search_provider'] == 'serper'
    assert row['search_result_date'] == 'Dec 27, 2026'


def test_v032_database_migrates_additively_and_repeated_initialization_is_safe(tmp_path):
    import sqlite3

    path = tmp_path / 'representative_v032.sqlite3'
    connection = sqlite3.connect(path)
    # This reproduces the v0.3.2 CREATE TABLE definition inspected in db.py.
    connection.execute('''CREATE TABLE leads(
        id INTEGER PRIMARY KEY AUTOINCREMENT, post_url TEXT NOT NULL UNIQUE,
        title TEXT, snippet TEXT, query_id TEXT, source_country TEXT,
        post_date TEXT, post_age_days INTEGER,
        public_access_verified INTEGER NOT NULL DEFAULT 0,
        date_verified INTEGER NOT NULL DEFAULT 0,
        service_match TEXT, intent TEXT, summary TEXT, evidence TEXT,
        lead_score INTEGER, score_breakdown TEXT, confidence REAL,
        status TEXT NOT NULL, rejection_reason TEXT,
        first_seen_at TEXT NOT NULL, last_checked_at TEXT NOT NULL,
        notified_at TEXT, verification_http_status INTEGER,
        verification_requested_url TEXT, verification_final_url TEXT,
        verification_page_type TEXT, verification_evidence TEXT,
        verification_checked_at TEXT
    )''')
    connection.execute('''INSERT INTO leads(
        id,post_url,title,query_id,source_country,post_date,post_age_days,
        public_access_verified,date_verified,status,rejection_reason,
        first_seen_at,last_checked_at,notified_at
    ) VALUES(41,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
        'https://www.facebook.com/historical/41',
        'Historical lead',
        'Q03',
        'ca',
        '2026-12-20T12:00:00+00:00',
        8,
        1,
        1,
        'REJECT',
        'Historical decision preserved',
        '2026-12-21T00:00:00+00:00',
        '2026-12-22T00:00:00+00:00',
        '2026-12-22T01:00:00+00:00',
    ))
    connection.commit()
    connection.close()

    first = LeadDB(str(path))
    second = LeadDB(str(path))
    row = first.list_leads()[0]
    column_info = first.conn.execute('PRAGMA table_info(leads)').fetchall()
    column_names = [item['name'] for item in column_info]

    assert len(column_names) == len(set(column_names))
    for column in (
        'date_eligibility_basis', 'search_date_filter_start',
        'search_date_filter_end', 'date_confidence', 'search_query',
        'search_executed_at', 'search_provider', 'search_result_date',
    ):
        assert column_names.count(column) == 1
        assert row[column] is None

    assert row['id'] == 41
    assert row['post_url'] == 'https://www.facebook.com/historical/41'
    assert row['post_date'] == '2026-12-20T12:00:00+00:00'
    assert row['status'] == 'REJECT'
    assert row['rejection_reason'] == 'Historical decision preserved'
    assert row['notified_at'] == '2026-12-22T01:00:00+00:00'
    assert len(second.list_leads()) == 1


def test_db_tracks_telegram_delivery_per_recipient_without_duplicates(tmp_path):
    db = LeadDB(str(tmp_path / 'telegram-deliveries.sqlite3'))
    url = 'https://www.facebook.com/post/telegram-ledger'
    when = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)

    assert db.list_telegram_delivered_recipients(url) == set()
    db.record_telegram_delivery_failure(url, 'chat-b', 'temporary error', when)
    assert db.list_telegram_delivered_recipients(url) == set()
    db.mark_telegram_delivery(url, 'chat-a', when)
    assert db.list_telegram_delivered_recipients(url) == {'chat-a'}
    db.mark_telegram_delivery(url, 'chat-b', when)
    assert db.list_telegram_delivered_recipients(url) == {'chat-a', 'chat-b'}

    row = db.conn.execute(
        'SELECT attempts,delivered_at,last_error FROM telegram_deliveries WHERE post_url=? AND chat_id=?',
        (url, 'chat-b'),
    ).fetchone()
    assert row['attempts'] == 2
    assert row['delivered_at'] is not None
    assert row['last_error'] is None


def test_admin_leads_are_ordered_by_original_discovery_time_and_count_filters(tmp_path):
    from datetime import timedelta

    db = LeadDB(str(tmp_path / 'admin-lead-order.sqlite3'))
    base = datetime(2026, 12, 29, 8, tzinfo=timezone.utc)
    for index, status in enumerate(('PASS', 'REJECT', 'PASS')):
        url = f'https://www.facebook.com/post/discovery-order-{index}'
        candidate = SearchCandidate(url, title=f'Discovery {index}', source_country='gb')
        verification = Verification(
            status, status == 'PASS', False, False, None, 'test status', f'Post text {index}'
        )
        db.upsert(candidate, verification, now=base + timedelta(minutes=index * 10))

    first_page = db.list_admin_leads(limit=2, offset=0)
    second_page = db.list_admin_leads(limit=2, offset=2)

    assert [row['title'] for row in first_page] == ['Discovery 2', 'Discovery 1']
    assert [row['title'] for row in second_page] == ['Discovery 0']
    assert first_page[0]['discovered_at'] == '2026-12-29T08:20:00+00:00'

    # Seeing an already-known post again updates its check time, not its discovery time.
    db.upsert(
        SearchCandidate('https://www.facebook.com/post/discovery-order-0', title='Discovery 0 revisited'),
        Verification('PASS', True, False, False, None, 'rechecked', 'Post text 0'),
        now=base + timedelta(days=1),
    )
    refreshed_oldest = next(
        row for row in db.list_admin_leads(limit=3)
        if row['post_url'].endswith('discovery-order-0')
    )
    assert refreshed_oldest['discovered_at'] == '2026-12-29T08:00:00+00:00'
    assert db.count_admin_leads() == 3
    assert db.count_admin_leads(status='PASS') == 2


def test_pending_telegram_notifications_require_evidence_backed_eligibility(tmp_path):
    db = LeadDB(str(tmp_path / 'notification-policy.sqlite3'))
    url = 'https://www.facebook.com/author/posts/qualification-policy'
    candidate = SearchCandidate(url)
    verification = Verification('PASS', True, False, False, None, 'public and date eligible', 'Post text')
    db.upsert(candidate, verification)

    # A score alone is insufficient, even when it exceeds the configured threshold.
    db.save_qualification(url, {
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Claimed buyer',
        'evidence': 'Post text', 'score': 100, 'score_breakdown': {}, 'confidence': 0.99,
    })
    assert db.list_pending_notifications(60) == []

    db.save_qualification(url, {
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Evidence-backed buyer',
        'evidence': 'Post text', 'score': 85, 'score_breakdown': {}, 'confidence': 0.9,
        'qualification_classification': 'qualified_lead', 'notification_eligible': True,
        'has_actionable_pathway': True, 'outreach_pathways': {'public_comment_platform': 'facebook'},
        'evidence_quotes': {'buying_intent': 'paid beta reader'},
    })
    assert len(db.list_pending_notifications(60)) == 1


def test_legacy_qualified_rows_are_migrated_to_manual_review_not_auto_notified(tmp_path):
    path = tmp_path / 'legacy-review.sqlite3'
    db = LeadDB(str(path))
    url = 'https://www.facebook.com/author/posts/legacy'
    db.upsert(SearchCandidate(url), Verification('PASS', True, False, False, None, 'eligible', 'Post text'))
    db.conn.execute(
        "UPDATE leads SET lead_score=92,intent='explicit_request',service_match='Beta Reading' WHERE post_url=?",
        (url,),
    )
    db.conn.commit()
    db.close()

    reopened = LeadDB(str(path))
    row = reopened.get_lead(url)
    assert row['qualification_classification'] == 'manual_review'
    assert row['qualification_review_required'] == 1
    assert row['notification_eligible'] == 0
    assert 'Legacy qualification' in row['qualification_block_reason']
    assert reopened.list_pending_notifications(60) == []


def test_database_notification_gate_requires_qualified_classification_and_no_review(tmp_path):
    db = LeadDB(str(tmp_path / 'notification-classification-gate.sqlite3'))
    url = 'https://www.facebook.com/author/posts/classification-gate'
    db.upsert(SearchCandidate(url), Verification('PASS', True, False, False, None, 'eligible', 'Post text'))

    db.save_qualification(url, {
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Potential client',
        'score': 99, 'confidence': 0.99, 'qualification_classification': 'potential_client',
        'qualification_review_required': True, 'notification_eligible': True,
    })
    assert db.get_lead(url)['notification_eligible'] == 0
    assert db.list_pending_notifications(60) == []

    db.save_qualification(url, {
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Qualified lead',
        'score': 99, 'confidence': 0.99, 'qualification_classification': 'qualified_lead',
        'qualification_review_required': False, 'notification_eligible': True,
        'has_actionable_pathway': True, 'outreach_pathways': {'public_comment_platform': 'facebook'},
    })
    assert len(db.list_pending_notifications(60)) == 1


def test_db_persists_score_explanations_and_distinguishes_completed_zero_score(tmp_path):
    import json
    db = LeadDB(str(tmp_path / 'score-explanations.sqlite3'))
    url = 'https://www.facebook.com/posts/zero-score-reviewed'
    candidate = SearchCandidate(url, title='Completed review with zero score')
    verification = Verification('PASS', True, False, False, None, 'eligible', 'An unrelated post.')
    db.upsert(candidate, verification)
    explanations = {
        'explicit_buying_intent': 'No source-verified commercial request.',
        'service_fit': 'No verified service match.',
    }
    db.save_qualification(url, {
        'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'No fit.',
        'evidence': 'An unrelated post.', 'score': 0,
        'score_breakdown': {'explicit_buying_intent': 0, 'service_fit': 0},
        'score_explanations': explanations, 'evidence_quotes': {},
        'confidence': 0.9, 'qualification_classification': 'not_qualified',
        'notification_eligible': False, 'qualification_review_required': False,
        'qualification_block_reason': 'No sufficiently evidenced service match.',
        'qualification_provider': 'gemini', 'qualification_model': 'gemini-test',
        'qualification_prompt_version': '3',
    })

    row = db.get_lead(url)
    assert row['lead_score'] == 0
    assert row['qualification_completed_at'] is not None
    assert json.loads(row['score_explanations']) == explanations
    listed = db.list_admin_leads()
    assert listed[0]['lead_score'] == 0
    assert listed[0]['qualification_review_status'] == 'completed'
    assert json.loads(listed[0]['score_explanations']) == explanations


def test_v039_zero_score_migrates_as_completed_review_without_losing_manual_review_state(tmp_path):
    import sqlite3
    path = tmp_path / 'pre-v0310.sqlite3'
    connection = sqlite3.connect(path)
    connection.execute("""CREATE TABLE leads(
        id INTEGER PRIMARY KEY AUTOINCREMENT, post_url TEXT NOT NULL UNIQUE,
        title TEXT, snippet TEXT, query_id TEXT, source_country TEXT,
        post_date TEXT, post_age_days INTEGER, public_access_verified INTEGER NOT NULL DEFAULT 0,
        date_verified INTEGER NOT NULL DEFAULT 0, service_match TEXT, intent TEXT, summary TEXT,
        evidence TEXT, lead_score INTEGER, score_breakdown TEXT, confidence REAL,
        evidence_quotes TEXT, qualification_classification TEXT,
        notification_eligible INTEGER NOT NULL DEFAULT 0,
        qualification_review_required INTEGER NOT NULL DEFAULT 0,
        qualification_block_reason TEXT, qualification_provider TEXT,
        qualification_model TEXT, qualification_prompt_version TEXT,
        status TEXT NOT NULL, rejection_reason TEXT, first_seen_at TEXT NOT NULL,
        last_checked_at TEXT NOT NULL
    )""")
    connection.execute("""INSERT INTO leads(
        post_url,lead_score,qualification_classification,qualification_review_required,
        notification_eligible,status,first_seen_at,last_checked_at
    ) VALUES(?,?,?,?,?,?,?,?)""", (
        'https://www.facebook.com/posts/legacy-zero-score', 0, 'not_qualified', 0, 0,
        'PASS', '2026-12-29T10:00:00+00:00', '2026-12-29T10:05:00+00:00',
    ))
    connection.commit()
    connection.close()

    db = LeadDB(str(path))
    row = db.get_lead('https://www.facebook.com/posts/legacy-zero-score')
    assert row['lead_score'] == 0
    assert row['qualification_completed_at'] == '2026-12-29T10:05:00+00:00'
    assert row['qualification_classification'] == 'not_qualified'
    assert row['notification_eligible'] == 0
    listed = db.list_admin_leads()
    assert listed[0]['qualification_review_status'] == 'completed'


def test_completed_zero_score_reviews_can_be_requeued_with_original_post_text(tmp_path):
    now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    db = LeadDB(str(tmp_path / 'zero-score-requeue.sqlite3'))
    url = 'https://www.facebook.com/posts/zero-score-recheck'
    text = 'I am looking for a professional developmental editor for my novel.'
    candidate = SearchCandidate(url, title='Previously zero-scored lead', source_country='ca')
    verification = Verification('PASS', True, False, False, None, 'eligible', text)
    db.upsert(candidate, verification, now=now)
    db.save_qualification(url, {
        'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'Old score result',
        'evidence': text, 'score': 0, 'score_breakdown': {}, 'score_explanations': {},
        'confidence': 0.9, 'qualification_classification': 'not_qualified',
        'notification_eligible': False, 'qualification_review_required': False,
        'qualification_block_reason': 'Old policy returned no evidence.',
    })

    assert db.requeue_zero_score_qualifications(limit=500, now=now) == 1
    row = db.get_lead(url)
    job = db.conn.execute('SELECT * FROM qualification_jobs WHERE post_url=?', (url,)).fetchone()
    assert job['status'] == 'QUEUED'
    assert job['post_text'] == text
    assert row['lead_score'] == 0  # Historical value is preserved until the new job finishes.
    assert row['qualification_completed_at'] is None
    assert row['qualification_classification'] == 'manual_review'
    assert row['notification_eligible'] == 0
    assert row['qualification_review_required'] == 1
    assert db.list_admin_leads()[0]['qualification_job_status'] == 'QUEUED'
    assert db.requeue_zero_score_qualifications(limit=500, now=now) == 0

    claimed = db.claim_qualification_batch(1, now)
    assert claimed[0]['post_text'] == text
    db.save_qualification(url, {
        'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'Rechecked under policy 4',
        'evidence': text, 'score': 0, 'score_breakdown': {}, 'score_explanations': {},
        'confidence': 0.9, 'qualification_classification': 'not_qualified',
        'notification_eligible': False, 'qualification_review_required': False,
        'qualification_block_reason': 'No supported service evidence.',
        'qualification_prompt_version': '8',
    })
    db.complete_qualification_job(claimed[0]['id'], now)
    # A current-policy zero is not repeatedly requeued by the legacy-recovery action.
    assert db.requeue_zero_score_qualifications(limit=500, now=now) == 0


def test_zero_score_requeue_skips_unverified_notified_missing_text_and_active_jobs(tmp_path):
    now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    db = LeadDB(str(tmp_path / 'zero-score-requeue-guards.sqlite3'))

    def add(url, text, *, verified=True, notified=False, create_job=False):
        candidate = SearchCandidate(url, title='Zero score candidate')
        verification = Verification('PASS' if verified else 'PENDING', verified, False, False, None, 'test', text)
        db.upsert(candidate, verification, now=now)
        if create_job:
            assert db.enqueue_qualification(url, text, now)
        db.save_qualification(url, {
            'service_match': 'Unclear', 'intent': 'unclear', 'summary': 'Old score',
            'evidence': text, 'score': 0, 'score_breakdown': {}, 'confidence': 0.9,
            'qualification_classification': 'not_qualified', 'notification_eligible': False,
            'qualification_review_required': False, 'qualification_block_reason': 'Old result',
        })
        if notified:
            db.mark_notified(url, now)
        return url

    add('https://www.facebook.com/posts/unverified-zero', 'unverified source', verified=False)
    add('https://www.facebook.com/posts/notified-zero', 'already notified source', notified=True)
    add('https://www.facebook.com/posts/missing-text-zero', '')
    add('https://www.facebook.com/posts/active-zero', 'active source', create_job=True)

    assert db.requeue_zero_score_qualifications(limit=500, now=now) == 0


def test_database_migrates_v0311_schema_with_outreach_columns_additively(tmp_path):
    import sqlite3
    from leadfinder.db import SCHEMA, QUEUE_SCHEMA

    path = tmp_path / 'v0311-existing.sqlite3'
    old_lead_schema = SCHEMA.replace(
        ' search_result_date TEXT,\n outreach_context TEXT,\n outreach_pathways_json TEXT,\n'
        ' has_actionable_pathway INTEGER NOT NULL DEFAULT 0,\n recommended_action TEXT\n',
        ' search_result_date TEXT\n',
    )
    old_queue_schema = QUEUE_SCHEMA.replace(" outreach_context TEXT NOT NULL DEFAULT '',\n", '')
    connection = sqlite3.connect(path)
    connection.executescript(old_lead_schema)
    connection.executescript(old_queue_schema)
    connection.close()

    db = LeadDB(str(path))
    lead_columns = {row[1] for row in db.conn.execute('PRAGMA table_info(leads)')}
    queue_columns = {row[1] for row in db.conn.execute('PRAGMA table_info(qualification_jobs)')}
    assert {'outreach_context', 'outreach_pathways_json', 'has_actionable_pathway', 'recommended_action'} <= lead_columns
    assert 'outreach_context' in queue_columns
    db.close()


def test_diagnostic_opportunity_can_be_persisted_for_notification_with_review_flag(tmp_path):
    db = LeadDB(str(tmp_path / 'diagnostic-notification.sqlite3'))
    url = 'https://www.reddit.com/r/writing/comments/diagnostic/post/'
    db.upsert(SearchCandidate(url), Verification(
        'PASS', True, False, False, None, 'public and date eligible', 'Manuscript feedback.'
    ))
    db.save_qualification(url, {
        'service_match': 'Manuscript Diagnostic', 'intent': 'problem_discussion',
        'summary': 'Evidence-backed diagnostic opportunity.', 'score': 30, 'confidence': 0.9,
        'qualification_classification': 'diagnostic_opportunity',
        'qualification_review_required': True, 'notification_eligible': True,
        'has_actionable_pathway': True,
        'outreach_pathways': {'google_docs': ['https://docs.google.com/document/d/abc/edit']},
        'recommended_action': 'Review the opening 500 words.',
    })
    stored = db.get_lead(url)
    assert stored['qualification_review_required'] == 1
    assert stored['notification_eligible'] == 1
    assert len(db.list_pending_notifications(60)) == 1


def test_database_notification_gate_suppresses_qualified_lead_without_pathway(tmp_path):
    db = LeadDB(str(tmp_path / 'no-outreach-pathway.sqlite3'))
    url = 'https://www.facebook.com/author/posts/no-pathway'
    db.upsert(SearchCandidate(url), Verification('PASS', True, False, False, None, 'eligible', 'Post text'))
    db.save_qualification(url, {
        'service_match': 'Beta Reading', 'intent': 'explicit_request', 'summary': 'Qualified lead',
        'score': 99, 'confidence': 0.99, 'qualification_classification': 'qualified_lead',
        'qualification_review_required': False, 'notification_eligible': True,
        'has_actionable_pathway': False,
    })
    assert db.get_lead(url)['notification_eligible'] == 0
    assert db.list_pending_notifications(60) == []
