import hmac
import re
import secrets
from functools import wraps
from urllib.parse import urlparse
from flask import session, redirect, url_for, flash, request, abort

_HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


def get_csrf_token():
    """Return the current session's CSRF token, creating one if needed."""
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_urlsafe(32)
    return session['_csrf_token']


def validate_csrf():
    """Abort with 403 if the submitted CSRF token does not match the session token."""
    session_token = session.get('_csrf_token')
    form_token = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
    if not session_token or not form_token or not hmac.compare_digest(session_token, form_token):
        abort(403)


def login_required(view):
    """Require an authenticated user in session."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get('user_id'):
            flash('Please log in to manage your QR pages.', 'warning')
            return redirect(url_for('main.login', next=request.path))
        return view(*args, **kwargs)
    return wrapped


def is_safe_url(raw_url):
    """Allow only http/https URLs with a valid host to prevent javascript:/data: XSS."""
    if not raw_url:
        return False
    parsed = urlparse(raw_url.strip())
    return parsed.scheme in ('http', 'https') and bool(parsed.netloc)


def normalize_url(raw_url):
    """Strip whitespace and validate URL; returns normalized URL or None."""
    if not raw_url:
        return None
    cleaned = raw_url.strip()
    if is_safe_url(cleaned):
        return cleaned
    return None


def normalize_hex_color(raw_color, default):
    """Return a validated #RRGGBB color string, or default if invalid."""
    val = (raw_color or '').strip()
    return val.lower() if _HEX_COLOR_RE.match(val) else default
