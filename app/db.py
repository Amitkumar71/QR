import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from flask import current_app

_lock = threading.RLock()


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _data_file():
    return current_app.config['DATA_FILE']


def _load(path):
    if not os.path.exists(path):
        return {'users': {}, 'pages': {}}
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    data.setdefault('users', {})
    data.setdefault('pages', {})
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
            _save(data_file, {'users': {}, 'pages': {}})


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


def create_page(page_id, user_id, title, description, links):
    """Create a QR Linktree page with its initial links."""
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
        }
        _save(path, data)


def get_pages_by_user(user_id):
    """Return tuples (id, title, description, updated_at, link_count) sorted newest first."""
    path = _data_file()
    with _lock:
        data = _load(path)
        pages = [p for p in data['pages'].values() if p['user_id'] == user_id]
    pages.sort(key=lambda p: p.get('updated_at', ''), reverse=True)
    return [
        (p['id'], p['title'], p.get('description', ''), p.get('updated_at', ''), len(p.get('links', [])))
        for p in pages
    ]


def get_owned_page(page_id, user_id):
    """Return page dict if it exists and is owned by user_id, else None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if page and page['user_id'] == user_id:
            return page
    return None


def update_owned_page(page_id, user_id, title, description, links):
    """Update title, description, and links for an owned QR page."""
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
        _save(path, data)
        return True


def delete_owned_page(page_id, user_id):
    """Delete an owned QR page."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page or page['user_id'] != user_id:
            return False
        del data['pages'][page_id]
        _save(path, data)
        return True


def get_public_page(page_id):
    """Return (title, description, links_as_tuples) for public viewing, or None."""
    path = _data_file()
    with _lock:
        data = _load(path)
        page = data['pages'].get(page_id)
        if not page:
            return None
        links = [(l['id'], l['label'], l['url']) for l in page.get('links', [])]
        return page['title'], page.get('description', ''), links
