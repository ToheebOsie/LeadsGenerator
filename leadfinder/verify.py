"""Conservative public-only Facebook post verifier.

Uses anonymous HTTP only: no cookies, credentials, browser profiles, login flows,
group joins, private APIs, or access-control workarounds. Ambiguous responses are
PENDING; only clear, post-specific evidence of a private/membership restriction
is REJECTED. Missing publication-date metadata remains pending here; the separate hard-filter layer may accept a validated Google search-date filter provisionally.
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlparse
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

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key and attrs.get("content"):
                self.meta[key] = attrs["content"]
        if tag == "time" and attrs.get("datetime"):
            self.times.append(attrs["datetime"])

    def handle_data(self, data):
        self.text_parts.append(data)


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
        if login_redirect or login_hits:
            evidence = ("Redirected to an authentication/checkpoint path" if login_redirect else
                        "Generic login interstitial: " + "; ".join(login_hits))
            return _result(candidate, "PENDING", "Facebook returned a login/interstitial page; post visibility is unverified",
                           response=r, final_url=final_url, page_type="login_interstitial", evidence=evidence)
        if unavailable_hits:
            return _result(candidate, "PENDING", "Facebook returned a generic unavailable-content message; restriction is unconfirmed",
                           response=r, final_url=final_url, page_type="generic_unavailable",
                           evidence="Matched ambiguous message: " + "; ".join(unavailable_hits))

        parser = MetaParser()
        parser.feed(body)
        date_value = (parser.meta.get("article:published_time") or
                      parser.meta.get("og:published_time") or
                      (parser.times[0] if parser.times else None))
        post_date = _parse_date(date_value)
        text = " ".join(parser.text_parts)

        # A successful HTTP 200 alone is not evidence of a publicly visible post.
        has_post_metadata = bool(parser.meta.get("og:title") or parser.meta.get("twitter:title"))
        if len(text.strip()) < 80 or not has_post_metadata:
            return _result(candidate, "PENDING", "HTTP 200 response did not expose identifiable public post content",
                           response=r, final_url=final_url, page_type="unidentified_html",
                           evidence=f"Text length={len(text.strip())}; identifiable title metadata={has_post_metadata}")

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
