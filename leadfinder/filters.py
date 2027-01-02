"""Hard eligibility filters for public access and publication-date recency."""
import re
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

from .models import SearchCandidate, Verification


_AFTER_RE = re.compile(r"(?<!\S)after:(\d{4}-\d{2}-\d{2})(?=\s|$)")
_BEFORE_RE = re.compile(r"(?<!\S)before:(\d{4}-\d{2}-\d{2})(?=\s|$)")


def _utc_datetime(value):
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def has_valid_google_date_filter(candidate: SearchCandidate, max_age_days: int = 30) -> bool:
    """Validate that a successful search carries the expected rolling date query.

    The runner stamps provenance only after the provider call succeeds. These
    additional checks ensure the stored query, filter dates and execution time
    agree; a bare or malformed date string is not sufficient provenance.
    """
    if not candidate or max_age_days < 1:
        return False
    if not (candidate.search_provider or '').strip():
        return False
    if not (candidate.search_executed_at or '').strip():
        return False
    if not (candidate.search_query or '').strip():
        return False

    try:
        executed_at = datetime.fromisoformat(
            candidate.search_executed_at.replace('Z', '+00:00')
        )
        if executed_at.tzinfo is None:
            return False
        executed_date = executed_at.astimezone(timezone.utc).date()
        start = date.fromisoformat(candidate.search_date_filter_start or '')
        end = date.fromisoformat(candidate.search_date_filter_end or '')
        if start.isoformat() != candidate.search_date_filter_start:
            return False
        if end.isoformat() != candidate.search_date_filter_end:
            return False
    except (TypeError, ValueError):
        return False

    expected_start = executed_date - timedelta(days=max_age_days)
    expected_end = executed_date + timedelta(days=1)
    if start != expected_start or end != expected_end or end <= start:
        return False

    query_after = _AFTER_RE.findall(candidate.search_query)
    query_before = _BEFORE_RE.findall(candidate.search_query)
    return (
        query_after == [start.isoformat()]
        and query_before == [end.isoformat()]
    )


def evaluate_hard_filters(
    v: Verification,
    now: datetime,
    max_age_days: int = 30,
    candidate: SearchCandidate | None = None,
) -> Verification:
    """Apply independent public-access and date-eligibility requirements.

    A verified source-platform timestamp takes precedence. Facebook records
    retain the legacy ``facebook_timestamp`` basis; other supported platforms
    use ``source_timestamp``. Only when the source timestamp is absent may a
    validated, successfully executed Google date-filter search establish
    provisional date eligibility. Google result dates are never treated as
    original source-post dates.
    """
    # Preserve definitive access/source rejections produced by the verifier.
    if v.status == 'REJECT':
        return v

    if v.authentication_required is True or v.membership_required is True:
        return replace(v, status='REJECT', reason=v.reason or 'Confirmed access restriction')

    if not v.public_access_verified:
        return replace(v, status='PENDING', reason=v.reason or 'Public accessibility not established')

    if v.post_date is None:
        if has_valid_google_date_filter(candidate, max_age_days):
            return replace(
                v,
                status='PASS',
                reason='Public access verified; date eligibility is provisional from the Google search filter',
                date_eligibility_basis='google_search_filter',
                date_confidence='provisional',
            )
        return replace(
            v,
            status='PENDING',
            reason='Publication date unavailable and valid Google search-date provenance not established',
            date_eligibility_basis=None,
            date_confidence=None,
        )

    post_date = _utc_datetime(v.post_date)
    current = _utc_datetime(now)
    age_seconds = (current - post_date).total_seconds()
    source_host = ''
    if candidate and candidate.url:
        try:
            source_host = (urlparse(candidate.url).hostname or '').lower().rstrip('.')
        except ValueError:
            source_host = ''
    facebook_source = source_host == 'facebook.com' or source_host.endswith('.facebook.com') or not source_host
    date_fields = {
        'date_eligibility_basis': 'facebook_timestamp' if facebook_source else 'source_timestamp',
        'date_confidence': 'high',
    }
    if age_seconds < 0:
        return replace(
            v,
            status='PENDING',
            reason='Post date is in the future; verify manually',
            **date_fields,
        )
    if age_seconds > max_age_days * 86400:
        return replace(
            v,
            status='REJECT',
            reason='Post is older than allowed window',
            **date_fields,
        )
    return replace(
        v,
        status='PASS',
        reason=('Public access and verified Facebook publication-date filters passed'
                if facebook_source else 'Public access and verified source-platform publication date passed'),
        **date_fields,
    )
