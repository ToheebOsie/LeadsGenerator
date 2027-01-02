"""One stable identity per post."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_ID_PARAMS = ('story_fbid', 'fbid', 'v', 'id')
_ALIASES = {'facebook.com', 'm.facebook.com', 'web.facebook.com', 'mbasic.facebook.com'}


_HOSTS = {
    **{host: 'www.reddit.com' for host in (
        'reddit.com', 'old.reddit.com', 'new.reddit.com', 'np.reddit.com', 'm.reddit.com')},
    'goodreads.com': 'www.goodreads.com',
    'instagram.com': 'www.instagram.com',
    'threads.com': 'www.threads.com',
    'threads.net': 'www.threads.com',
    'www.threads.net': 'www.threads.com',
}


def canonical_url(url):
    """Drop tracking parameters but keep the ones that identify the post."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or '').lower()
    if host in _ALIASES:
        host = 'www.facebook.com'
    host = _HOSTS.get(host, host)
    path = parts.path.rstrip('/')
    if host == 'www.reddit.com':
        # The title slug and comment ID do not identify a different post.
        path = re.sub(r'^(/r/[^/]+/comments/[^/]+).*$', r'\1', path, flags=re.I)
    keep = []
    if path.lower().endswith(('.php', '/photo', '/watch')):
        keep = sorted((k, v) for k, v in parse_qsl(parts.query) if k in _ID_PARAMS)
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(keep), ''))
