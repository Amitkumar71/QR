import ipaddress
import json
import threading
import urllib.request
from collections import OrderedDict

_geo_cache = OrderedDict()
_geo_lock = threading.Lock()
_MAX_GEO_CACHE = 2000


def parse_device(user_agent):
    """Classify User-Agent into Android, iOS, Desktop, or Other."""
    ua = (user_agent or '').lower()
    if not ua:
        return 'Other'
    if 'android' in ua:
        return 'Android'
    if 'iphone' in ua or 'ipad' in ua or 'ipod' in ua:
        return 'iOS'
    if any(tok in ua for tok in ('windows', 'macintosh', 'mac os', 'linux', 'x11', 'cros')):
        return 'Desktop'
    return 'Other'


def get_client_ip(req):
    """Extract visitor IP from proxy headers or remote_addr."""
    forwarded = req.headers.get('X-Forwarded-For', '')
    if forwarded:
        first = forwarded.split(',')[0].strip()
        if first:
            return first
    real_ip = req.headers.get('X-Real-IP', '').strip()
    if real_ip:
        return real_ip
    return req.remote_addr or ''


def _is_private_ip(ip_str):
    try:
        addr = ipaddress.ip_address(ip_str)
        return addr.is_private or addr.is_loopback or addr.is_reserved or addr.is_multicast
    except ValueError:
        return True


def lookup_geo(ip_str):
    """Return (country, city) for an IP with in-memory caching and a 1s timeout."""
    if not ip_str or _is_private_ip(ip_str):
        return 'Local', 'Local'

    with _geo_lock:
        if ip_str in _geo_cache:
            _geo_cache.move_to_end(ip_str)
            return _geo_cache[ip_str]

    country, city = 'Unknown', 'Unknown'
    try:
        url = f'https://ipwho.is/{ip_str}?fields=success,country,city'
        req = urllib.request.Request(url, headers={'User-Agent': 'dynamic-qr/1.0'})
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
        if payload.get('success'):
            country = (payload.get('country') or 'Unknown').strip() or 'Unknown'
            city = (payload.get('city') or 'Unknown').strip() or 'Unknown'
    except Exception:
        pass

    with _geo_lock:
        _geo_cache[ip_str] = (country, city)
        if len(_geo_cache) > _MAX_GEO_CACHE:
            _geo_cache.popitem(last=False)

    return country, city
