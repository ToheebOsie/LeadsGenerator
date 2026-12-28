from datetime import datetime, timezone, timedelta
from leadfinder.models import Verification
from leadfinder.filters import evaluate_hard_filters

NOW=datetime(2026,12,28,6,0,tzinfo=timezone.utc)

def v(age, public=True, comments=None):
    return Verification("PASS", public, False, False,
                        NOW-timedelta(days=age) if age is not None else None, "test")

def test_accepts_exactly_30_days_regardless_of_comment_count():
    assert evaluate_hard_filters(v(30, comments=9999), NOW).status == "PASS"

def test_rejects_31_days():
    assert evaluate_hard_filters(v(31), NOW).status == "REJECT"

def test_unknown_date_is_pending():
    assert evaluate_hard_filters(v(None), NOW).status == "PENDING"

def test_non_public_is_not_passed():
    assert evaluate_hard_filters(v(2, public=False), NOW).status != "PASS"

def test_missing_comment_count_does_not_block_pass():
    result = evaluate_hard_filters(v(2, comments=None), NOW)
    assert result.status == "PASS"

def test_future_date_is_pending():
    future = Verification("PASS", True, False, False, NOW+timedelta(days=1), "test")
    assert evaluate_hard_filters(future, NOW).status == "PENDING"

def test_hard_filter_preserves_verification_audit_diagnostics():
    v0 = Verification('PENDING', False, None, None, None, 'HTTP 403 inconclusive',
                     http_status=403, requested_url='https://www.facebook.com/post/1',
                     final_url='https://www.facebook.com/post/1', page_type='http_access_block',
                     verification_evidence='HTTP 403; no post-specific restriction')
    result = evaluate_hard_filters(v0, NOW)
    assert result.status == 'PENDING'
    assert result.http_status == 403
    assert result.page_type == 'http_access_block'
    assert result.verification_evidence == 'HTTP 403; no post-specific restriction'


def test_definitive_verifier_rejection_is_not_downgraded_to_pending():
    rejected = Verification(
        "REJECT", False, None, None, None, "Redirected away from Facebook"
    )
    result = evaluate_hard_filters(rejected, NOW)
    assert result.status == "REJECT"
    assert result.reason == "Redirected away from Facebook"
