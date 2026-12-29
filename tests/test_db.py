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
    })
    assert len(db.list_pending_notifications(60)) == 1
