from datetime import datetime, timezone

import httpx
import pytest

from leadfinder.db import LeadDB
from leadfinder.models import SearchCandidate, Verification
from leadfinder.qualify import qualify_rules
from leadfinder.search import _supported_post_url
from leadfinder.urls import canonical_url
from leadfinder.verify import GoodreadsTopicParser, verify_public_post

NOW = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
SOURCE = 'https://www.facebook.com/groups/a/posts/1'


def _qualify(text):
    return qualify_rules(text, source_url=SOURCE)


@pytest.mark.parametrize('text', [
    "I don't have the budget for an editor for my novel.",
    "I can't justify paying for an editor for my novel.",
    "There is no way I have the money for hiring an editor for my manuscript.",
])
def test_unaffordable_is_not_a_paid_lead(text):
    result = _qualify(text)
    assert result['qualification_classification'] != 'qualified_lead'
    assert not result['notification_eligible']
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0


@pytest.mark.parametrize('text', [
    "I've already found beta readers, now I need to hire a professional editor for my novel. I have a budget.",
    "I hired an editor for my last book and I am looking to hire an editor for my new manuscript. Willing to pay.",
    "I am on unpaid leave finishing my novel and looking to hire an editor. Willing to pay.",
    "I can't edit this myself, so I am looking to hire an editor for my novel.",
    "I don't mind paying for an editor for my novel.",
    "I don't know where to hire an editor for my novel.",
    "I do not know how much it costs to hire an editor for my manuscript.",
    "Not sure where to start with hiring an editor for my novel.",
])
def test_real_buyers_still_qualify(text):
    assert _qualify(text)['qualification_classification'] == 'qualified_lead'


@pytest.mark.parametrize('text', [
    "I've already found an editor for my novel.",
    "I already hired an editor for my first book.",
])
def test_closed_requests_stay_blocked(text):
    assert _qualify(text)['qualification_classification'] == 'not_qualified'


@pytest.mark.parametrize('void', ['<br>', '<br/>', '<img src=x>', '<hr>'])
def test_goodreads_replies_are_not_captured(void):
    parser = GoodreadsTopicParser()
    parser.feed(f'<div class="topicBody">Hello.{void}Bye.</div><div class="comment">REPLY</div>')
    assert parser.text == 'Hello. Bye.'


def _fetch(url):
    def handler(request):
        if request.url.host.endswith('threads.net'):
            return httpx.Response(301, headers={'location': 'https://www.threads.com' + request.url.path})
        return httpx.Response(200, text='<meta property="og:description" content="I need an editor">')
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return verify_public_post(SearchCandidate(url=url), client)


@pytest.mark.parametrize('url', [
    'https://www.instagram.com/some_author',
    'https://author.substack.com/about',
    'https://www.threads.com/@someone',
])
def test_profile_pages_are_rejected(url):
    assert _fetch(url).status == 'REJECT'


@pytest.mark.parametrize('url', [
    'https://www.instagram.com/p/abc123',
    'https://author.substack.com/p/looking-for-an-editor',
    'https://www.threads.com/@a/post/x',
    'https://www.threads.net/@a/post/x',
])
def test_posts_are_still_read(url):
    assert _supported_post_url(url)
    assert _fetch(url).public_access_verified


def test_url_variants_share_one_identity():
    assert len({canonical_url(u) for u in (
        'https://reddit.com/r/w/comments/abc/title',
        'https://old.reddit.com/r/w/comments/abc',
        'https://www.reddit.com/r/w/comments/abc/title/def',
    )}) == 1
    assert canonical_url('https://goodreads.com/topic/show/1-a') == canonical_url(
        'https://www.goodreads.com/topic/show/1-a')


def _passed_lead(tmp_path, url=SOURCE):
    db = LeadDB(str(tmp_path / 'a.db'))
    candidate = SearchCandidate(url=url, title='Call', snippet='writer@gmail.com')
    db.upsert(candidate, Verification('PASS', True, False, False, NOW, 'ok'), now=NOW)
    return db, candidate


@pytest.mark.parametrize('page_type,code,expected', [
    ('fetch_error', None, 'PASS'),
    ('http_error', 503, 'PASS'),
    ('http_error', 404, 'PENDING'),
])
def test_only_temporary_errors_keep_a_passed_lead(tmp_path, page_type, code, expected):
    db, candidate = _passed_lead(tmp_path)
    failed = Verification('PENDING', False, None, None, None, 'x', page_type=page_type, http_status=code)
    db.upsert(candidate, failed, now=NOW)
    assert db.get_lead(SOURCE)['status'] == expected


def test_zero_score_requeue_keeps_contact_routes(tmp_path):
    db, _ = _passed_lead(tmp_path)
    db.save_qualification(SOURCE, {
        'score': 0, 'evidence': 'body',
        'outreach_pathways': {'emails': ['bio@gmail.com'], 'google_docs': []},
    })
    assert db.requeue_zero_score_qualifications() == 1
    context = db.claim_qualification_batch(1)[0]['outreach_context']
    assert 'bio@gmail.com' in context and 'writer@gmail.com' in context


@pytest.mark.parametrize('text', ['i need an editor', 'I need an editor.'])
def test_bare_editor_request_is_held_for_review(text):
    result = _qualify(text)
    assert result['qualification_classification'] == 'potential_client'
    assert result['qualification_review_required']
    assert not result['notification_eligible']


def test_editor_for_other_media_is_not_a_lead():
    assert _qualify('I need an editor for my YouTube videos.')['qualification_classification'] == 'not_qualified'


@pytest.mark.parametrize('text', [
    'I need for an editor for my novel.',
    'I have a need for an editor for my novel.',
])
def test_need_for_an_editor_is_recognised(text):
    assert _qualify(text)['qualification_classification'] == 'qualified_lead'


def test_no_need_for_an_editor_is_not_a_request():
    result = _qualify('I see no need for an editor for my novel.')
    assert result['qualification_classification'] != 'qualified_lead'
