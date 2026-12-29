import json
import os
import tempfile
import threading
import uuid
from collections import Counter
from datetime import datetime, timezone
from flask import current_app

_lock = threading.RLock()

DEFAULT_THEME = {
    'bg_type': 'gradient',
    'bg_color1': '#1d2671',
    'bg_color2': '#c33764',
    'text_color': '#ffffff',
    'btn_color': '#ffffff',
    'btn_text_color': '#1f2937',
    'btn_style': 'rounded',
    'logo_filename': '',
}


def merge_theme(raw_theme=None):
    merged = dict(DEFAULT_THEME)
    if isinstance(raw_theme, dict):
        for k in DEFAULT_THEME:
            if k in raw_theme and raw_theme[k] is not None:
                merged[k] = raw_theme[k]
    return merged


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _data_file():
    return current_app.config['DATA_FILE']


def _load(path):
    if not os.path.exists(path):
        return {'users': {}, 'pages': {}, 'scans': {}}
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    data.setdefault('users', {})
    data.setdefault('pages', {})
    data.setdefault('scans', {})
    return data


def _save(path, data):
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix='.db_', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def init_db(data_file):
    """Ensure the JSON database file exists and is valid."""
    with _lock:
        if not os.path.exists(data_file):
            _save(data_file, {'users': {}, 'pages': {}, 'scans': {}})


def create_user(user_id, email, password_hash):
    """Create a new user; raises ValueError if email already exists."""
    path = _data_file()
    with _lock:
        data = _load(path)
        if any(u['email'] == email for u in data['users'].values()):
            raise ValueError('Email already exists')
        data['users'][user_id] = {
            'id': user_id,
            'email': email,
            'password_hash': password_hash,
            'created_at': _now_iso(),
        }
        _save(path, data)


def get_user_by_email(email):
    """Return user dict for email, or None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        for user in data['users'].values():
            if user['email'] == email:
                return user
    return None


def create_page(page_id, user_id, title, description, links, theme=None):
    """Create a QR Linktree page with its initial links and theme."""
    path = _data_file()
    now = _now_iso()
    link_items = [
        {'id': str(uuid.uuid4()), 'label': label, 'url': url}
        for label, url in links
    ]
    with _lock:
        data = _load(path)
        data['pages'][page_id] = {
            'id': page_id,
            'user_id': user_id,
            'title': title,
            'description': description,
            'created_at': now,
            'updated_at': now,
            'links': link_items,
            'theme': merge_theme(theme),
        }
        _save(path, data)


def get_pages_by_user(user_id):
    """Return tuples (id, title, description, updated_at, link_count, scan_count)."""
    path = _data_file()
    with _lock:
        data = _load(path)
        pages = [p for p in data['pages'].values() if p['user_id'] == user_id]
        scans = data.get('scans', {})
    pages.sort(key=lambda p: p.get('updated_at', ''), reverse=True)
    return [
        (
            p['id'],
            p['title'],
            p.get('description', ''),
            p.get('updated_at', ''),
            len(p.get('links', [])),
            len(scans.get(p['id'], [])),
        )
        for p in pages
    ]


def get_owned_page(page_id, user_id):
    """Return page dict if it exists and is owned by user_id, else None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if page and page['user_id'] == user_id:
            page_copy = dict(page)
            page_copy['theme'] = merge_theme(page.get('theme'))
            return page_copy
    return None


def update_owned_page(page_id, user_id, title, description, links, theme=None):
    """Update title, description, links, and theme for an owned QR page."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page or page['user_id'] != user_id:
            return False
        page['title'] = title
        page['description'] = description
        page['updated_at'] = _now_iso()
        page['links'] = [
            {'id': str(uuid.uuid4()), 'label': label, 'url': url}
            for label, url in links
        ]
        if theme is not None:
            page['theme'] = merge_theme(theme)
        _save(path, data)
        return True


def delete_owned_page(page_id, user_id):
    """Delete an owned QR page and its scan history; returns deleted page dict or None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page or page['user_id'] != user_id:
            return None
        del data['pages'][page_id]
        data['scans'].pop(page_id, None)
        _save(path, data)
        return page


def get_public_page(page_id):
    """Return (title, description, links_as_tuples, theme) for public viewing, or None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page:
            return None
        links = [(l['id'], l['label'], l['url']) for l in page.get('links', [])]
        theme = merge_theme(page.get('theme'))
        return page['title'], page.get('description', ''), links, theme


def record_scan(page_id, device, country, city, data_file=None):
    """Append a scan event for page_id."""
    path = data_file or _data_file()
    event = {
        'ts': _now_iso(),
        'device': device,
        'country': country,
        'city': city,
    }
    with _lock:
        data = _load(path)
        if page_id not in data['pages']:
            return
        data['scans'].setdefault(page_id, []).append(event)
        _save(path, data)


def get_page_analytics(page_id):
    """Aggregate scan analytics for a page."""
    path = _data_file()
    with _lock:
        data = _load(path)
        events = list(data.get('scans', {}).get(page_id, []))

    device_counts = Counter()
    country_counts = Counter()
    city_counts = Counter()
    daily_counts = Counter()

    for ev in events:
        device_counts[ev.get('device', 'Other')] += 1
        country = ev.get('country', 'Unknown')
        city = ev.get('city', 'Unknown')
        country_counts[country] += 1
        city_label = f"{city}, {country}" if country != 'Local' else 'Local'
        city_counts[city_label] += 1
        day = (ev.get('ts') or '')[:10]
        if day:
            daily_counts[day] += 1

    sorted_days = sorted(daily_counts.items())[-30:]
    return {
        'total_scans': len(events),
        'devices': {
            'Android': device_counts.get('Android', 0),
            'iOS': device_counts.get('iOS', 0),
            'Desktop': device_counts.get('Desktop', 0),
            'Other': device_counts.get('Other', 0),
        },
        'top_countries': country_counts.most_common(10),
        'top_cities': city_counts.most_common(10),
        'daily': sorted_days,
        'recent': list(reversed(events[-20:])),
    }
