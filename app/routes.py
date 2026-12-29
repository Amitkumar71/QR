import os
import re
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from io import BytesIO

from PIL import Image
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from app.analytics import get_client_ip, lookup_geo, parse_device
from app.db import (
    DEFAULT_ROUTING,
    DEFAULT_THEME,
    create_page,
    create_user,
    delete_owned_page,
    get_owned_page,
    get_page_analytics,
    get_page_link,
    get_pages_by_user,
    get_public_page,
    get_user_by_email,
    get_user_folders,
    merge_routing,
    merge_theme,
    record_click,
    record_scan,
    update_owned_page,
)
from app.qr_gen import build_qr_pdf_bytes, build_qr_png_bytes, build_qr_svg_bytes
from app.security import (
    get_csrf_token,
    login_required,
    normalize_hex_color,
    normalize_url,
    validate_csrf,
)

bp = Blueprint('main', __name__)
_TIME_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')


def _qr_folder():
    folder = current_app.config.get('UPLOAD_FOLDER') or os.path.join(
        os.path.dirname(__file__), 'static', 'qrcodes'
    )
    os.makedirs(folder, exist_ok=True)
    return folder


def _logo_folder():
    folder = current_app.config.get('LOGO_FOLDER') or os.path.join(
        os.path.dirname(__file__), 'static', 'logos'
    )
    os.makedirs(folder, exist_ok=True)
    return folder


def _remove_file_safe(folder, filename):
    if not filename:
        return
    path = os.path.join(folder, os.path.basename(filename))
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _base_url():
    configured = (current_app.config.get('BASE_URL') or os.environ.get('BASE_URL') or '').strip()
    if configured:
        return configured.rstrip('/')
    return request.url_root.rstrip('/')


def _public_qr_url(qr_id):
    return f"{_base_url()}/p/{qr_id}"


def _logo_path_for_theme(theme):
    logo_name = (theme or {}).get('logo_filename', '')
    if not logo_name:
        return None
    if not (theme or {}).get('embed_logo_in_qr', True):
        return None
    path = os.path.join(_logo_folder(), os.path.basename(logo_name))
    return path if os.path.exists(path) else None


def _write_qr_png(qr_id, theme=None):
    """Render and write the QR PNG to disk using the page's QR color and optional logo."""
    theme = merge_theme(theme)
    png_bytes = build_qr_png_bytes(
        _public_qr_url(qr_id),
        qr_color=theme.get('qr_color', '#000000'),
        logo_path=_logo_path_for_theme(theme),
    )
    path = os.path.join(_qr_folder(), f"{qr_id}.png")
    with open(path, 'wb') as f:
        f.write(png_bytes)
    return path


def _ensure_qr_image(qr_id, theme=None):
    path = os.path.join(_qr_folder(), f"{qr_id}.png")
    if not os.path.exists(path):
        _write_qr_png(qr_id, theme=theme)
    return path


def _parse_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError):
        return None


def _clean_time(val):
    s = (val or '').strip()
    return s if _TIME_RE.match(s) else ''


def _extract_links_from_form():
    """Parse and validate (label, url, start_time, end_time) tuples from form arrays."""
    labels = request.form.getlist('labels[]')
    urls = request.form.getlist('urls[]')
    starts = request.form.getlist('start_times[]')
    ends = request.form.getlist('end_times[]')

    if len(starts) < len(labels):
        starts = starts + [''] * (len(labels) - len(starts))
    if len(ends) < len(labels):
        ends = ends + [''] * (len(labels) - len(ends))

    parsed = []
    for raw_label, raw_url, raw_s, raw_e in zip(labels, urls, starts, ends):
        label = (raw_label or '').strip()
        url_val = (raw_url or '').strip()
        if not label and not url_val:
            continue
        if not label:
            return None, 'Every link must have a title.'
        safe_url = normalize_url(url_val)
        if not safe_url:
            return None, f'Invalid URL for "{label}". Use http:// or https://.'
        parsed.append((label[:80], safe_url, _clean_time(raw_s), _clean_time(raw_e)))
    if not parsed:
        return None, 'Please add at least one link.'
    return parsed, None


def _save_logo(file_storage, existing_filename=''):
    """Validate, resize, and store a brand logo as PNG; returns (filename, error)."""
    if not file_storage or not file_storage.filename:
        return existing_filename, None
    try:
        img = Image.open(BytesIO(file_storage.read()))
        img.verify()
        file_storage.stream.seek(0)
        img = Image.open(BytesIO(file_storage.read())).convert('RGBA')
        img.thumbnail((256, 256))
    except Exception:
        return existing_filename, 'Invalid logo image. Please upload a PNG, JPG, or WebP.'

    new_name = f"{uuid.uuid4()}.png"
    dest = os.path.join(_logo_folder(), new_name)
    img.save(dest, format='PNG', optimize=True)
    _remove_file_safe(_logo_folder(), existing_filename)
    return new_name, None


def _extract_theme_from_form(existing_theme=None):
    base = merge_theme(existing_theme)
    bg_type = request.form.get('bg_type')
    if bg_type not in ('gradient', 'solid'):
        bg_type = base['bg_type']
    btn_style = request.form.get('btn_style')
    if btn_style not in ('rounded', 'pill', 'square', 'outline'):
        btn_style = base['btn_style']

    logo_filename = base.get('logo_filename', '')
    if request.form.get('remove_logo') == '1' and logo_filename:
        _remove_file_safe(_logo_folder(), logo_filename)
        logo_filename = ''

    logo_file = request.files.get('logo')
    logo_filename, logo_err = _save_logo(logo_file, logo_filename)
    if logo_err:
        return None, logo_err

    theme = {
        'bg_type': bg_type,
        'bg_color1': normalize_hex_color(request.form.get('bg_color1'), base['bg_color1']),
        'bg_color2': normalize_hex_color(request.form.get('bg_color2'), base['bg_color2']),
        'text_color': normalize_hex_color(request.form.get('text_color'), base['text_color']),
        'btn_color': normalize_hex_color(request.form.get('btn_color'), base['btn_color']),
        'btn_text_color': normalize_hex_color(request.form.get('btn_text_color'), base['btn_text_color']),
        'btn_style': btn_style,
        'qr_color': normalize_hex_color(request.form.get('qr_color'), base['qr_color']),
        'embed_logo_in_qr': request.form.get('embed_logo_in_qr') == '1',
        'logo_filename': logo_filename,
    }
    return theme, None


def _extract_routing_from_form():
    mode = request.form.get('routing_mode')
    if mode not in ('linktree', 'direct'):
        mode = 'linktree'

    raw_ios = (request.form.get('ios_url') or '').strip()
    raw_android = (request.form.get('android_url') or '').strip()
    ios_url = ''
    android_url = ''

    if raw_ios:
        ios_url = normalize_url(raw_ios)
        if not ios_url:
            return None, 'Invalid iOS redirect URL. Use http:// or https://.'
    if raw_android:
        android_url = normalize_url(raw_android)
        if not android_url:
            return None, 'Invalid Android redirect URL. Use http:// or https://.'

    return {'mode': mode, 'ios_url': ios_url, 'android_url': android_url}, None


def _is_link_active(link, now_hhmm=None):
    """Check if a link is active at now_hhmm (UTC HH:MM). Supports overnight ranges."""
    start = link.get('start_time') or ''
    end = link.get('end_time') or ''
    if not start or not end:
        return True
    if now_hhmm is None:
        now_hhmm = datetime.now(timezone.utc).strftime('%H:%M')
    if start <= end:
        return start <= now_hhmm <= end
    return now_hhmm >= start or now_hhmm <= end


def _require_owned_page(qr_id):
    valid_id = _parse_uuid(qr_id)
    if not valid_id:
        abort(404)
    page = get_owned_page(valid_id, session['user_id'])
    if not page:
        abort(404)
    return page


def _log_scan(page_id):
    """Capture device & geo location and record scan (async in prod, sync in tests)."""
    user_agent = request.headers.get('User-Agent', '')
    client_ip = get_client_ip(request)
    device = parse_device(user_agent)
    data_file = current_app.config['DATA_FILE']

    def _worker():
        country, city = lookup_geo(client_ip)
        record_scan(page_id, device, country, city, data_file=data_file)

    if current_app.config.get('TESTING'):
        _worker()
    else:
        threading.Thread(target=_worker, daemon=True).start()
    return device


@bp.app_context_processor
def inject_globals():
    return {
        'csrf_token': get_csrf_token,
        'current_user_email': session.get('user_email'),
    }


@bp.before_request
def enforce_csrf_on_post():
    if request.method == 'POST':
        validate_csrf()


@bp.after_request
def add_security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    return response


@bp.route('/')
def home():
    if session.get('user_id'):
        return redirect(url_for('main.dashboard'))
    return render_template('index.html')


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if session.get('user_id'):
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''

        if not email or '@' not in email:
            flash('Please enter a valid email address.', 'danger')
            return render_template('register.html'), 400
        if len(password) < 8:
            flash('Password must be at least 8 characters.', 'danger')
            return render_template('register.html'), 400

        user_id = str(uuid.uuid4())
        pw_hash = generate_password_hash(password)
        try:
            create_user(user_id, email, pw_hash)
        except ValueError:
            flash('An account with that email already exists.', 'warning')
            return render_template('register.html'), 409

        session.clear()
        session['user_id'] = user_id
        session['user_email'] = email
        flash('Account created! You can now create your dynamic QR pages.', 'success')
        return redirect(url_for('main.dashboard'))

    return render_template('register.html')


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('user_id'):
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        next_url = request.form.get('next') or ''

        user = get_user_by_email(email)
        if not user or not check_password_hash(user['password_hash'], password):
            flash('Invalid email or password.', 'danger')
            return render_template('login.html', next_url=next_url), 401

        session.clear()
        session['user_id'] = user['id']
        session['user_email'] = email

        if next_url.startswith('/') and not next_url.startswith('//'):
            return redirect(next_url)
        return redirect(url_for('main.dashboard'))

    return render_template('login.html', next_url=request.args.get('next', ''))


@bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('main.home'))


@bp.route('/dashboard')
@login_required
def dashboard():
    selected_folder = (request.args.get('folder') or '').strip()
    pages = get_pages_by_user(session['user_id'], folder=selected_folder or None)
    folders = get_user_folders(session['user_id'])
    return render_template(
        'dashboard.html',
        pages=pages,
        folders=folders,
        selected_folder=selected_folder,
        base_url=_base_url(),
    )


@bp.route('/dashboard/export-zip')
@login_required
def export_zip():
    selected_folder = (request.args.get('folder') or '').strip()
    fmt = request.args.get('format', 'svg').lower()
    if fmt not in ('svg', 'png'):
        fmt = 'svg'

    pages = get_pages_by_user(session['user_id'], folder=selected_folder or None)
    if not pages:
        flash('No QR pages found to export.', 'warning')
        return redirect(url_for('main.dashboard'))

    zip_buf = BytesIO()
    with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in pages:
            page_id, title = p[0], p[1]
            safe_name = re.sub(r'[^a-zA-Z0-9_-]+', '_', title).strip('_') or page_id[:8]
            target_url = _public_qr_url(page_id)
            if fmt == 'svg':
                data_bytes = build_qr_svg_bytes(target_url)
            else:
                owned = get_owned_page(page_id, session['user_id'])
                theme = owned['theme'] if owned else DEFAULT_THEME
                data_bytes = build_qr_png_bytes(
                    target_url,
                    qr_color=theme.get('qr_color', '#000000'),
                    logo_path=_logo_path_for_theme(theme),
                )
            zf.writestr(f"{safe_name}_{page_id[:8]}.{fmt}", data_bytes)

    zip_buf.seek(0)
    return send_file(
        zip_buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f"qr_codes_{fmt}.zip",
    )


@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create_qr():
    if request.method == 'POST':
        title = (request.form.get('title') or '').strip()
        description = (request.form.get('description') or '').strip()
        folder = (request.form.get('folder') or '').strip()
        if not title:
            flash('Please enter a page title.', 'danger')
            return render_template('create_qr.html', theme=DEFAULT_THEME, routing=DEFAULT_ROUTING), 400

        links, err = _extract_links_from_form()
        if err:
            flash(err, 'danger')
            return render_template('create_qr.html', theme=DEFAULT_THEME, routing=DEFAULT_ROUTING), 400

        routing, route_err = _extract_routing_from_form()
        if route_err:
            flash(route_err, 'danger')
            return render_template('create_qr.html', theme=DEFAULT_THEME, routing=DEFAULT_ROUTING), 400

        theme, theme_err = _extract_theme_from_form()
        if theme_err:
            flash(theme_err, 'danger')
            return render_template('create_qr.html', theme=DEFAULT_THEME, routing=DEFAULT_ROUTING), 400

        qr_id = str(uuid.uuid4())
        create_page(
            qr_id,
            session['user_id'],
            title[:100],
            description[:300],
            links,
            theme=theme,
            folder=folder,
            routing=routing,
        )

        _write_qr_png(qr_id, theme=theme)
        flash('Dynamic QR page created!', 'success')
        return redirect(url_for('main.show_qr', qr_id=qr_id))

    return render_template('create_qr.html', theme=DEFAULT_THEME, routing=DEFAULT_ROUTING)


@bp.route('/qr/<qr_id>')
@login_required
def show_qr(qr_id):
    page = _require_owned_page(qr_id)
    _ensure_qr_image(page['id'], theme=page['theme'])
    return render_template(
        'display_qr.html',
        qr_id=page['id'],
        title=page['title'],
        public_url=_public_qr_url(page['id']),
    )


@bp.route('/download/<qr_id>')
@login_required
def download(qr_id):
    page = _require_owned_page(qr_id)
    fmt = (request.args.get('format') or 'png').lower()
    target_url = _public_qr_url(page['id'])
    theme = page['theme']

    if fmt == 'svg':
        svg_bytes = build_qr_svg_bytes(target_url)
        return Response(
            svg_bytes,
            mimetype='image/svg+xml',
            headers={'Content-Disposition': f'attachment; filename="qr_{page["id"]}.svg"'},
        )
    if fmt == 'pdf':
        pdf_bytes = build_qr_pdf_bytes(
            target_url,
            qr_color=theme.get('qr_color', '#000000'),
            logo_path=_logo_path_for_theme(theme),
        )
        return send_file(
            BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=f"qr_{page['id']}.pdf",
        )

    png_bytes = build_qr_png_bytes(
        target_url,
        qr_color=theme.get('qr_color', '#000000'),
        logo_path=_logo_path_for_theme(theme),
    )
    return send_file(
        BytesIO(png_bytes),
        mimetype='image/png',
        as_attachment=True,
        download_name=f"qr_{page['id']}.png",
    )


def _decode_qr_image(img):
    """Decode a QR code from a PIL Image using pyzbar or zxingcpp if available."""
    try:
        from pyzbar.pyzbar import decode as pyzbar_decode
        results = pyzbar_decode(img)
        if results:
            return results[0].data.decode('utf-8', errors='ignore').strip()
        return None
    except Exception as pyzbar_err:
        try:
            import zxingcpp
            results = zxingcpp.read_barcodes(img)
            if results:
                return results[0].text.strip()
            return None
        except ImportError:
            raise pyzbar_err


@bp.route('/upload', methods=['POST'])
@login_required
def upload():
    file = request.files.get('file')
    if not file or file.filename == '':
        flash('Please select a QR code image to upload.', 'warning')
        return redirect(url_for('main.dashboard'))

    try:
        img = Image.open(BytesIO(file.read()))
        scanned_text = _decode_qr_image(img)
    except Exception as exc:
        current_app.logger.warning('QR upload decode failed: %s', exc)
        flash('Could not decode QR image (check server QR decoder dependencies).', 'danger')
        return redirect(url_for('main.dashboard'))

    if not scanned_text:
        flash('No QR code found in the uploaded image.', 'warning')
        return redirect(url_for('main.dashboard'))

    candidate_id = _parse_uuid(scanned_text.rstrip('/').split('/')[-1])
    if not candidate_id:
        flash('This QR code does not belong to this service.', 'danger')
        return redirect(url_for('main.dashboard'))

    if not get_owned_page(candidate_id, session['user_id']):
        flash('QR code not found in your account. You can only edit QR codes you own.', 'danger')
        return redirect(url_for('main.dashboard'))

    return redirect(url_for('main.edit_qr', qr_id=candidate_id))


@bp.route('/qr/<qr_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_qr(qr_id):
    page = _require_owned_page(qr_id)
    page_id = page['id']

    if request.method == 'POST':
        title = (request.form.get('title') or '').strip()
        description = (request.form.get('description') or '').strip()
        folder = (request.form.get('folder') or '').strip()
        if not title:
            flash('Please enter a page title.', 'danger')
            return redirect(url_for('main.edit_qr', qr_id=page_id))

        links, err = _extract_links_from_form()
        if err:
            flash(err, 'danger')
            return redirect(url_for('main.edit_qr', qr_id=page_id))

        routing, route_err = _extract_routing_from_form()
        if route_err:
            flash(route_err, 'danger')
            return redirect(url_for('main.edit_qr', qr_id=page_id))

        theme, theme_err = _extract_theme_from_form(existing_theme=page.get('theme'))
        if theme_err:
            flash(theme_err, 'danger')
            return redirect(url_for('main.edit_qr', qr_id=page_id))

        update_owned_page(
            page_id,
            session['user_id'],
            title[:100],
            description[:300],
            links,
            theme=theme,
            folder=folder,
            routing=routing,
        )
        _write_qr_png(page_id, theme=theme)
        flash('Page updated! Your existing QR code now reflects all changes.', 'success')
        return redirect(url_for('main.edit_qr', qr_id=page_id))

    links = [
        (l['id'], l['label'], l['url'], l.get('start_time', ''), l.get('end_time', ''))
        for l in page.get('links', [])
    ]
    return render_template(
        'edit_qr.html',
        qr_id=page_id,
        title=page['title'],
        description=page.get('description', ''),
        folder=page.get('folder', ''),
        links=links,
        theme=page['theme'],
        routing=page['routing'],
        public_url=_public_qr_url(page_id),
    )


@bp.route('/qr/<qr_id>/analytics')
@login_required
def qr_analytics(qr_id):
    page = _require_owned_page(qr_id)
    analytics = get_page_analytics(page['id'])
    return render_template(
        'analytics.html',
        qr_id=page['id'],
        title=page['title'],
        analytics=analytics,
    )


@bp.route('/qr/<qr_id>/delete', methods=['POST'])
@login_required
def delete_qr(qr_id):
    page = _require_owned_page(qr_id)
    page_id = page['id']
    deleted = delete_owned_page(page_id, session['user_id'])

    _remove_file_safe(_qr_folder(), f"{page_id}.png")
    if deleted:
        logo_name = deleted.get('theme', {}).get('logo_filename', '')
        _remove_file_safe(_logo_folder(), logo_name)

    flash('QR page deleted.', 'info')
    return redirect(url_for('main.dashboard'))


@bp.route('/p/<qr_id>')
@bp.route('/redirect/<qr_id>')
def public_page(qr_id):
    valid_id = _parse_uuid(qr_id)
    if not valid_id:
        abort(404)

    page = get_public_page(valid_id)
    if not page:
        abort(404)

    device = _log_scan(valid_id)

    title, description, raw_links, theme, routing = page
    active_links = [l for l in raw_links if _is_link_active(l)]
    if not active_links:
        active_links = raw_links

    if routing.get('mode') == 'direct':
        target = None
        if device == 'iOS' and routing.get('ios_url'):
            target = routing['ios_url']
        elif device == 'Android' and routing.get('android_url'):
            target = routing['android_url']
        elif active_links:
            target = active_links[0]['url']
            record_click(valid_id, active_links[0]['id'], active_links[0]['label'])
        if target:
            return redirect(target)

    links = [(l['id'], l['label']) for l in active_links]
    return render_template(
        'public_page.html',
        qr_id=valid_id,
        title=title,
        description=description,
        links=links,
        theme=theme,
    )


@bp.route('/c/<qr_id>/<link_id>')
def track_click(qr_id, link_id):
    valid_qr = _parse_uuid(qr_id)
    valid_link = _parse_uuid(link_id)
    if not valid_qr or not valid_link:
        abort(404)

    found = get_page_link(valid_qr, valid_link)
    if not found:
        abort(404)

    label, raw_url = found
    safe_url = normalize_url(raw_url)
    if not safe_url:
        abort(404)

    record_click(valid_qr, valid_link, label)
    return redirect(safe_url)
