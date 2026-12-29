# Dynamic QR Linktree Generator

A secure Flask + PostgreSQL web application that generates **multi-link (Linktree-style) dynamic QR codes**. Create one permanent QR code that opens a custom mobile-friendly link page, and add, edit, reorder, or delete links anytime without changing the QR image.

## Features
- **Multi-Link QR Pages**: Add multiple labeled links under one QR code (`/p/<qr_id>`).
- **Owner-Only Editing**: Email/password accounts (`werkzeug.security` password hashing) ensure only the creator can view, edit, download, or delete their QR pages.
- **Upload-to-Edit**: Upload an existing QR PNG to jump directly to its editor (ownership verified).
- **Security Hardening**: CSRF protection on all POST forms, strict `http://`/`https://` URL validation, `HttpOnly` + `SameSite=Lax` session cookies, 5 MB upload cap, and security response headers.
- **Auto-Initialized PostgreSQL Schema**: Automatically creates `users`, `qr_pages`, and `qr_links` tables on startup.

## Environment Variables
- `DATABASE_URL`: PostgreSQL connection string (required)
- `SECRET_KEY`: Random secret for Flask session signing (recommended in production)
- `BASE_URL`: Public base URL for encoded QR links (e.g. `https://your-app.onrender.com`; falls back to request host if unset)

## Running Locally
```bash
python -m venv venv
# Windows: venv\Scripts\activate
# Linux/MacOS: source venv/bin/activate
pip install -r requirements.txt
python app.py
```
