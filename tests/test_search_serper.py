import httpx
import pytest
from leadfinder.search import SerperSearch, build_search_provider
from leadfinder.config import Settings


def test_serper_maps_organic_facebook_results_and_ignores_other_domains():
    def handler(request):
        assert request.url.host == "google.serper.dev"
        assert request.headers["X-API-KEY"] == "test-key"
        payload = __import__("json").loads(request.content)
        assert payload["q"] == 'site:facebook.com "paid beta reader"'
        assert payload["gl"] == "gb"
        return httpx.Response(200, json={"organic": [
            {"title": "Author needs a beta reader", "link": "https://www.facebook.com/groups/example/posts/123", "snippet": "Looking for paid beta feedback", "date": "Dec 27, 2026"},
            {"title": "Not Facebook", "link": "https://example.com/post", "snippet": "ignore"},
        ]})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    results = SerperSearch("test-key", client=client, gl="gb").search(
        'site:facebook.com "paid beta reader"', "Q02", 12
    )
    assert len(results) == 1
    assert results[0].url.endswith("/123")
    assert results[0].query_id == "Q02"
    assert results[0].search_result_date == "Dec 27, 2026"
    assert results[0].search_query == ""  # The runner stamps executed-query provenance after success.


def test_serper_requires_api_key():
    with pytest.raises(RuntimeError, match="SERPER_API_KEY"):
        SerperSearch("").search("test", "Q", 10)


def test_build_provider_defaults_to_serper():
    cfg = Settings(search_provider="serper", serper_api_key="key", search_country="ca")
    provider = build_search_provider(cfg)
    assert isinstance(provider, SerperSearch)
    assert provider.gl == "ca"


def test_search_provider_can_target_each_market():
    cfg = Settings(search_provider='serper', serper_api_key='key', search_country='us')
    for country in ('us', 'gb', 'ca', 'au'):
        provider = build_search_provider(cfg, country=country)
        assert provider.gl == country


def test_google_cse_passes_search_country_and_date_operators():
    def handler(request):
        assert request.url.host == 'www.googleapis.com'
        assert request.url.params['gl'] == 'au'
        assert request.url.params['q'].endswith('after:2026-11-28 before:2026-12-29')
        return httpx.Response(200, json={'items': [
            {'title': 'Public Facebook result', 'link': 'https://www.facebook.com/post/1', 'snippet': 'Looking for a beta reader'}
        ]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    from leadfinder.search import GoogleCSE
    candidates = GoogleCSE('key', 'cx', client=client, gl='au').search(
        'site:facebook.com beta reader after:2026-11-28 before:2026-12-29', 'Q01', 10
    )
    assert len(candidates) == 1


def test_build_google_cse_provider_uses_requested_country():
    from leadfinder.search import GoogleCSE
    cfg = Settings(
        search_provider='google_cse',
        google_cse_api_key='key',
        google_cse_cx='cx',
        search_country='us',
    )
    provider = build_search_provider(cfg, country='ca')
    assert isinstance(provider, GoogleCSE)
    assert provider.gl == 'ca'


def test_serper_accepts_supported_platform_hosts_and_rejects_lookalikes_and_utility_paths():
    links = [
        'https://www.facebook.com/groups/writers/posts/1',
        'https://www.goodreads.com/topic/show/22',
        'https://www.reddit.com/r/indieauthors/comments/abc/post/',
        'https://www.threads.net/@author/post/xyz',
        'https://author.substack.com/p/manuscript-update',
        'https://www.instagram.com/p/ABC123/',
        'https://reddit.com.evil.test/r/writing/comments/abc/post/',
        'https://medium.com/@author/post',
        'https://www.goodreads.com/search?q=editor',
        'https://www.facebook.com/tag/editing',
        'https://www.threads.net/login/',
    ]

    def handler(request):
        import json
        return httpx.Response(200, json={'organic': [
            {'title': 'result', 'link': link, 'snippet': 'snippet'} for link in links
        ]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    results = SerperSearch('key', client=client).search('author editor', 'D01')
    assert [item.url for item in results] == links[:6]


def test_google_cse_uses_the_same_multi_platform_host_allowlist():
    from leadfinder.search import GoogleCSE

    links = [
        'https://goodreads.com/topic/show/77',
        'https://old.reddit.com/r/writing/comments/abc/post/',
        'https://threads.net/@author/post/1',
        'https://author.substack.com/p/story',
        'https://instagram.com/p/xyz',
        'http://www.facebook.com/author/posts/1',
        'https://www.instagram.com/explore/tags/writing/',
    ]

    def handler(request):
        return httpx.Response(200, json={'items': [
            {'title': 'result', 'link': link, 'snippet': 'snippet'} for link in links
        ]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    results = GoogleCSE('key', 'cx', client=client).search('author editor', 'D02')
    assert [item.url for item in results] == links[:5]
