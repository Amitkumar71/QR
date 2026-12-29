import os
from io import BytesIO

import qrcode
import qrcode.image.svg
from PIL import Image


def build_qr_png_bytes(target_url, qr_color='#000000', logo_path=None):
    """Generate a high-error-correction QR PNG with optional centered brand logo."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=12,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color=qr_color, back_color='#ffffff').convert('RGBA')

    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert('RGBA')
            qr_w, qr_h = img.size
            max_logo = int(qr_w * 0.22)
            logo.thumbnail((max_logo, max_logo), Image.Resampling.LANCZOS)

            pad = 8
            bg_w, bg_h = logo.size[0] + pad * 2, logo.size[1] + pad * 2
            badge = Image.new('RGBA', (bg_w, bg_h), (255, 255, 255, 255))
            badge.paste(logo, (pad, pad), logo)

            pos = ((qr_w - bg_w) // 2, (qr_h - bg_h) // 2)
            img.paste(badge, pos, badge)
        except Exception:
            pass

    buf = BytesIO()
    img.convert('RGB').save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def build_qr_svg_bytes(target_url):
    """Generate a crisp vector SVG QR code."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = BytesIO()
    img.save(buf)
    return buf.getvalue()


def build_qr_pdf_bytes(target_url, qr_color='#000000', logo_path=None):
    """Generate a print-ready 300 DPI PDF of the QR code."""
    png_bytes = build_qr_png_bytes(target_url, qr_color=qr_color, logo_path=logo_path)
    img = Image.open(BytesIO(png_bytes)).convert('RGB')
    buf = BytesIO()
    img.save(buf, format='PDF', resolution=300.0)
    return buf.getvalue()
