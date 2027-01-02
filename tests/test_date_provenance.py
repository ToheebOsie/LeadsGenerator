from datetime import datetime, timedelta, timezone

from leadfinder.filters import evaluate_hard_filters
from leadfinder.models import SearchCandidate, Verification

NOW = datetime(2026, 12, 28, 6, 0, tzinfo=timezone.utc)


def candidate_with_valid_filter(executed_at=NOW, **overrides):
    start = (executed_at.date() - timedelta(days=30)).isoformat()
    end = (executed_at.date() + timedelta(days=1)).isoformat()
    values = {
        'url': 'https://www.facebook.com/post/1',
        'query_id': 'Q01',
        'source_country': 'us',
        'search_query': f'site:facebook.com beta reader after:{start} before:{end}',
        'search_provider': 'serper',
        'search_executed_at': executed_at.isoformat(),
        'search_date_filter_start': start,
        'search_date_filter_end': end,
    }
    values.update(overrides)
    return SearchCandidate(**values)


def public_verification(post_date=None, status='PENDING'):
    return Verification(
        status, True, False, False, post_date,
        'Public post content exposed',
        'A public post seeking editorial feedback.' * 5,
        page_type='public_post_date_missing' if post_date is None else 'public_post_date_verified',
    )


def test_missing_facebook_timestamp_passes_provisionally_with_valid_successful_search_provenance():
    result = evaluate_hard_filters(
        public_verification(), NOW, candidate=candidate_with_valid_filter()
    )
    assert result.status == 'PASS'
    assert result.post_date is None
    assert result.date_eligibility_basis == 'google_search_filter'
    assert result.date_confidence == 'provisional'


def test_missing_facebook_timestamp_without_provenance_remains_pending():
    result = evaluate_hard_filters(public_verification(), NOW)
    assert result.status == 'PENDING'
    assert result.date_eligibility_basis is None


def test_malformed_or_incomplete_date_filter_provenance_remains_pending():
    candidate = candidate_with_valid_filter(search_date_filter_start='not-a-date')
    result = evaluate_hard_filters(public_verification(), NOW, candidate=candidate)
    assert result.status == 'PENDING'

    candidate = candidate_with_valid_filter(search_executed_at='not-a-timestamp')
    assert evaluate_hard_filters(public_verification(), NOW, candidate=candidate).status == 'PENDING'

    candidate = candidate_with_valid_filter(search_provider='')
    assert evaluate_hard_filters(public_verification(), NOW, candidate=candidate).status == 'PENDING'


def test_missing_query_operator_or_mismatched_query_bounds_remains_pending():
    candidate = candidate_with_valid_filter(search_query='site:facebook.com beta reader')
    assert evaluate_hard_filters(public_verification(), NOW, candidate=candidate).status == 'PENDING'

    candidate = candidate_with_valid_filter(
        search_query='site:facebook.com beta reader after:2026-11-27 before:2026-12-29'
    )
    assert evaluate_hard_filters(public_verification(), NOW, candidate=candidate).status == 'PENDING'


def test_duplicate_or_malformed_date_operators_do_not_establish_provenance():
    candidate = candidate_with_valid_filter()
    candidate.search_query += ' after:2026-11-28'
    assert evaluate_hard_filters(public_verification(), NOW, candidate=candidate).status == 'PENDING'


def test_verified_old_facebook_timestamp_overrides_valid_google_filter():
    old_date = NOW - timedelta(days=30, seconds=1)
    result = evaluate_hard_filters(
        public_verification(old_date, status='PASS'),
        NOW,
        candidate=candidate_with_valid_filter(),
    )
    assert result.status == 'REJECT'
    assert result.date_eligibility_basis == 'facebook_timestamp'
    assert result.date_confidence == 'high'


def test_exact_30_day_facebook_boundary_passes_and_timezone_is_normalised():
    plus_five = timezone(timedelta(hours=5))
    same_instant_at_boundary = (NOW - timedelta(days=30)).astimezone(plus_five)
    result = evaluate_hard_filters(
        public_verification(same_instant_at_boundary, status='PASS'), NOW
    )
    assert result.status == 'PASS'
    assert result.date_eligibility_basis == 'facebook_timestamp'
    assert result.date_confidence == 'high'


def test_future_facebook_timestamp_remains_pending_even_with_search_provenance():
    result = evaluate_hard_filters(
        public_verification(NOW + timedelta(minutes=1), status='PASS'),
        NOW,
        candidate=candidate_with_valid_filter(),
    )
    assert result.status == 'PENDING'
    assert result.date_eligibility_basis == 'facebook_timestamp'


def test_google_result_date_is_not_used_as_original_facebook_date():
    candidate = candidate_with_valid_filter(search_result_date='Dec 27, 2026')
    result = evaluate_hard_filters(public_verification(), NOW, candidate=candidate)
    assert result.status == 'PASS'
    assert result.post_date is None
    assert candidate.search_result_date == 'Dec 27, 2026'


def test_verified_non_facebook_source_timestamp_uses_generic_source_basis():
    reddit_candidate = candidate_with_valid_filter(
        url='https://www.reddit.com/r/writing/comments/abc/post/'
    )
    old_date = NOW - timedelta(days=30, seconds=1)
    result = evaluate_hard_filters(
        public_verification(old_date, status='PASS'), NOW, candidate=reddit_candidate
    )
    assert result.status == 'REJECT'
    assert result.date_eligibility_basis == 'source_timestamp'
    assert result.date_confidence == 'high'
