"""Conservative public-only Facebook post verifier.

Uses anonymous HTTP only: no cookies, credentials, browser profiles, login flows,
group joins, private APIs, or access-control workarounds. Ambiguous responses are
PENDING; only clear, post-specific evidence of a private/membership restriction
is REJECTED. Missing publication-date metadata remains pending here; the separate hard-filter layer may accept a validated Google search-date filter provisionally.
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urlparse
import httpx
from .models import SearchCandidate, Verification

# These phrases are intentionally specific. Generic login prompts and generic
# "content unavailable" messages are not proof that an individual post is private.
PRIVATE_CONTENT_MARKERS = (
    "this group is private",
    "only members can see posts in this group",
    "only members of this group can see",
    "you must be a member of this group to see this post",
    "this post is only visible to members",
    "this content is only available to members of this group",
)
LOGIN_INTERSTITIAL_MARKERS = (
    "log in to facebook",
    "login_form",
    "you must log in",
    "log in or sign up",
    "create new account",
    "sign up for facebook",
)
GENERIC_UNAVAILABLE_MARKERS = (
    "content isn't available",
    "this content isn't available right now",
    "this page isn't available",
    "the link you followed may be broken",
    "the page may have been removed",
)

class MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.times = []
        self.text_parts = []
        self._skip_depth = 0
        self.article_parts = []
        self._article_depth = 0
        self._articles_seen = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'noscript'}:
            self._skip_depth += 1
        attrs = dict(attrs)
        if tag == 'article':
            self._article_depth += 1
            self._articles_seen += self._article_depth == 1
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key and attrs.get("content"):
                self.meta[key] = attrs["content"]
        if tag == "time" and attrs.get("datetime"):
            self.times.append(attrs["datetime"])

    def handle_data(self, data):
        if self._skip_depth == 0:
            self.text_parts.append(data)
            # Only the first article, and not articles nested in it (comments).
            if self._article_depth == 1 and self._articles_seen == 1:
                self.article_parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'article' and self._article_depth:
            self._article_depth -= 1
        if tag in {'script', 'style', 'noscript'} and self._skip_depth:
            self._skip_depth -= 1


def _individual_post_url(url: str) -> bool:
    """Return true only for URL shapes that identify one Facebook content item.

    Facebook has several permalink formats. Group/profile landing pages are
    deliberately not accepted as posts. Unknown formats remain inconclusive
    rather than being treated as public posts.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not (host == 'facebook.com' or host.endswith('.facebook.com')):
        return False
    path = (parsed.path or '').rstrip('/')
    lower_path = path.lower()
    query = parse_qs(parsed.query)

    if lower_path.endswith(('/permalink.php', '/story.php')):
        return bool(query.get('story_fbid'))
    if lower_path.endswith('/photo.php') or lower_path == '/photo':
        return bool(query.get('fbid'))
    if lower_path == '/watch':
        return bool(query.get('v'))
    if re.search(r"/groups/[^/]+/(?:posts|permalink|videos)/[^/]+$", lower_path):
        return True
    if re.search(r"/(?:posts|permalink|reel|videos)/[^/]+$", lower_path):
        return True
    if re.search(r"/[^/]+/(?:posts|permalink|videos|photos)/[^/]+$", lower_path):
        return True
    # Shared links are accepted only if Facebook redirects them to a supported
    # individual-content URL; a /share/p/<token> by itself is not proof.
    return False


def _known_collection_url(url: str) -> bool:
    parsed = urlparse(url)
    path = (parsed.path or '').rstrip('/').lower()
    if re.fullmatch(r'/groups/[^/]+', path):
        return True
    if re.fullmatch(r'/pages/[^/]+/\d+', path):
        return True
    if path in {'/profile.php', '/pages', '/groups', '/watch', '/'}:
        return True
    if path.endswith('/about') or path.endswith('/photos') or path.endswith('/videos'):
        return True
    return False


def _parse_date(value):
    if not value:
        return None
    try:
        value = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None


def _result(candidate, status, reason, *, public=False, auth=None, member=None,
            post_date=None, post_text="", response=None,
            final_url=None, page_type="unknown", evidence="", outreach_context=""):
    return Verification(
        status, public, auth, member, post_date, reason, post_text,
        http_status=getattr(response, "status_code", None),
        requested_url=candidate.url,
        final_url=final_url or (str(getattr(response, "url", "")) or candidate.url),
        page_type=page_type,
        verification_evidence=evidence,
        verified_at=datetime.now(timezone.utc).isoformat(),
        outreach_context=str(outreach_context or '')[:4000],
    )


def _verify_facebook_post(candidate: SearchCandidate, client=None) -> Verification:
    parsed = urlparse(candidate.url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "facebook.com" or host.endswith(".facebook.com")):
        return _result(candidate, "REJECT", "URL is not an HTTPS Facebook URL",
                       page_type="invalid_source", evidence="URL host/scheme validation failed")

    owns_client = client is None
    c = client or httpx.Client(timeout=15, follow_redirects=True,
                               headers={"User-Agent": "SecondPairPublicLeadVerifier/1.1"})
    try:
        try:
            r = c.get(candidate.url)
        except httpx.HTTPError as exc:
            return _result(candidate, "PENDING", f"Public page could not be fetched: {type(exc).__name__}",
                           page_type="fetch_error", evidence=type(exc).__name__)

        final_url = str(r.url)
        final = urlparse(final_url)
        final_host = (final.hostname or "").lower()
        if final_host and not (final_host == "facebook.com" or final_host.endswith(".facebook.com")):
            return _result(candidate, "REJECT", "Post redirected away from Facebook", response=r,
                           final_url=final_url, page_type="external_redirect",
                           evidence=f"Final host is {final_host}")

        body = (r.text or "")[:2_000_000]
        low = body.lower()

        # A 401/403 from anonymous automation is not enough to distinguish a
        # private post from anti-automation/rate/access infrastructure.
        if r.status_code in (401, 403):
            return _result(candidate, "PENDING", f"HTTP {r.status_code}; public access could not be established",
                           response=r, final_url=final_url, page_type="http_access_block",
                           evidence=f"HTTP status {r.status_code}; no post-specific restriction established")
        if r.status_code == 429 or r.status_code >= 500 or r.status_code != 200:
            return _result(candidate, "PENDING", f"HTTP status {r.status_code}; verification inconclusive",
                           response=r, final_url=final_url, page_type="http_error",
                           evidence=f"HTTP status {r.status_code}")

        parser = MetaParser()
        parser.feed(body)
        post_body = (parser.meta.get("og:description") or parser.meta.get("twitter:description")
                     or parser.meta.get("description") or "").strip()

        private_hits = [marker for marker in PRIVATE_CONTENT_MARKERS if marker in low]
        if private_hits:
            return _result(candidate, "REJECT", "Explicit private-group or membership restriction detected",
                           auth=False, member=True, response=r, final_url=final_url,
                           page_type="explicit_membership_restriction",
                           evidence="Matched post-specific restriction: " + "; ".join(private_hits))

        # Redirects to login, generic login interstitials, and generic unavailable
        # messages remain inconclusive: do not mislabel them as confirmed private.
        final_path = (final.path or "").lower()
        login_redirect = any(part in final_path for part in ("/login", "/checkpoint", "/recover"))
        login_hits = [marker for marker in LOGIN_INTERSTITIAL_MARKERS if marker in low]
        unavailable_hits = [marker for marker in GENERIC_UNAVAILABLE_MARKERS if marker in low]
        # Public posts carry a sign-up bar. That is not a wall when the post's
        # own description is served and neither it nor the title asks for login.
        heading = f"{parser.meta.get('og:title', '')} {post_body}".lower()
        wall = ("you must log in" in low or any(m in heading for m in LOGIN_INTERSTITIAL_MARKERS)
                or "log into facebook" in heading or not post_body)
        if login_redirect or (login_hits and wall):
            evidence = ("Redirected to an authentication/checkpoint path" if login_redirect else
                        "Generic login interstitial: " + "; ".join(login_hits))
            return _result(candidate, "PENDING", "Facebook returned a login/interstitial page; post visibility is unverified",
                           response=r, final_url=final_url, page_type="login_interstitial", evidence=evidence)
        if unavailable_hits and wall:
            return _result(candidate, "PENDING", "Facebook returned a generic unavailable-content message; restriction is unconfirmed",
                           response=r, final_url=final_url, page_type="generic_unavailable",
                           evidence="Matched ambiguous message: " + "; ".join(unavailable_hits))

        date_value = (parser.meta.get("article:published_time") or
                      parser.meta.get("og:published_time") or
                      (parser.times[0] if parser.times else None))
        post_date = _parse_date(date_value)
        page_text = " ".join(parser.text_parts).strip()
        # Analyse only the post's own words. Whole-page text mixes in
        # navigation and other people's comments.
        text = post_body or " ".join(" ".join(parser.article_parts).split())

        # A title and a long body can describe a group/profile landing page.
        # Require a permalink-shaped final URL before public access can be
        # established. This prevents community pages from becoming lead posts.
        if not _individual_post_url(final_url):
            if _known_collection_url(final_url):
                return _result(candidate, "REJECT", "Facebook URL identifies a group, profile, or collection page rather than an individual post",
                               public=False, response=r, final_url=final_url,
                               page_type='non_post_page',
                               evidence=f"Final URL is not an individual-content permalink: {final.path}")
            return _result(candidate, "PENDING", "Facebook URL format does not establish an individual post permalink",
                           public=False, response=r, final_url=final_url,
                           page_type='unrecognized_url_format',
                           evidence=f"Final URL path is not a supported post permalink: {final.path}")

        # If Facebook publishes a canonical URL, it must also identify an
        # individual item; do not let a post-looking candidate URL mask a
        # redirect/canonicalization to a collection page.
        canonical_url = parser.meta.get('og:url')
        if canonical_url and not _individual_post_url(canonical_url):
            return _result(candidate, "PENDING", "Facebook canonical metadata does not identify an individual post",
                           public=False, response=r, final_url=final_url,
                           page_type='canonical_not_post',
                           evidence=f"og:url is not a recognised post permalink: {canonical_url[:300]}")

        # A successful HTTP 200 alone is not evidence of a publicly visible post.
        has_post_metadata = bool(parser.meta.get("og:title") or parser.meta.get("twitter:title"))
        if (len(page_text) < 80 and len(text) < 20) or not has_post_metadata:
            return _result(candidate, "PENDING", "HTTP 200 response did not expose identifiable public post content",
                           response=r, final_url=final_url, page_type="unidentified_html",
                           evidence=f"Text length={len(page_text)}; identifiable title metadata={has_post_metadata}")

        if post_date is None:
            return _result(candidate, "PENDING", "Public post content was exposed, but publication date could not be verified",
                           public=True, auth=False, member=False, post_date=None,
                           post_text=text[:12000], response=r, final_url=final_url,
                           page_type="public_post_date_missing",
                           evidence="Identifiable post metadata present; publication timestamp missing")

        return _result(candidate, "PASS", "Public post content and publication date extracted; apply age limit",
                       public=True, auth=False, member=False, post_date=post_date,
                       post_text=text[:12000], response=r, final_url=final_url,
                       page_type="public_post_date_verified",
                       evidence="Public post title/content and publication timestamp extracted")
    finally:
        if owns_client:
            c.close()


_VOID_TAGS = frozenset({
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
    'source', 'track', 'wbr',
})


class GoodreadsTopicParser(HTMLParser):
    """Extract the first original-topic body block, never a reply collection."""
    TARGET_TOKENS = {
        'topicpost', 'topic_post', 'topicbody', 'topic_body', 'topictext',
        'topic_text', 'discussiontopic', 'discussion_topic', 'postbody',
        'post_body', 'commenttext', 'comment_text', 'messagebody',
        'message_body',
    }

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.active_depth = None
        self.parts = []
        self.found = False

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            return
        attrs = dict(attrs)
        tokens = set((attrs.get('class') or '').lower().replace('-', '_').split())
        tokens.update((attrs.get('id') or '').lower().replace('-', '_').split())
        compact = {token.replace('_', '') for token in tokens}
        target = bool(tokens & self.TARGET_TOKENS or compact & self.TARGET_TOKENS)
        if not self.found and target and tag in {'div', 'article', 'section'}:
            self.found = True
            self.active_depth = self.depth
        self.depth += 1

    def handle_data(self, data):
        if self.found and self.active_depth is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in _VOID_TAGS:
            return
        self.depth = max(0, self.depth - 1)
        if self.found and self.active_depth is not None and self.depth <= self.active_depth:
            self.active_depth = None

    @property
    def text(self):
        return ' '.join(' '.join(self.parts).split()).strip()


def _host_matches(host: str, domain: str) -> bool:
    host = (host or '').lower().rstrip('.')
    return host == domain or host.endswith('.' + domain)


def _pending(candidate, reason, *, response=None, final_url=None, page_type='fetch_error', evidence=''):
    return _result(candidate, 'PENDING', reason, response=response, final_url=final_url,
                   page_type=page_type, evidence=evidence)


def _response_failure(candidate, response, final_url):
    if response.status_code in (401, 403):
        return _pending(candidate, f'HTTP {response.status_code}; public access could not be established',
                        response=response, final_url=final_url, page_type='http_access_block',
                        evidence=f'HTTP status {response.status_code}; no post-specific restriction established')
    if response.status_code == 429 or response.status_code >= 500 or response.status_code != 200:
        return _pending(candidate, f'HTTP status {response.status_code}; verification inconclusive',
                        response=response, final_url=final_url, page_type='http_error',
                        evidence=f'HTTP status {response.status_code}')
    return None


def _new_public_client(client=None):
    owns_client = client is None
    c = client or httpx.Client(
        timeout=15,
        follow_redirects=True,
        headers={'User-Agent': 'SecondPairPublicLeadVerifier/1.2'},
    )
    return c, owns_client


def _get_with_headers(client, url, headers=None):
    if headers:
        return client.get(url, headers=headers)
    return client.get(url)


def _parse_human_date(value):
    if not value:
        return None
    value = ' '.join(str(value).split())
    parsed = _parse_date(value)
    if parsed:
        return parsed
    for pattern in (
        '%b %d, %Y', '%B %d, %Y', '%b %d %Y', '%B %d %Y',
        '%Y-%m-%d', '%d %b %Y', '%d %B %Y',
    ):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    month_date = re.search(
        r'\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|'
        r'Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+'
        r'\d{1,2},?\s+\d{4}\b', value, re.I,
    )
    if month_date:
        return _parse_human_date(month_date.group(0))
    return None


def _parse_date_from_page(parser, page_text=''):
    value = (parser.meta.get('article:published_time') or
             parser.meta.get('og:published_time') or
             parser.meta.get('datepublished') or
             parser.meta.get('date') or
             (parser.times[0] if parser.times else None))
    return _parse_date(value) or _parse_human_date(page_text[:1000])


def _goodreads_topic_url(url: str) -> bool:
    parsed = urlparse(url)
    return bool(
        parsed.scheme == 'https'
        and _host_matches(parsed.hostname or '', 'goodreads.com')
        and re.match(r'^/topic/show/\d+(?:[-/]|$)', parsed.path or '', re.I)
    )


def _verify_goodreads(candidate: SearchCandidate, client=None) -> Verification:
    if not _goodreads_topic_url(candidate.url):
        return _result(candidate, 'REJECT', 'Goodreads URL is not an individual topic/show thread',
                       page_type='non_post_page', evidence='Expected /topic/show/<topic-id> URL')
    c, owns_client = _new_public_client(client)
    try:
        try:
            response = c.get(candidate.url)
        except httpx.HTTPError as exc:
            return _pending(candidate, f'Public Goodreads topic could not be fetched: {type(exc).__name__}',
                            page_type='fetch_error', evidence=type(exc).__name__)
        final_url = str(response.url)
        final = urlparse(final_url)
        if not _host_matches(final.hostname or '', 'goodreads.com'):
            return _result(candidate, 'PENDING', 'Goodreads redirected outside its public topic page',
                           response=response, final_url=final_url, page_type='external_redirect',
                           evidence=f'Final host is {final.hostname or "unknown"}')
        failed = _response_failure(candidate, response, final_url)
        if failed:
            return failed
        body = (response.text or '')[:2_000_000]
        low = body.lower()
        parser = MetaParser()
        parser.feed(body)
        topic_parser = GoodreadsTopicParser()
        topic_parser.feed(body)
        page_text = ' '.join(parser.text_parts)
        # Goodreads may expose the topic summary in OG metadata even when the
        # visual body uses an unfamiliar class name. Never substitute replies.
        post_text = topic_parser.text or (parser.meta.get('og:description') or '').strip()
        if not post_text and any(token in low for token in ('sign in', 'log in', 'login')):
            return _pending(candidate, 'Goodreads returned a login/interstitial page; topic visibility is unverified',
                            response=response, final_url=final_url, page_type='login_interstitial',
                            evidence='No original-topic body or OG description exposed')
        if not post_text:
            return _pending(candidate, 'Goodreads page did not expose the original topic body',
                            response=response, final_url=final_url, page_type='unidentified_html',
                            evidence='No topic body selector or OG description found')
        post_date = _parse_date_from_page(parser, page_text)
        return _result(
            candidate, 'PASS' if post_date else 'PENDING',
            'Public Goodreads topic body extracted; apply age limit' if post_date else
            'Public Goodreads topic body extracted, but publication date is unavailable',
            public=True, auth=False, member=False, post_date=post_date,
            post_text=post_text[:12000], response=response, final_url=final_url,
            page_type='public_post_date_verified' if post_date else 'public_post_date_missing',
            evidence='Original topic body extracted without subsequent replies' +
                     ('; publication date extracted' if post_date else '; date metadata missing'),
        )
    finally:
        if owns_client:
            c.close()


def _reddit_json_url(url: str) -> str:
    parsed = urlparse(url)
    path = (parsed.path or '').rstrip('/')
    return parsed._replace(path=path + '.json', query='', fragment='').geturl()


def _reddit_post_url(url: str) -> bool:
    parsed = urlparse(url)
    return bool(
        parsed.scheme == 'https'
        and _host_matches(parsed.hostname or '', 'reddit.com')
        and re.match(r'^/r/[^/]+/comments/[^/]+(?:/[^/]*)?/?$', parsed.path or '', re.I)
    )


def _reddit_public_description(client, author):
    """Best-effort public profile metadata; errors never block post verification."""
    if not author or author in {'[deleted]', 'AutoModerator'}:
        return ''
    from urllib.parse import quote
    profile_url = f'https://www.reddit.com/user/{quote(str(author), safe="")}/about.json'
    try:
        response = _get_with_headers(
            client, profile_url,
            headers={'User-Agent': 'SecondPairPublicLeadVerifier/1.2'},
        )
        if response.status_code != 200:
            return ''
        payload = response.json()
        description = payload.get('data', {}).get('subreddit', {}).get('public_description', '')
        return str(description or '')[:4000]
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
        return ''


def _verify_reddit(candidate: SearchCandidate, client=None) -> Verification:
    if not _reddit_post_url(candidate.url):
        return _result(candidate, 'REJECT', 'Reddit URL is not an individual subreddit comments post',
                       page_type='non_post_page', evidence='Expected /r/<subreddit>/comments/<id>/ URL')
    c, owns_client = _new_public_client(client)
    try:
        try:
            response = _get_with_headers(
                c, _reddit_json_url(candidate.url),
                headers={'User-Agent': 'SecondPairPublicLeadVerifier/1.2'},
            )
        except httpx.HTTPError as exc:
            return _pending(candidate, f'Public Reddit post could not be fetched: {type(exc).__name__}',
                            page_type='fetch_error', evidence=type(exc).__name__)
        final_url = str(response.url)
        final = urlparse(final_url)
        if not _host_matches(final.hostname or '', 'reddit.com'):
            return _result(candidate, 'PENDING', 'Reddit redirected outside its public post endpoint',
                           response=response, final_url=final_url, page_type='external_redirect',
                           evidence=f'Final host is {final.hostname or "unknown"}')
        failed = _response_failure(candidate, response, final_url)
        if failed:
            return failed
        try:
            payload = response.json()
            post = payload[0]['data']['children'][0]['data']
        except (ValueError, TypeError, KeyError, IndexError):
            return _pending(candidate, 'Reddit JSON response did not contain a post record',
                            response=response, final_url=final_url, page_type='unidentified_json',
                            evidence='Expected data[0].data.children[0].data')
        selftext = str(post.get('selftext') or '').strip()
        if selftext.lower() in {'[removed]', '[deleted]'}:
            return _result(candidate, 'REJECT', 'Reddit post has been removed or deleted',
                           response=response, final_url=final_url, page_type='removed_post',
                           evidence=f'Reddit selftext is {selftext}')
        title = str(post.get('title') or '').strip()
        post_text = '\n'.join(part for part in (title, selftext) if part).strip()
        if not post_text:
            return _pending(candidate, 'Reddit post record did not expose title or selftext',
                            response=response, final_url=final_url, page_type='empty_post',
                            evidence='No title or selftext in public post JSON')
        post_date = None
        try:
            timestamp = float(post.get('created_utc'))
            post_date = datetime.fromtimestamp(timestamp, timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        profile_description = _reddit_public_description(c, post.get('author'))
        return _result(
            candidate, 'PASS' if post_date else 'PENDING',
            'Public Reddit post and publication timestamp extracted; apply age limit' if post_date else
            'Public Reddit post extracted, but publication timestamp is unavailable',
            public=True, auth=False, member=False, post_date=post_date,
            post_text=post_text[:12000], response=response, final_url=final_url,
            page_type='public_post_date_verified' if post_date else 'public_post_date_missing',
            evidence='Public Reddit title/selftext extracted' +
                     ('; author public profile description inspected' if profile_description else
                      '; no public profile description exposed'),
            outreach_context=profile_description,
        )
    finally:
        if owns_client:
            c.close()


_THREADS_DOMAINS = ('threads.com', 'threads.net')
_POST_PATHS = {
    'threads.com': r'^/(?:@[^/]+/post|t)/[^/]+',
    'threads.net': r'^/(?:@[^/]+/post|t)/[^/]+',
    'instagram.com': r'^/(?:[^/]+/)?(?:p|reel|tv)/[^/]+',
    'substack.com': r'^/(?:p/[^/]+|home/post/p-\d+|@[^/]+/(?:note/|p-)[^/]+)',
}


def _verify_public_html(candidate: SearchCandidate, domain: str, client=None) -> Verification:
    parsed = urlparse(candidate.url)
    if parsed.scheme != 'https' or not _host_matches(parsed.hostname or '', domain):
        return _result(candidate, 'REJECT', f'URL is not an HTTPS {domain} URL',
                       page_type='invalid_source', evidence='URL host/scheme validation failed')
    if not re.match(_POST_PATHS[domain], parsed.path or '', re.I):
        return _result(candidate, 'REJECT', f'{domain} URL does not identify a post page',
                       page_type='non_post_page', evidence=f'Non-post path: {parsed.path}')
    domains = _THREADS_DOMAINS if domain in _THREADS_DOMAINS else (domain,)
    c, owns_client = _new_public_client(client)
    try:
        try:
            response = c.get(candidate.url)
        except httpx.HTTPError as exc:
            return _pending(candidate, f'Public {domain} page could not be fetched: {type(exc).__name__}',
                            page_type='fetch_error', evidence=type(exc).__name__)
        final_url = str(response.url)
        final = urlparse(final_url)
        if not any(_host_matches(final.hostname or '', item) for item in domains):
            return _result(candidate, 'PENDING', f'{domain} redirected outside its public post page',
                           response=response, final_url=final_url, page_type='external_redirect',
                           evidence=f'Final host is {final.hostname or "unknown"}')
        failed = _response_failure(candidate, response, final_url)
        if failed:
            return failed
        if (not re.match(_POST_PATHS[domain], final.path or '', re.I)
                and not any(part in (final.path or '').lower() for part in ('/login', '/signin', '/checkpoint'))):
            return _result(candidate, 'PENDING', f'{domain} redirected to a page that is not a post',
                           response=response, final_url=final_url, page_type='non_post_page',
                           evidence=f'Non-post path: {final.path}')
        body = (response.text or '')[:2_000_000]
        parser = MetaParser()
        parser.feed(body)
        description = (parser.meta.get('og:description') or
                       parser.meta.get('twitter:description') or
                       parser.meta.get('description') or '').strip()
        article_text = ' '.join(' '.join(parser.article_parts).split()).strip()
        post_text = description or article_text
        date_value = (parser.meta.get('article:published_time') or
                      parser.meta.get('og:published_time') or
                      (parser.times[0] if parser.times else None))
        post_date = _parse_date(date_value)
        final_path = (final.path or '').lower()
        low = body.lower()
        login_redirect = any(part in final_path for part in ('/login', '/signin', '/checkpoint'))
        login_words = ('log in to continue', 'sign in to continue', 'log in to view',
                       'sign in to view', 'log in to see', 'sign in to see')
        if not post_text and (login_redirect or any(term in low for term in login_words)):
            return _pending(candidate, f'{domain} returned a login interstitial; post visibility is unverified',
                            response=response, final_url=final_url, page_type='login_interstitial',
                            evidence='Login indicators present and no OG description/article body exposed')
        if not post_text:
            return _pending(candidate, f'{domain} page did not expose identifiable post text',
                            response=response, final_url=final_url, page_type='unidentified_html',
                            evidence='No OG description, Twitter description or article body found')
        # Do not count generic platform login boilerplate as the post itself.
        if description and any(term in description.lower() for term in (
            'log in to join the conversation', 'sign up to join the conversation',
            'join the conversation', 'see what people are saying',
        )):
            return _pending(candidate, f'{domain} exposed platform login/marketing metadata, not post text',
                            response=response, final_url=final_url, page_type='login_interstitial',
                            evidence='OG description matched generic platform boilerplate')
        page_type = 'public_post_date_verified' if post_date else 'public_post_date_missing'
        return _result(
            candidate, 'PASS' if post_date else 'PENDING',
            f'Public {domain} post text and publication date extracted; apply age limit' if post_date else
            f'Public {domain} post text extracted, but publication date is unavailable',
            public=True, auth=False, member=False, post_date=post_date,
            post_text=post_text[:12000], response=response, final_url=final_url,
            page_type=page_type,
            evidence='Public OG/article post text extracted' +
                     ('; publication timestamp extracted' if post_date else '; publication timestamp missing'),
        )
    finally:
        if owns_client:
            c.close()


def verify_public_post(candidate: SearchCandidate, client=None) -> Verification:
    """Dispatch to conservative anonymous verifiers for supported public platforms."""
    parsed = urlparse(candidate.url)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https':
        return _result(candidate, 'REJECT', 'Only HTTPS public-post URLs are supported',
                       page_type='invalid_source', evidence='URL scheme validation failed')
    if _host_matches(host, 'facebook.com'):
        return _verify_facebook_post(candidate, client)
    if _host_matches(host, 'goodreads.com'):
        return _verify_goodreads(candidate, client)
    if _host_matches(host, 'reddit.com'):
        return _verify_reddit(candidate, client)
    for domain in (*_THREADS_DOMAINS, 'substack.com', 'instagram.com'):
        if _host_matches(host, domain):
            return _verify_public_html(candidate, domain, client)
    return _result(candidate, 'REJECT', 'URL host is not on the supported public-platform allowlist',
                   page_type='invalid_source', evidence=f'Unsupported host: {host or "unknown"}')
