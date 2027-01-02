import httpx

from leadfinder.telegram import TelegramNotifier, normalize_chat_ids


LEAD = {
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
}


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
    sent = notifier.send_lead(LEAD)

    assert sent is True
    message = captured['payload']['text']
    assert 'Original post age: Not independently verified' in message
    assert 'Date eligibility: provisional (Google search filter;' in message
    assert '2026-11-28 through 2026-12-29' in message
    assert 'None days' not in message


def test_chat_ids_are_trimmed_deduplicated_and_keep_channel_usernames():
    assert normalize_chat_ids(' 123, 456,123, @editorial_channel ,, -1009 ') == (
        '123', '456', '@editorial_channel', '-1009'
    )
    assert normalize_chat_ids(['123, 456', '456', '@channel']) == (
        '123', '456', '@channel'
    )


def test_multi_recipient_send_attempts_all_recipients_after_one_fails(monkeypatch):
    attempted = []

    def fake_post(url, json, timeout):
        attempted.append(json['chat_id'])
        if json['chat_id'] == 'chat-b':
            raise httpx.ConnectError('recipient temporarily unavailable')

        class Response:
            def raise_for_status(self):
                return None
        return Response()

    monkeypatch.setattr(httpx, 'post', fake_post)
    notifier = TelegramNotifier('test-token', 'chat-a, chat-b, chat-c')

    assert notifier.chat_ids == ('chat-a', 'chat-b', 'chat-c')
    assert notifier.send_lead(LEAD) is False
    assert attempted == ['chat-a', 'chat-b', 'chat-c']


def test_plural_environment_variable_takes_precedence_and_deduplicates(monkeypatch):
    from leadfinder.config import _telegram_chat_ids

    monkeypatch.setenv('TELEGRAM_CHAT_IDS', ' 111,222, 111 ')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '999')
    assert _telegram_chat_ids() == ('111', '222')


def test_legacy_environment_variable_supports_comma_separated_ids(monkeypatch):
    from leadfinder.config import _telegram_chat_ids

    monkeypatch.delenv('TELEGRAM_CHAT_IDS', raising=False)
    monkeypatch.setenv('TELEGRAM_CHAT_ID', ' 111, 222, ')
    assert _telegram_chat_ids() == ('111', '222')


def test_telegram_notification_renders_clickable_contact_and_source_links(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured['payload'] = json
        class Response:
            def raise_for_status(self):
                return None
        return Response()

    monkeypatch.setattr(httpx, 'post', fake_post)
    lead = {
        **LEAD,
        'qualification_classification': 'diagnostic_opportunity',
        'outreach_pathways': {
            'emails': ['author@novelmail.co.uk'],
            'google_docs': ['https://docs.google.com/document/d/abc123/edit'],
            'dm_invited': True,
            'public_comment_platform': 'goodreads',
        },
        'recommended_action': 'Review the opening pages and offer constructive feedback.',
    }
    notifier = TelegramNotifier('test-token', 'test-chat')
    assert notifier.send_lead(lead) is True
    payload = captured['payload']
    assert payload['parse_mode'] == 'HTML'
    assert 'mailto:author@novelmail.co.uk' in payload['text']
    assert 'href="https://docs.google.com/document/d/abc123/edit"' in payload['text']
    assert 'href="https://www.facebook.com/post/1"' in payload['text']
    assert 'Diagnostic opportunity · human review before outreach' in payload['text']
    assert 'Review the opening pages' in payload['text']


def test_telegram_formatter_escapes_untrusted_post_content():
    lead = {
        **LEAD,
        'summary': '<script>alert("x")</script> & other text',
        'outreach_pathways': {'emails': ['author@novelmail.co.uk<script>'],
                              'google_docs': ['javascript:alert(1)'],
                              'dm_invited': False, 'public_comment_platform': None},
    }
    message = TelegramNotifier._message(lead)
    assert '<script>' not in message
    assert 'javascript:alert(1)' not in message
    assert '&lt;script&gt;' in message
