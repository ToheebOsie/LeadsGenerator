from datetime import timezone

import httpx

from leadfinder.models import SearchCandidate
from leadfinder.qualify import extract_outreach_pathways, normalise_qualification
from leadfinder.verify import verify_public_post


def test_goodreads_topic_extracts_original_body_and_date_without_replies():
    url = 'https://www.goodreads.com/topic/show/12345-looking-for-feedback'
    html = '''<html><head>
      <meta property="article:published_time" content="2026-12-20T12:30:00+00:00">
    </head><body>
      <div class="topic_post">I am looking for feedback on my novel manuscript.</div>
      <div class="comment_text">Reply: I offer editing services.</div>
    </body></html>'''
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=html, request=request)
    ))

    result = verify_public_post(SearchCandidate(url), client)

    assert result.status == 'PASS'
    assert result.public_access_verified is True
    assert result.authentication_required is False
    assert result.membership_required is False
    assert result.post_text == 'I am looking for feedback on my novel manuscript.'
    assert 'Reply:' not in result.post_text
    assert result.post_date is not None


def test_goodreads_non_topic_page_is_rejected():
    url = 'https://www.goodreads.com/group/show/123-writing'
    result = verify_public_post(SearchCandidate(url))
    assert result.status == 'REJECT'
    assert result.page_type == 'non_post_page'


def test_reddit_json_verifier_extracts_title_body_utc_date_and_profile_contact_context():
    post_url = 'https://www.reddit.com/r/IndieAuthors/comments/abc123/looking_for_feedback/'
    requests = []
    post = {
        'title': 'Need feedback on my novel',
        'selftext': 'My manuscript needs beta feedback before revision.',
        'created_utc': 1798700000,
        'author': 'novel_author',
    }
    post_payload = [{'data': {'children': [{'data': post}]}}]
    profile_payload = {'data': {'subreddit': {
        'public_description': 'Public contact: novel.author@indieauthor.co.uk'
    }}}

    def handler(request):
        requests.append(request)
        assert request.headers['user-agent'] == 'SecondPairPublicLeadVerifier/1.2'
        if request.url.path.endswith('/comments/abc123/looking_for_feedback.json'):
            return httpx.Response(200, json=post_payload, request=request)
        if request.url.path == '/user/novel_author/about.json':
            return httpx.Response(200, json=profile_payload, request=request)
        return httpx.Response(404, request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = verify_public_post(SearchCandidate(post_url), client)

    assert len(requests) == 2
    assert requests[0].url.path.endswith('.json')
    assert result.status == 'PASS'
    assert result.post_text == 'Need feedback on my novel\nMy manuscript needs beta feedback before revision.'
    assert result.post_date.tzinfo == timezone.utc
    assert 'novel.author@indieauthor.co.uk' in result.outreach_context


def test_reddit_removed_post_is_rejected():
    url = 'https://www.reddit.com/r/writing/comments/abc123/post/'

    def handler(request):
        return httpx.Response(200, json=[{'data': {'children': [{'data': {
            'title': 'Looking for help', 'selftext': '[removed]', 'created_utc': 1798700000,
            'author': 'author',
        }}]}}], request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = verify_public_post(SearchCandidate(url), client)
    assert result.status == 'REJECT'
    assert result.page_type == 'removed_post'


def test_threads_og_description_and_publish_date_are_verified():
    url = 'https://www.threads.net/@author/post/ABC123'
    html = '''<html><head>
      <meta property="og:description" content="I am revising my fantasy manuscript and need feedback.">
      <meta property="article:published_time" content="2026-12-22T09:00:00Z">
    </head><body>Threads shell</body></html>'''
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=html, request=request)
    ))
    result = verify_public_post(SearchCandidate(url), client)
    assert result.status == 'PASS'
    assert result.public_access_verified is True
    assert result.post_text == 'I am revising my fantasy manuscript and need feedback.'


def test_substack_article_body_is_pending_when_publish_date_is_missing():
    url = 'https://author.substack.com/p/manuscript-notes'
    html = '<html><body><article>My manuscript is not working and I need a second opinion.</article></body></html>'
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=html, request=request)
    ))
    result = verify_public_post(SearchCandidate(url), client)
    assert result.status == 'PENDING'
    assert result.public_access_verified is True
    assert result.post_text == 'My manuscript is not working and I need a second opinion.'
    assert result.post_date is None


def test_instagram_login_interstitial_without_post_metadata_stays_pending():
    url = 'https://www.instagram.com/p/ABC123/'
    html = '<html><body>Log in to continue. Sign up to see posts.</body></html>'
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=html, request=request)
    ))
    result = verify_public_post(SearchCandidate(url), client)
    assert result.status == 'PENDING'
    assert result.public_access_verified is False
    assert result.page_type == 'login_interstitial'


def test_outreach_path_extraction_finds_email_docs_dm_and_platform_routes():
    source = (
        'Please email author@indieauthor.co.uk. Do not use noreply@example.org or fake@example.com. '
        'Google Doc: https://docs.google.com/document/d/abc123/edit and form https://forms.gle/form123. '
        'DM me if interested.'
    )
    pathways = extract_outreach_pathways(
        source, 'https://www.goodreads.com/topic/show/42',
    )
    assert pathways == {
        'emails': ['author@indieauthor.co.uk'],
        'google_docs': [
            'https://docs.google.com/document/d/abc123/edit',
            'https://forms.gle/form123',
        ],
        'dm_invited': True,
        'public_comment_platform': 'goodreads',
    }


def test_diagnostic_opportunity_promotes_live_google_doc_and_recommends_doc_review():
    source = (
        'I am sharing my novel manuscript for beta reader feedback. '
        'The plot is confusing and I want readers to understand the ending. '
        'https://docs.google.com/document/d/abc/edit'
    )
    result = normalise_qualification({
        'service_match': 'Beta Reading', 'intent': 'problem_discussion',
        'summary': 'Author has an evidenced beta-reading need.', 'confidence': 0.90,
    }, source, source_url='https://www.reddit.com/r/writing/comments/abc/post/')

    assert result['qualification_classification'] == 'diagnostic_opportunity'
    assert result['notification_eligible'] is True
    assert result['has_actionable_pathway'] is True
    assert result['outreach_pathways']['google_docs']
    assert result['recommended_action'].startswith('Review opening 500 words')
    assert result['qualification_review_required'] is True


def test_diagnostic_opportunity_can_use_score_threshold_when_facebook_comment_route_exists():
    source = (
        "My novel has conflicting feedback from beta readers and I do not know what to revise. "
        "I am worried readers are confused about the plot."
    )
    result = normalise_qualification({
        'service_match': 'Manuscript Diagnostic', 'intent': 'problem_discussion',
        'summary': 'Conflicting feedback with an unresolved manuscript issue.', 'confidence': 0.90,
    }, source, source_url='https://www.facebook.com/author/posts/123')

    assert result['score'] >= 40
    assert result['qualification_classification'] == 'diagnostic_opportunity'
    assert result['notification_eligible'] is True
    assert result['outreach_pathways']['public_comment_platform'] == 'facebook'
    assert 'Reply publicly on Facebook' in result['recommended_action']


def test_diagnostic_opportunity_is_suppressed_without_actionable_pathway():
    source = (
        "My novel has conflicting feedback from beta readers and I do not know what to revise. "
        "I am worried readers are confused about the plot."
    )
    result = normalise_qualification({
        'service_match': 'Manuscript Diagnostic', 'intent': 'problem_discussion',
        'summary': 'Conflicting feedback with an unresolved manuscript issue.', 'confidence': 0.90,
    }, source, source_url='https://www.reddit.com/r/writing/comments/abc/post/')

    assert result['score'] >= 40
    assert result['qualification_classification'] == 'potential_client'
    assert result['has_actionable_pathway'] is False
    assert result['notification_eligible'] is False
    assert not result['recommended_action']


def test_public_profile_contact_context_can_create_a_pathway_but_not_buying_evidence():
    source = "My novel has conflicting feedback from beta readers and I do not know what to revise. I am worried readers are confused about the plot."
    profile = 'Contact: author.contact@novelmail.co.uk'
    result = normalise_qualification({
        'service_match': 'Manuscript Diagnostic', 'intent': 'problem_discussion',
        'summary': 'Manuscript problem discussion.', 'confidence': 0.90,
    }, source, source_url='https://www.reddit.com/r/writing/comments/abc/post/', outreach_context=profile)

    assert result['qualification_classification'] == 'diagnostic_opportunity'
    assert result['notification_eligible'] is True
    assert result['outreach_pathways']['emails'] == ['author.contact@novelmail.co.uk']
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0


def test_dm_recommendation_priority_is_used_when_no_document_or_email_is_present():
    source = 'I am looking for a beta reader for my novel. DM me if you can help.'
    result = normalise_qualification({
        'service_match': 'Beta Reading', 'intent': 'problem_discussion',
        'summary': 'Request for beta-reading feedback.', 'confidence': 0.90,
    }, source, source_url='https://www.reddit.com/r/writing/comments/abc/post/')
    assert result['outreach_pathways']['dm_invited'] is True
    assert result['recommended_action'].startswith('Send requested DM')


def test_profile_bio_dm_me_phrase_is_not_a_post_specific_invitation():
    source = 'My novel has conflicting beta feedback and I am unsure what to revise.'
    profile = 'Contact author@novelmail.co.uk. DM me for general enquiries.'
    pathways = extract_outreach_pathways(
        source,
        'https://www.reddit.com/r/writing/comments/abc/post/',
        additional_context=profile,
    )
    assert pathways['emails'] == ['author@novelmail.co.uk']
    assert pathways['dm_invited'] is False
