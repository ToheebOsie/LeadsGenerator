from datetime import datetime, timezone
from leadfinder.models import SearchCandidate
from leadfinder.verify import verify_public_post

class Response:
    def __init__(self, url, status_code, text):
        self.url=url; self.status_code=status_code; self.text=text
class Client:
    def __init__(self, response): self.response=response
    def get(self, url): return self.response

def test_rejects_lookalike_domain():
    v=verify_public_post(SearchCandidate("https://facebook.com.evil.test/post/1"), Client(Response("https://facebook.com.evil.test/post/1",200,"")))
    assert v.status=="REJECT"

def test_login_wall_is_pending():
    body='<html><body>Log in to Facebook to see this content</body></html>'
    v=verify_public_post(SearchCandidate("https://www.facebook.com/author/posts/123456789"), Client(Response("https://www.facebook.com/author/posts/123456789",200,body)))
    assert v.status=="PENDING"
    assert v.page_type == "login_interstitial"

def test_missing_metadata_stays_pending():
    body='<html><head><meta property="og:title" content="Public post"></head><body>Public post content with enough text to inspect, but no date or comments are shown here.</body></html>'
    v=verify_public_post(SearchCandidate("https://www.facebook.com/author/posts/123456789"), Client(Response("https://www.facebook.com/author/posts/123456789",200,body)))
    assert v.status=="PENDING"
    assert v.public_access_verified is True


def test_generic_login_interstitial_is_pending_not_rejected():
    body = '<html><body>Log in to Facebook to see this content</body></html>'
    v = verify_public_post(SearchCandidate('https://www.facebook.com/author/posts/123456789'), Client(Response('https://www.facebook.com/login/', 200, body)))
    assert v.status == 'PENDING'
    assert v.public_access_verified is False
    assert v.page_type == 'login_interstitial'
    assert v.http_status == 200
    assert 'authentication/checkpoint' in v.verification_evidence or 'Generic login interstitial' in v.verification_evidence


def test_403_is_pending_not_proof_of_private_post():
    v = verify_public_post(SearchCandidate('https://www.facebook.com/author/posts/123456789'), Client(Response('https://www.facebook.com/author/posts/123456789', 403, 'Forbidden')))
    assert v.status == 'PENDING'
    assert v.authentication_required is None
    assert v.page_type == 'http_access_block'
    assert v.http_status == 403


def test_explicit_private_group_restriction_is_rejected():
    body = '<html><body>This group is private. Only members can see posts in this group.</body></html>'
    v = verify_public_post(SearchCandidate('https://www.facebook.com/groups/example/posts/1'), Client(Response('https://www.facebook.com/groups/example/posts/1', 200, body)))
    assert v.status == 'REJECT'
    assert v.membership_required is True
    assert v.page_type == 'explicit_membership_restriction'


def test_generic_unavailable_message_is_pending():
    body = "<html><body>Content isn't available right now.</body></html>"
    v = verify_public_post(SearchCandidate('https://www.facebook.com/author/posts/123456789'), Client(Response('https://www.facebook.com/author/posts/123456789', 200, body)))
    assert v.status == 'PENDING'
    assert v.page_type == 'generic_unavailable'


def test_login_redirect_is_pending_and_records_final_url():
    body = '<html><body>Log in or sign up</body></html>'
    v = verify_public_post(SearchCandidate('https://www.facebook.com/author/posts/123456789'), Client(Response('https://www.facebook.com/login/?next=%2Fsomepost', 200, body)))
    assert v.status == 'PENDING'
    assert v.final_url.startswith('https://www.facebook.com/login/')


def test_public_post_missing_date_is_pending_with_diagnostics():
    body = '<html><head><meta property="og:title" content="A public post"></head><body>' + ('A publicly visible post discussing a manuscript editor. ' * 4) + '</body></html>'
    v = verify_public_post(SearchCandidate('https://www.facebook.com/author/posts/123456789'), Client(Response('https://www.facebook.com/author/posts/123456789', 200, body)))
    assert v.status == 'PENDING'
    assert v.public_access_verified is True
    assert v.page_type == 'public_post_date_missing'
    assert v.verification_evidence


def test_rate_limit_and_server_errors_are_pending():
    for status in (429, 500, 503):
        v = verify_public_post(SearchCandidate('https://www.facebook.com/author/posts/123456789'), Client(Response('https://www.facebook.com/author/posts/123456789', status, 'Temporary error')))
        assert v.status == 'PENDING'
        assert v.http_status == status
        assert v.page_type == 'http_error'


def test_public_post_with_verified_date_passes_without_comment_metadata():
    body = '<html><head><meta property="og:title" content="A public post"><meta property="article:published_time" content="2026-12-20T10:00:00+00:00"></head><body>' + ('A publicly visible post seeking a manuscript editor. ' * 4) + '</body></html>'
    v = verify_public_post(SearchCandidate("https://www.facebook.com/author/posts/123456789"), Client(Response("https://www.facebook.com/author/posts/123456789", 200, body)))
    assert v.status == "PASS"
    assert v.post_date is not None


def test_membership_restriction_marker_alone_is_rejected():
    body = '<html><body>This post is only visible to members.</body></html>'
    v = verify_public_post(
        SearchCandidate('https://www.facebook.com/groups/example/posts/2'),
        Client(Response('https://www.facebook.com/groups/example/posts/2', 200, body)),
    )
    assert v.status == 'REJECT'
    assert v.membership_required is True
    assert v.public_access_verified is False


def test_group_landing_page_is_rejected_even_with_title_and_long_text():
    body = '<html><head><meta property="og:title" content="Writing community"></head><body>' + ('A general group description with lots of ordinary text. ' * 5) + '</body></html>'
    url = 'https://www.facebook.com/groups/writing-community/'
    v = verify_public_post(SearchCandidate(url), Client(Response(url, 200, body)))
    assert v.status == 'REJECT'
    assert v.public_access_verified is False
    assert v.page_type == 'non_post_page'


def test_profile_landing_page_is_not_accepted_as_a_post():
    body = '<html><head><meta property="og:title" content="Author profile"></head><body>' + ('An author profile with a biography and other public profile text. ' * 4) + '</body></html>'
    url = 'https://www.facebook.com/author.name'
    v = verify_public_post(SearchCandidate(url), Client(Response(url, 200, body)))
    assert v.status == 'PENDING'
    assert v.public_access_verified is False
    assert v.page_type == 'unrecognized_url_format'


def test_individual_group_post_permalink_can_pass():
    body = '<html><head><meta property="og:title" content="A public group post"></head><body>' + ('A publicly visible post about a manuscript and its revision. ' * 4) + '</body></html>'
    url = 'https://www.facebook.com/groups/writing-community/posts/987654321/'
    v = verify_public_post(SearchCandidate(url), Client(Response(url, 200, body)))
    assert v.status == 'PENDING'  # date is still required by the verifier
    assert v.public_access_verified is True
    assert v.page_type == 'public_post_date_missing'


def test_canonical_group_page_prevents_post_url_from_passing():
    body = '<html><head><meta property="og:title" content="Community page"><meta property="og:url" content="https://www.facebook.com/groups/writing-community/"></head><body>' + ('A publicly visible page with enough text to inspect. ' * 4) + '</body></html>'
    url = 'https://www.facebook.com/groups/writing-community/posts/987654321/'
    v = verify_public_post(SearchCandidate(url), Client(Response(url, 200, body)))
    assert v.status == 'PENDING'
    assert v.public_access_verified is False
    assert v.page_type == 'canonical_not_post'
