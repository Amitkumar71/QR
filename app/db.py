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
    'qr_color': '#000000',
    'embed_logo_in_qr': True,
    'logo_filename': '',
}

DEFAULT_ROUTING = {
    'mode': 'linktree',
    'ios_url': '',
    'android_url': '',
}


def merge_theme(raw_theme=None):
    merged = dict(DEFAULT_THEME)
    if isinstance(raw_theme, dict):
        for k in DEFAULT_THEME:
            if k in raw_theme and raw_theme[k] is not None:
                merged[k] = raw_theme[k]
    return merged


def merge_routing(raw_routing=None):
    merged = dict(DEFAULT_ROUTING)
    if isinstance(raw_routing, dict):
        for k in DEFAULT_ROUTING:
            if k in raw_routing and raw_routing[k] is not None:
                merged[k] = raw_routing[k]
    return merged


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _data_file():
    return current_app.config['DATA_FILE']


def _load(path):
    if not os.path.exists(path):
        return {'users': {}, 'pages': {}, 'scans': {}, 'clicks': {}}
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    data.setdefault('users', {})
    data.setdefault('pages', {})
    data.setdefault('scans', {})
    data.setdefault('clicks', {})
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
            _save(data_file, {'users': {}, 'pages': {}, 'scans': {}, 'clicks': {}})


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


def _build_link_items(links):
    items = []
    for item in links:
        if len(item) == 4:
            label, url, start_time, end_time = item
        else:
            label, url = item[0], item[1]
            start_time, end_time = '', ''
        items.append({
            'id': str(uuid.uuid4()),
            'label': label,
            'url': url,
            'start_time': start_time or '',
            'end_time': end_time or '',
        })
    return items


def create_page(page_id, user_id, title, description, links, theme=None, folder='', routing=None):
    """Create a QR Linktree page with links, theme, folder, and smart routing."""
    path = _data_file()
    now = _now_iso()
    with _lock:
        data = _load(path)
        data['pages'][page_id] = {
            'id': page_id,
            'user_id': user_id,
            'title': title,
            'description': description,
            'folder': (folder or '').strip()[:50],
            'created_at': now,
            'updated_at': now,
            'links': _build_link_items(links),
            'theme': merge_theme(theme),
            'routing': merge_routing(routing),
        }
        _save(path, data)


def get_pages_by_user(user_id, folder=None):
    """Return tuples (id, title, description, updated_at, link_count, scan_count, folder, mode)."""
    path = _data_file()
    with _lock:
        data = _load(path)
        pages = [p for p in data['pages'].values() if p['user_id'] == user_id]
        scans = data.get('scans', {})
    if folder:
        pages = [p for p in pages if (p.get('folder') or '') == folder]
    pages.sort(key=lambda p: p.get('updated_at', ''), reverse=True)
    return [
        (
            p['id'],
            p['title'],
            p.get('description', ''),
            p.get('updated_at', ''),
            len(p.get('links', [])),
            len(scans.get(p['id'], [])),
            p.get('folder', ''),
            merge_routing(p.get('routing')).get('mode', 'linktree'),
        )
        for p in pages
    ]


def get_user_folders(user_id):
    """Return sorted unique non-empty folder names for a user."""
    path = _data_file()
    with _lock:
        data = _load(path)
        folders = {
            p.get('folder', '').strip()
            for p in data['pages'].values()
            if p['user_id'] == user_id and (p.get('folder') or '').strip()
        }
    return sorted(folders)


def get_owned_page(page_id, user_id):
    """Return page dict if it exists and is owned by user_id, else None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if page and page['user_id'] == user_id:
            page_copy = dict(page)
            page_copy['theme'] = merge_theme(page.get('theme'))
            page_copy['routing'] = merge_routing(page.get('routing'))
            page_copy['folder'] = page.get('folder', '')
            return page_copy
    return None


def update_owned_page(page_id, user_id, title, description, links, theme=None, folder='', routing=None):
    """Update title, description, links, theme, folder, and routing for an owned QR page."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page or page['user_id'] != user_id:
            return False
        page['title'] = title
        page['description'] = description
        page['folder'] = (folder or '').strip()[:50]
        page['updated_at'] = _now_iso()
        page['links'] = _build_link_items(links)
        if theme is not None:
            page['theme'] = merge_theme(theme)
        if routing is not None:
            page['routing'] = merge_routing(routing)
        _save(path, data)
        return True


def delete_owned_page(page_id, user_id):
    """Delete an owned QR page, its scan history, and click history."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page or page['user_id'] != user_id:
            return None
        del data['pages'][page_id]
        data['scans'].pop(page_id, None)
        data['clicks'].pop(page_id, None)
        _save(path, data)
        return page


def get_public_page(page_id):
    """Return (title, description, links_list, theme, routing) for public viewing, or None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page:
            return None
        links = [
            {
                'id': l['id'],
                'label': l['label'],
                'url': l['url'],
                'start_time': l.get('start_time', ''),
                'end_time': l.get('end_time', ''),
            }
            for l in page.get('links', [])
        ]
        theme = merge_theme(page.get('theme'))
        routing = merge_routing(page.get('routing'))
        return page['title'], page.get('description', ''), links, theme, routing


def get_page_link(page_id, link_id):
    """Return (label, url) for a specific link on a page, or None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page:
            return None
        for l in page.get('links', []):
            if l['id'] == link_id:
                return l['label'], l['url']
    return None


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


def record_click(page_id, link_id, label, data_file=None):
    """Append a link click event for page_id."""
    path = data_file or _data_file()
    event = {
        'ts': _now_iso(),
        'link_id': link_id,
        'label': label,
    }
    with _lock:
        data = _load(path)
        if page_id not in data['pages']:
            return
        data['clicks'].setdefault(page_id, []).append(event)
        _save(path, data)


def get_page_analytics(page_id):
    """Aggregate scan and link-click analytics for a page."""
    path = _data_file()
    with _lock:
        data = _load(path)
        events = list(data.get('scans', {}).get(page_id, []))
        clicks = list(data.get('clicks', {}).get(page_id, []))

    device_counts = Counter()
    country_counts = Counter()
    city_counts = Counter()
    daily_counts = Counter()
    click_counts = Counter()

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

    for ck in clicks:
        click_counts[ck.get('label', 'Link')] += 1

    sorted_days = sorted(daily_counts.items())[-30:]
    return {
        'total_scans': len(events),
        'total_clicks': len(clicks),
        'devices': {
            'Android': device_counts.get('Android', 0),
            'iOS': device_counts.get('iOS', 0),
            'Desktop': device_counts.get('Desktop', 0),
            'Other': device_counts.get('Other', 0),
        },
        'top_countries': country_counts.most_common(10),
        'top_cities': city_counts.most_common(10),
        'link_clicks': click_counts.most_common(15),
        'daily': sorted_days,
        'recent': list(reversed(events[-20:])),
    }
