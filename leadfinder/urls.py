"""One stable identity per Facebook post."""
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_ID_PARAMS = ('story_fbid', 'fbid', 'v', 'id')
_ALIASES = {'facebook.com', 'm.facebook.com', 'web.facebook.com', 'mbasic.facebook.com'}


def canonical_url(url):
    """Drop tracking parameters but keep the ones that identify the post."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or '').lower()
    if host in _ALIASES:
        host = 'www.facebook.com'
    path = parts.path.rstrip('/')
    keep = []
    if path.lower().endswith(('.php', '/photo', '/watch')):
        keep = sorted((k, v) for k, v in parse_qsl(parts.query) if k in _ID_PARAMS)
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(keep), ''))
