"""Search-provider adapters. Search discovers candidates; it never verifies a post."""
from urllib.parse import urlparse

import httpx

from .models import SearchCandidate

SERPER_ENDPOINT = 'https://google.serper.dev/search'
GOOGLE_CSE_ENDPOINT = 'https://www.googleapis.com/customsearch/v1'

SUPPORTED_HOSTS = (
    'facebook.com',
    'goodreads.com',
    'reddit.com',
    'threads.com',
    'threads.net',
    'substack.com',
    'instagram.com',
)

# Search pages, profile utilities and tag aggregations are not individual posts.
_EXCLUDED_PATH_SEGMENTS = {
    'login', 'log-in', 'signup', 'sign-up', 'register', 'search',
    'tag', 'tags', 'hashtag', 'hashtags',
}


def _search_result_date(item):
    """Return only a date explicitly supplied as a provider result field."""
    value = item.get('date')
    return str(value).strip() if value is not None and str(value).strip() else None


def _supported_post_url(url: str) -> bool:
    """Accept HTTPS URLs on supported platform hosts, excluding utility paths."""
    try:
        parsed = urlparse(str(url or '').strip())
        host = (parsed.hostname or '').lower().rstrip('.')
    except ValueError:
        return False
    if parsed.scheme.lower() != 'https' or not host:
        return False
    if not any(host == domain or host.endswith('.' + domain) for domain in SUPPORTED_HOSTS):
        return False
    segments = [part.lower() for part in (parsed.path or '').split('/') if part]
    if not segments or any(part in _EXCLUDED_PATH_SEGMENTS for part in segments):
        return False
    return True


class SerperSearch:
    def __init__(self, api_key, client=None, gl='us', hl='en'):
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=30, follow_redirects=True)
        self.gl = gl
        self.hl = hl

    def search(self, query, query_id, num=10):
        if not self.api_key:
            raise RuntimeError('SERPER_API_KEY is not configured')
        response = self.client.post(
            SERPER_ENDPOINT,
            headers={'X-API-KEY': self.api_key, 'Content-Type': 'application/json'},
            json={'q': query, 'gl': self.gl, 'hl': self.hl, 'num': min(max(num, 1), 100)},
        )
        response.raise_for_status()
        candidates = []
        for item in response.json().get('organic', []):
            url = item.get('link', '')
            if _supported_post_url(url):
                candidates.append(SearchCandidate(
                    url=url,
                    title=item.get('title', ''),
                    snippet=item.get('snippet', ''),
                    query_id=query_id,
                    source_country=self.gl,
                    search_result_date=_search_result_date(item),
                ))
        return candidates


class GoogleCSE:
    def __init__(self, api_key, cx, client=None, gl='us'):
        self.api_key = api_key
        self.cx = cx
        self.client = client or httpx.Client(timeout=20, follow_redirects=True)
        self.gl = gl

    def search(self, query, query_id, num=10):
        if not self.api_key or not self.cx:
            raise RuntimeError('Google CSE credentials are not configured')
        response = self.client.get(
            GOOGLE_CSE_ENDPOINT,
            headers={'X-goog-api-key': self.api_key},
            params={
                'cx': self.cx,
                'q': query,
                'gl': self.gl,
                'num': min(max(num, 1), 10),
            },
        )
        response.raise_for_status()
        candidates = []
        for item in response.json().get('items', []):
            url = item.get('link', '')
            if _supported_post_url(url):
                candidates.append(SearchCandidate(
                    url=url,
                    title=item.get('title', ''),
                    snippet=item.get('snippet', ''),
                    query_id=query_id,
                    source_country=self.gl,
                    search_result_date=_search_result_date(item),
                ))
        return candidates


def build_search_provider(settings, client=None, country=None):
    provider = settings.search_provider.lower()
    if provider == 'serper':
        return SerperSearch(
            settings.serper_api_key,
            client,
            country or settings.search_country,
            settings.search_language,
        )
    if provider == 'google_cse':
        return GoogleCSE(
            settings.google_cse_api_key,
            settings.google_cse_cx,
            client,
            country or settings.search_country,
        )
    raise ValueError(f'Unsupported SEARCH_PROVIDER: {settings.search_provider}')
