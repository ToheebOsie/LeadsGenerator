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
            final_url=None, page_type="unknown", evidence=""):
    return Verification(
        status, public, auth, member, post_date, reason, post_text,
        http_status=getattr(response, "status_code", None),
        requested_url=candidate.url,
        final_url=final_url or (str(getattr(response, "url", "")) or candidate.url),
        page_type=page_type,
        verification_evidence=evidence,
        verified_at=datetime.now(timezone.utc).isoformat(),
    )


def verify_public_post(candidate: SearchCandidate, client=None) -> Verification:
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
