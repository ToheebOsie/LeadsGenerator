import httpx

from leadfinder.telegram import TelegramNotifier


def test_telegram_notification_handles_missing_original_post_date(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured['url'] = url
        captured['payload'] = json
        class Response:
            def raise_for_status(self):
                return None
        return Response()

    monkeypatch.setattr(httpx, 'post', fake_post)
    notifier = TelegramNotifier('test-token', 'test-chat')
    sent = notifier.send_lead({
        'score': 82,
        'service_match': 'Beta Reading',
        'intent': 'explicit_request',
        'url': 'https://www.facebook.com/post/1',
        'age_days': None,
        'date_confidence': 'provisional',
        'date_eligibility_basis': 'google_search_filter',
        'search_date_filter_start': '2026-11-28',
        'search_date_filter_end': '2026-12-29',
        'summary': 'Author requested a paid beta reader.',
    })

    assert sent is True
    message = captured['payload']['text']
    assert 'Original post age: Not independently verified' in message
    assert 'Date eligibility: provisional (Google search filter;' in message
    assert '2026-11-28 through 2026-12-29' in message
    assert 'None days' not in message
