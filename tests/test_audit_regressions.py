"""One regression test (or set) for each audit finding."""
import dataclasses
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from leadfinder import run_search as rs
from leadfinder.db import LeadDB
from leadfinder.models import SearchCandidate, Verification
from leadfinder.qualify import normalise_qualification, qualify_rules
from leadfinder.redact import redact
from leadfinder.search import GoogleCSE
from leadfinder.urls import canonical_url
from leadfinder.verify import verify_public_post

NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
URL = 'https://www.facebook.com/a/posts/1'


def test_secrets_are_not_logged_or_stored(tmp_path):
    assert logging.getLogger('httpx').level == logging.WARNING
    assert 'SECRET' not in redact('https://api.telegram.org/bot12:SECRET/sendMessage')
    assert 'SECRET' not in redact('https://x.test/v1?key=SECRET&q=1')
    db = LeadDB(str(tmp_path / 'db'))
    run = db.start_discovery_run('manual', [], [])
    db.finish_discovery_run(run, False, error='url?key=SECRET')
    assert 'SECRET' not in str(db.list_discovery_runs()) + str(db.list_activity())


def test_cse_key_is_not_in_url():
    seen = {}

    def handler(request):
        seen['url'] = str(request.url)
        seen['key'] = request.headers['x-goog-api-key']
        return httpx.Response(200, json={})

    GoogleCSE('SECRET', 'cx', httpx.Client(transport=httpx.MockTransport(handler))).search('q', 'Q01')
    assert 'SECRET' not in seen['url'] and seen['key'] == 'SECRET'


@pytest.mark.parametrize('text', [
    "I'm a developmental editor. Need a developmental editor for your novel? Message me.",
    "I don\u2019t need a developmental editor for my novel.",
    "I want a developmental editor for my novel but I can\u2019t afford one.",
    "I need a developmental editor for my novel. Budget is $0.",
    "I want to thank my developmental editor for fixing the pacing in my novel!",
    "I need a video editor for my book trailer.",
    "Editor here! Looking for a developmental edit project? My books are open.",
    "We are offering developmental editing for your novel. Need an editor? Message us.",
    "Need a developmental editor for your manuscript? Contact our team today!",
])
def test_non_leads_never_notify(text):
    result = normalise_qualification(
        {'service_match': 'Developmental Editing', 'intent': 'unclear', 'confidence': 0.98}, text)
    assert result['notification_eligible'] is False
    assert qualify_rules(text)['notification_eligible'] is False


@pytest.mark.parametrize('text', [
    'I am looking for an editor for my novel manuscript. I am willing to pay, budget is $800.',
    'I am looking for a developmental editor for my novel. Not looking for free help, I will pay.',
    "I need a developmental editor for my novel. I don't need a proofreader yet.",
])
def test_real_requests_notify(text):
    assert qualify_rules(text, source_url=URL)['notification_eligible'] is True


def test_us_abbreviation_gets_location_points():
    result = qualify_rules('I need a developmental editor for my novel. I live in the U.S. and will pay.')
    assert result['score_breakdown']['target_market_fit'] == 5


def test_unsent_alert_from_old_policy_is_held(tmp_path):
    path = str(tmp_path / 'db')
    db = LeadDB(path)
    db.upsert(SearchCandidate(URL), Verification('PASS', True, False, False, None, 'ok', 'x'), now=NOW)
    db.save_qualification(URL, {'score': 90, 'qualification_classification': 'qualified_lead',
                                'notification_eligible': True, 'qualification_prompt_version': '4'})
    db.close()
    assert LeadDB(path).list_pending_notifications() == []


def test_canonical_url_keeps_post_identity():
    base = 'https://www.facebook.com/permalink.php?story_fbid=1&id=2'
    assert canonical_url(base) != canonical_url(base.replace('story_fbid=1', 'story_fbid=3'))
    assert canonical_url('https://m.facebook.com/a/posts/1/?__tn__=x') == URL


def page(head='', body=''):
    html = f'<html><head><meta property="og:title" content="Jane">{head}</head><body>{body}</body></html>'
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=html)))
    return verify_public_post(SearchCandidate(URL), client)


def test_only_the_post_is_analysed():
    head = '<meta property="og:description" content="I need an editor for my novel.">'
    result = page(head, '<nav>Menu</nav><div>Bob: I offer editing</div><a>Create new account</a>')
    assert result.public_access_verified
    assert result.post_text == 'I need an editor for my novel.'
    fallback = page('', '<nav>Menu</nav><article>My own post text here.<article>Bob comment</article></article>'
                        + 'padding words ' * 10)
    assert fallback.post_text == 'My own post text here.'


def configure(monkeypatch, path, search, verify=None):
    monkeypatch.setattr(rs, 'settings', dataclasses.replace(
        rs.settings, database_path=path, ai_provider='rules', search_countries=('us',),
        search_query_limit=6))
    monkeypatch.setattr(rs, 'build_search_provider', lambda *a, **k: search)
    if verify:
        monkeypatch.setattr(rs, 'verify_public_post', verify)


def test_one_failed_query_does_not_abort_run(tmp_path, monkeypatch):
    class Search:
        def search(self, query, query_id, num):
            if query_id == 'D01':
                raise RuntimeError('boom')
            return [SearchCandidate('https://www.facebook.com/permalink.php?story_fbid=1&id=2'),
                    SearchCandidate('https://www.facebook.com/permalink.php?story_fbid=3&id=2')]

    configure(monkeypatch, str(tmp_path / 'db'), Search(),
              lambda c: Verification('PENDING', False, None, None, None, 'x'))
    totals = rs.run(query_ids=['D01', 'D02'])
    assert totals['search_errors'] == 1 and totals['discovered'] == 2


def test_rejected_old_post_stays_rejected(tmp_path, monkeypatch):
    dates = iter([datetime(2020, 1, 1, tzinfo=timezone.utc), None])

    class Search:
        def search(self, *args):
            return [SearchCandidate(URL)]

    path = str(tmp_path / 'db')
    configure(monkeypatch, path, Search(),
              lambda c: Verification('PENDING', True, False, False, next(dates), 'x', 'post text'))
    rs.run(query_ids=['D01'])
    rs.run(query_ids=['D01'])
    assert LeadDB(path).get_lead(URL)['status'] == 'REJECT'


def test_discovery_lock_expires_quickly_unless_renewed(tmp_path):
    db = LeadDB(str(tmp_path / 'db'))
    assert db.acquire_discovery_lock('a', NOW)
    assert db.acquire_discovery_lock('b', NOW + timedelta(minutes=11))


def test_crashing_job_stops_at_attempt_limit(tmp_path):
    db = LeadDB(str(tmp_path / 'db'))
    db.upsert(SearchCandidate(URL), Verification('PASS', True, False, False, None, 'ok', 'x'), now=NOW)
    db.enqueue_qualification(URL, 'x', NOW)
    assert db.claim_qualification_batch(1, NOW, 60, max_attempts=1)
    assert db.claim_qualification_batch(1, NOW + timedelta(minutes=2), 60, max_attempts=1) == []
    assert db.qualification_queue_status()['failed'] == 1


def test_bad_recipient_backs_off(tmp_path):
    db = LeadDB(str(tmp_path / 'db'))
    for _ in range(3):
        assert db.telegram_retry_due(URL, '1', NOW)
        db.record_telegram_delivery_failure(URL, '1', 'bad chat', NOW)
    assert not db.telegram_retry_due(URL, '1', NOW)
    assert db.telegram_retry_due(URL, '1', NOW + timedelta(days=2))


@pytest.mark.parametrize('text, expected', [
    ('Does anyone have a beta reader you have used and can recommend', 'potential_client'),
    ('VOLUNTEER EDITOR NEEDED', 'not_qualified'),
    ("Hello everyone I'm richard and I offer beta reading services across all genre", 'not_qualified'),
    ('Do any freelance editors work with web fiction authors?', 'potential_client'),
])
def test_wording_from_shared_posts(text, expected):
    result = qualify_rules(text)
    assert result['qualification_classification'] == expected
    assert result['notification_eligible'] is False


def test_volunteer_editor_request_is_unpaid():
    result = qualify_rules('We need an editor for our novel. This is a volunteer position.')
    assert result['intent'] == 'free_exchange' and not result['notification_eligible']


def scored(text, **extra):
    data = {'service_match': 'Developmental Editing', 'intent': 'explicit_request', 'confidence': 0.9}
    return normalise_qualification({**data, **extra}, text)


BASE = 'I need a developmental editor for my novel.'


@pytest.mark.parametrize('text', [
    'Every writer needs an editor for their novel.',
    'Why you need an editor before publishing your book.',
    'Do I need a developmental editor for my novel? Probably not.',
    'You should hire an editor for your manuscript.',
])
def test_advice_is_not_a_request(text):
    assert qualify_rules(text)['notification_eligible'] is False
    assert scored(text, evidence_quotes={'buying_intent': 'an editor'})['notification_eligible'] is False


@pytest.mark.parametrize('text', [
    'My book needs an editor. I will pay.',
    'I am a new author looking for an editor for my novel.',
    'Can anyone recommend an editor for my novel?',
    'Looking for a developmental editor for my manuscript.',
    'If anyone can recommend a developmental editor for my novel, I will pay.',
])
def test_own_requests_still_notify(text):
    assert qualify_rules(text, source_url=URL)['notification_eligible'] is True


@pytest.mark.parametrize('suffix, key, points', [
    ('There is no deadline.', 'readiness_urgency', 0),
    ('It is not urgent.', 'readiness_urgency', 0),
    ('My first book was published in 2019.', 'readiness_urgency', 0),
    ('I started it this year.', 'readiness_urgency', 0),
    ('I am publishing in March.', 'readiness_urgency', 10),
    ('I need it by next month.', 'readiness_urgency', 10),
    ('I will pay close attention to feedback.', 'willingness_to_pay', 0),
    ("I'll pay well.", 'willingness_to_pay', 15),
    ('$800 budget.', 'willingness_to_pay', 15),
    ('It is a thriller based in the UK.', 'target_market_fit', 0),
    ('I am an author based in the UK.', 'target_market_fit', 5),
    ("I can't afford to get this wrong.", 'explicit_buying_intent', 30),
])
def test_component_points(suffix, key, points):
    assert qualify_rules(f'{BASE} {suffix}')['score_breakdown'][key] == points


@pytest.mark.parametrize('confidence', [float('nan'), float('inf'), 40, -1])
def test_out_of_range_confidence_is_not_certainty(confidence):
    result = scored(BASE, confidence=confidence)
    assert result['confidence'] == 0 and not result['notification_eligible']


def test_providers_score_the_same():
    irrelevant = {key: 'I need' for key in ('service_fit', 'problem_specificity')}
    assert scored(BASE)['score'] == qualify_rules(BASE)['score'] == scored(BASE, evidence_quotes=irrelevant)['score']


@pytest.mark.parametrize('text, service', [
    ('I need a developmental editor. My beta readers already finished my novel.', 'Developmental Editing'),
    ('I need a proofreader for my novel. The prose is done.', 'Proofreading'),
])
def test_service_label_follows_request(text, service):
    assert qualify_rules(text)['service_match'] == service
