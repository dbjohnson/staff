"""Local executive cockpit web dashboard for the Staff workspace. Python 3.9+."""
import argparse
import base64
from contextlib import closing
import csv
from datetime import date, datetime, timezone
import errno
import fnmatch
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / 'web'
DEFAULT_EXTRA_ALLOW_DIR = Path('/home/bryan/loomen/paratress')
TZ = ZoneInfo('America/Detroit')
LOOPBACK_V4 = ipaddress.ip_network('127.0.0.0/8')
LOOPBACK_V6 = ipaddress.ip_network('::1/128')
TAILSCALE_CGNAT = ipaddress.ip_network('100.64.0.0/10')

ACTIVE_STATUSES = ('decision', 'open', 'waiting')
CLOSED_STATUSES = ('done', 'dropped')
ALL_STATUSES = ACTIVE_STATUSES + CLOSED_STATUSES

KEY_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,79}')
MAX_POST_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_IMAGE_BYTES = 10 * 1024 * 1024
MAX_UPLOAD_POST_BYTES = 15 * 1024 * 1024
MAX_CHAT_ATTACHMENTS = 6
MAX_CHAT_CHARS = 16000
MAX_FILE_PREVIEW_BYTES = 5 * 1024 * 1024
MAX_RAW_FILE_BYTES = 50 * 1024 * 1024
MAX_CSV_PREVIEW_ROWS = 200

ALLOWED_FILE_EXTENSIONS = {
    '.pdf': 'application/pdf',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.svg': 'image/svg+xml',
    '.md': 'text/markdown; charset=utf-8',
    '.csv': 'text/csv; charset=utf-8',
    '.txt': 'text/plain; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.py': 'text/x-python; charset=utf-8',
    '.css': 'text/plain; charset=utf-8',
    '.js': 'text/plain; charset=utf-8',
    '.ts': 'text/plain; charset=utf-8',
    '.tsx': 'text/plain; charset=utf-8',
    '.jsx': 'text/plain; charset=utf-8',
    '.sh': 'text/plain; charset=utf-8',
    '.toml': 'text/plain; charset=utf-8',
    '.sql': 'text/plain; charset=utf-8',
    '.log': 'text/plain; charset=utf-8',
    '.yml': 'text/yaml; charset=utf-8',
    '.yaml': 'text/yaml; charset=utf-8',
}

IMAGE_EXTENSIONS = frozenset(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg'))
UPLOAD_EXTENSIONS = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
}
SENSITIVE_GLOBS = (
    '*.sqlite*',
    '*.db*',
    '*.pem',
    '*.key',
    '*secret*',
    '*credential*',
    '*token*',
)

CSP_HEADER = (
    "default-src 'none'; "
    "style-src 'self'; "
    "script-src 'self'; "
    "img-src 'self'; "
    "frame-src 'self'; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">\n'
    '  <rect x="2" y="2" width="60" height="60" rx="15" fill="#16324f" stroke="#2f6699" stroke-width="2.5"/>\n'
    '  <polygon points="32,11 38.2,24.2 52.8,26.1 42.1,36.2 44.8,50.7 32,43.6 19.2,50.7 21.9,36.2 11.2,26.1 25.8,24.2" fill="#f6c945"/>\n'
    '</svg>\n'
).encode('utf-8')

FAVICON_UNREAD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">\n'
    '  <rect x="2" y="2" width="60" height="60" rx="15" fill="#16324f" stroke="#2f6699" stroke-width="2.5"/>\n'
    '  <polygon points="32,11 38.2,24.2 52.8,26.1 42.1,36.2 44.8,50.7 32,43.6 19.2,50.7 21.9,36.2 11.2,26.1 25.8,24.2" fill="#f6c945"/>\n'
    '  <circle cx="50" cy="14" r="11" fill="#ef4444" stroke="#ffffff" stroke-width="3"/>\n'
    '</svg>\n'
).encode('utf-8')


def _point_in_polygon(px, py, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > py) != (y2 > py):
            x_int = (x2 - x1) * (py - y1) / (y2 - y1) + x1
            if px < x_int:
                inside = not inside
    return inside


def _build_favicon_png(size=32, unread=False):
    star = [
        (32.0, 11.0), (38.2, 24.2), (52.8, 26.1), (42.1, 36.2), (44.8, 50.7),
        (32.0, 43.6), (19.2, 50.7), (21.9, 36.2), (11.2, 26.1), (25.8, 24.2),
    ]
    scale = 64.0 / size
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            r_acc = g_acc = b_acc = a_acc = 0
            for sy in (0.25, 0.75):
                for sx in (0.25, 0.75):
                    px = (x + sx) * scale
                    py = (y + sy) * scale
                    if unread:
                        bdist = math.hypot(px - 50.0, py - 14.0)
                        if bdist <= 10.5:
                            r, g, b, a = 239, 68, 68, 255
                            r_acc += r
                            g_acc += g
                            b_acc += b
                            a_acc += a
                            continue
                        if bdist <= 13.5:
                            r, g, b, a = 255, 255, 255, 255
                            r_acc += r
                            g_acc += g
                            b_acc += b
                            a_acc += a
                            continue
                    dx = max(0.0, abs(px - 32.0) - 15.0)
                    dy = max(0.0, abs(py - 32.0) - 15.0)
                    dist = math.hypot(dx, dy)
                    if dist > 15.0:
                        continue
                    if _point_in_polygon(px, py, star):
                        r, g, b, a = 246, 201, 69, 255
                    elif dist > 13.0:
                        r, g, b, a = 47, 102, 153, 255
                    else:
                        r, g, b, a = 22, 50, 79, 255
                    r_acc += r
                    g_acc += g
                    b_acc += b
                    a_acc += a
            rows.extend((r_acc // 4, g_acc // 4, b_acc // 4, a_acc // 4))

    def chunk(tag, data):
        return (
            struct.pack('>I', len(data))
            + tag
            + data
            + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


FAVICON_PNG = _build_favicon_png(32, unread=False)
FAVICON_UNREAD_PNG = _build_favicon_png(32, unread=True)
FAVICON_ICO = (
    struct.pack('<HHH', 0, 1, 1)
    + struct.pack('<BBBBHHII', 32, 32, 0, 0, 1, 32, len(FAVICON_PNG), 22)
    + FAVICON_PNG
)

_APPLE_TOUCH_ICON_PNG = None


def _build_apple_touch_icon_png(size=180):
    """Build a crisp, full-bleed opaque 180x180 PNG for iOS Home Screen (no transparent corners)."""
    cx, cy = 32.0, 33.2
    r_out, r_in = 20.5, 8.6
    star = []
    for i in range(10):
        angle = -math.pi / 2.0 + i * (math.pi / 5.0)
        rad = r_out if i % 2 == 0 else r_in
        star.append((cx + rad * math.cos(angle), cy + rad * math.sin(angle)))
    shadow_star = [(px, py + 1.6) for (px, py) in star]

    scale = 64.0 / size
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        t_y = y / float(max(1, size - 1))
        # Deep navy vertical gradient (#1d3b62 -> #0c1d33)
        base_r = 29.0 * (1.0 - t_y) + 12.0 * t_y
        base_g = 59.0 * (1.0 - t_y) + 29.0 * t_y
        base_b = 98.0 * (1.0 - t_y) + 51.0 * t_y
        for x in range(size):
            r_acc = g_acc = b_acc = 0.0
            for sy in (0.25, 0.75):
                for sx in (0.25, 0.75):
                    px = (x + sx) * scale
                    py = (y + sy) * scale
                    # Soft radial lift behind emblem
                    d_center = math.hypot(px - 32.0, py - 30.0)
                    glow = max(0.0, 1.0 - d_center / 34.0)
                    glow *= glow
                    bg_r = min(255.0, base_r + 18.0 * glow)
                    bg_g = min(255.0, base_g + 28.0 * glow)
                    bg_b = min(255.0, base_b + 40.0 * glow)
                    if _point_in_polygon(px, py, star):
                        # Warm metallic gold gradient (#ffe27a -> #e6ae22)
                        st = max(0.0, min(1.0, (py - (cy - r_out)) / (2.0 * r_out)))
                        r = 255.0 * (1.0 - st) + 230.0 * st
                        g = 226.0 * (1.0 - st) + 174.0 * st
                        b = 122.0 * (1.0 - st) + 34.0 * st
                    elif _point_in_polygon(px, py, shadow_star):
                        r = bg_r * 0.55
                        g = bg_g * 0.55
                        b = bg_b * 0.55
                    else:
                        r, g, b = bg_r, bg_g, bg_b
                    r_acc += r
                    g_acc += g
                    b_acc += b
            rows.extend((int(r_acc * 0.25), int(g_acc * 0.25), int(b_acc * 0.25)))

    def chunk(tag, data):
        return (
            struct.pack('>I', len(data))
            + tag
            + data
            + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    # Color type 2 = truecolor RGB (100% opaque, ideal for iOS Home Screen)
    ihdr = struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


def get_apple_touch_icon_png():
    global _APPLE_TOUCH_ICON_PNG
    if _APPLE_TOUCH_ICON_PNG is None:
        _APPLE_TOUCH_ICON_PNG = _build_apple_touch_icon_png(180)
    return _APPLE_TOUCH_ICON_PNG

ICONS = {
    'today': '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/>',
    'commitments': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m9 12 2 2 4-4"/>',
    'calendar': '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    'notes': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
    'team': '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    'chat': '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    'plus-task': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 8v8M8 12h8"/>',
    'file-plus': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M12 18v-6M9 15h6"/>',
    'file-text': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h6"/>',
    'check': '<path d="M20 6 9 17l-5-5"/>',
    'edit': '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    'eye': '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
    'trash': '<path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m3 0v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6h14Z"/><path d="M10 11v6M14 11v6"/>',
    'refresh': '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>',
    'video': '<rect x="2" y="6" width="14" height="12" rx="2"/><path d="m22 8-6 4 6 4V8Z"/>',
    'external': '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    'image': '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
    'send': '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
    'close': '<path d="M18 6 6 18M6 6l12 12"/>',
    'bell': '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'users-sm': '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/>',
    'phone': '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.58 2.81.7A2 2 0 0 1 22 16.92Z"/>',
    'key': '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m21 2-9.6 9.6M15.5 7.5 19 11"/>',
    'expand': '<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>',
    'collapse': '<polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/>',
    'ticket': '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/><path d="M13 5v2m0 10v2m0-8v2"/>',
    'snowflake': '<path d="M12 2v20M2 12h20M4.93 4.93l14.14 14.14M19.07 4.93 4.93 19.07"/><path d="m9 4 3 3 3-3M9 20l3-3 3 3M4 9l3 3-3 3M20 9l-3 3 3 3"/>',
}


def icon_svg(name, size=15, cls=''):
    body = ICONS.get(name, '')
    extra = f' {cls}' if cls else ''
    return (
        f'<svg class="icon{extra}" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{body}</svg>'
    )

SECURITY_HEADERS = (
    ('Content-Security-Policy', CSP_HEADER),
    ('X-Content-Type-Options', 'nosniff'),
    ('Cache-Control', 'no-store'),
    ('Referrer-Policy', 'no-referrer'),
    ('X-Frame-Options', 'DENY'),
)

INLINE_TOKEN_RE = re.compile(r'`([^`]+)`|\[([^\]]+)\]\(([^)\n]+)\)')
HEADING_RE = re.compile(r'^(#{1,6})\s+(.*)$')
LIST_ITEM_RE = re.compile(r'^([ \t]*)(?:([-*+])|(\d+)\.)\s+(.*)$')
HR_RE = re.compile(r'^(?:---+|\*\*\*+|___+)\s*$')
FENCE_RE = re.compile(r'^(`{3,}|~{3,})')
SCHEME_RE = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*:')
TABLE_SEP_CELL_RE = re.compile(r'^:?-{1,}:?$')
ABS_FILE_REF_RE = re.compile(r'^(/[^\s<>"#]+?)(?::(\d+(?:-\d+)?)|#L\d+(?:-L?\d+)?)?$')
ATTACHED_IMG_LINE_RE = re.compile(r'^\[Attached image "([^"\n]+)" is saved at:\s*([^\]]+)\]\s*$')
ATTACHED_IMG_HINT_RE = re.compile(r'^\(Inspect the attached image file(?:s)? with your file-reading tool\.\)\s*$')


def _load_web_asset(filename):
    path = WEB_DIR / filename
    return path.read_text(encoding='utf-8')


STYLESHEET = _load_web_asset('style.css')
APP_JS = _load_web_asset('app.js')
HOLIDAY_CSS = _load_web_asset('holiday.css')
HOLIDAY_JS = _load_web_asset('holiday.js')


class UnsafePathError(Exception):
    """Raised when a symlinked or out-of-bounds state path is encountered."""


class ConflictError(Exception):
    """Raised when a write conflicts with existing state."""


class NotFoundError(Exception):
    """Raised when a requested resource does not exist."""


class T3UnavailableError(Exception):
    """Raised when the local T3 CLI is unavailable or fails."""


class CalendarSyncError(Exception):
    """Raised when calendar sync fails or returns invalid data."""


class NtfyError(Exception):
    """Raised when sending an ntfy.sh push notification fails."""


DEFAULT_NTFY_SERVER = 'https://ntfy.sh'
NTFY_TOPIC_RE = re.compile(r'^[A-Za-z0-9._-]{1,128}$')
NTFY_ROLE_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,39}$')


def _is_local_or_tailscale_host(hostname):
    if not hostname:
        return False
    low = hostname.lower()
    if low == 'localhost':
        return True
    try:
        ip = ipaddress.ip_address(low)
    except ValueError:
        return False
    return ip in LOOPBACK_V4 or ip in LOOPBACK_V6 or ip in TAILSCALE_CGNAT


def validate_ntfy_server_url(raw_url):
    if not raw_url:
        return DEFAULT_NTFY_SERVER
    if not isinstance(raw_url, str):
        raise ValueError('Server URL must be a string.')
    cleaned = raw_url.strip().rstrip('/')
    if not cleaned:
        return DEFAULT_NTFY_SERVER
    if any(ch.isspace() or ch in '<>"\'\x00' for ch in cleaned):
        raise ValueError('Invalid ntfy server URL.')
    parsed = urllib.parse.urlsplit(cleaned)
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.hostname
    ):
        raise ValueError('Invalid ntfy server URL.')
    if parsed.scheme == 'https':
        return cleaned
    if parsed.scheme == 'http' and _is_local_or_tailscale_host(parsed.hostname):
        return cleaned
    raise ValueError('ntfy server URL must use https:// (or local/Tailscale http://).')


def validate_ntfy_topic(raw_topic, required=False):
    if raw_topic is None:
        raw_topic = ''
    if not isinstance(raw_topic, str):
        raise ValueError('Topic must be a string.')
    cleaned = raw_topic.strip()
    if not cleaned:
        if required:
            raise ValueError('Enter an ntfy.sh topic name before enabling notifications.')
        return ''
    if not NTFY_TOPIC_RE.fullmatch(cleaned):
        raise ValueError('Topic may contain only letters, numbers, hyphens, underscores, and dots (1-128 chars).')
    return cleaned


def _validate_optional_dashboard_url(raw_url):
    if not raw_url:
        return ''
    if not isinstance(raw_url, str):
        raise ValueError('Dashboard URL must be a string.')
    cleaned = raw_url.strip()
    if not cleaned:
        return ''
    url = _safe_http_url(cleaned)
    if not url:
        raise ValueError('Dashboard URL must start with http:// or https://.')
    return url


def load_ntfy_config(root, include_secret=False):
    default_cfg = {
        'enabled': False,
        'server_url': DEFAULT_NTFY_SERVER,
        'topic': '',
        'has_token': False,
        'dashboard_url': '',
        'notify_replies': True,
        'notify_meetings': True,
        'roles': ['chief'],
    }
    if include_secret:
        default_cfg['token'] = ''
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return default_cfg
    path = staff_dir / 'ntfy.json'
    if path.is_symlink():
        raise UnsafePathError('Refusing symlinked ntfy.json.')
    if not path.exists():
        return default_cfg
    if not path.is_file():
        raise UnsafePathError('Expected ntfy.json to be a regular file.')
    if path.resolve(strict=True).parent != staff_dir.resolve(strict=True):
        raise UnsafePathError('Refusing ntfy.json outside .staff directory.')
    try:
        raw_text, _ = read_text_nofollow(path)
        parsed = json.loads(raw_text)
    except (OSError, ValueError):
        return default_cfg
    if not isinstance(parsed, dict):
        return default_cfg

    token = str(parsed.get('token') or '').strip()
    roles_raw = parsed.get('roles')
    if isinstance(roles_raw, list):
        roles = [str(r).strip() for r in roles_raw if isinstance(r, str) and NTFY_ROLE_RE.fullmatch(r.strip())]
    else:
        roles = ['chief']
    if not roles:
        roles = ['chief']

    try:
        server_url = validate_ntfy_server_url(parsed.get('server_url') or DEFAULT_NTFY_SERVER)
    except ValueError:
        server_url = DEFAULT_NTFY_SERVER
    try:
        topic = validate_ntfy_topic(parsed.get('topic') or '', required=False)
    except ValueError:
        topic = ''
    try:
        dashboard_url = _validate_optional_dashboard_url(parsed.get('dashboard_url') or '')
    except ValueError:
        dashboard_url = ''

    cfg = {
        'enabled': bool(parsed.get('enabled', False)) and bool(topic),
        'server_url': server_url,
        'topic': topic,
        'has_token': bool(token),
        'dashboard_url': dashboard_url,
        'notify_replies': bool(parsed.get('notify_replies', True)),
        'notify_meetings': bool(parsed.get('notify_meetings', True)),
        'roles': roles,
    }
    if include_secret:
        cfg['token'] = token
    return cfg


def save_ntfy_config(root, payload):
    if not isinstance(payload, dict):
        raise ValueError('Expected JSON object.')
    existing = load_ntfy_config(root, include_secret=True)
    enabled = bool(payload.get('enabled', existing['enabled']))
    server_url = validate_ntfy_server_url(
        payload.get('server_url') if 'server_url' in payload else existing['server_url']
    )
    topic = validate_ntfy_topic(
        payload.get('topic') if 'topic' in payload else existing['topic'],
        required=enabled,
    )
    dashboard_url = _validate_optional_dashboard_url(
        payload.get('dashboard_url') if 'dashboard_url' in payload else existing['dashboard_url']
    )
    notify_replies = bool(
        payload.get('notify_replies') if 'notify_replies' in payload else existing['notify_replies']
    )
    notify_meetings = bool(
        payload.get('notify_meetings') if 'notify_meetings' in payload else existing['notify_meetings']
    )

    if payload.get('clear_token'):
        token = ''
    elif 'token' in payload and isinstance(payload.get('token'), str) and payload['token'].strip():
        raw_tok = payload['token'].strip()
        if any(ch in raw_tok for ch in ('\r', '\n', '\x00')):
            raise ValueError('Invalid token.')
        token = raw_tok
    else:
        token = existing.get('token', '')

    roles_raw = payload.get('roles') if 'roles' in payload else existing['roles']
    if isinstance(roles_raw, str):
        roles_raw = [x.strip() for x in roles_raw.split(',') if x.strip()]
    if isinstance(roles_raw, list):
        roles = [str(r).strip() for r in roles_raw if isinstance(r, str) and NTFY_ROLE_RE.fullmatch(r.strip())]
    else:
        roles = ['chief']
    if not roles:
        roles = ['chief']

    stored = {
        'enabled': enabled,
        'server_url': server_url,
        'topic': topic,
        'token': token,
        'dashboard_url': dashboard_url,
        'notify_replies': notify_replies,
        'notify_meetings': notify_meetings,
        'roles': roles,
    }
    staff_dir = ensure_staff_dir(root)
    atomic_write_text(
        staff_dir,
        'ntfy.json',
        json.dumps(stored, ensure_ascii=False, indent=2) + '\n',
        must_exist=False,
    )
    public = load_ntfy_config(root, include_secret=False)
    public['ok'] = True
    return public


def _plain_preview_text(markdown_text, max_len=240):
    if not markdown_text:
        return ''
    text = re.sub(r'\[([^\]]+)\]\([^)\n]+\)', r'\1', markdown_text)
    text = re.sub(r'[*_`#>]+', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) > max_len:
        return text[:max_len - 1].rstrip() + '...'
    return text


def default_ntfy_sender(server_url, topic, title, message, priority=3, tags=None, click=None, actions=None, token=''):
    """Publish a JSON push notification to an ntfy.sh server using stdlib urllib."""
    payload = {
        'topic': topic,
        'title': _clean_single_line(title, 120) or 'Staff dashboard',
        'message': str(message or '').strip()[:1000] or 'Update from Staff dashboard.',
        'priority': max(1, min(5, int(priority))),
    }
    if tags:
        payload['tags'] = [str(t).strip() for t in tags if str(t).strip()][:6]
    safe_click = _safe_http_url(click or '')
    if safe_click:
        payload['click'] = safe_click
    if actions:
        clean_actions = []
        for act in actions[:3]:
            if not isinstance(act, dict):
                continue
            url = _safe_http_url(act.get('url') or '')
            label = _clean_single_line(act.get('label') or '', 40)
            if url and label:
                clean_actions.append({'action': 'view', 'label': label, 'url': url})
        if clean_actions:
            payload['actions'] = clean_actions

    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = {
        'Content-Type': 'application/json; charset=utf-8',
        'User-Agent': 'staff-dashboard/1.0',
    }
    if token:
        headers['Authorization'] = f'Bearer {token}'
    req = urllib.request.Request(server_url, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read(1024)
            return {'ok': True, 'status': getattr(resp, 'status', 200)}
    except urllib.error.HTTPError as exc:
        raise NtfyError(f'ntfy server returned HTTP {exc.code}.')
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise NtfyError(f'Could not reach ntfy server: {exc}')


def send_ntfy_test(root, payload, sender, default_dashboard_url=''):
    cfg = load_ntfy_config(root, include_secret=True)
    server_url = validate_ntfy_server_url(
        payload.get('server_url') if isinstance(payload, dict) and 'server_url' in payload else cfg['server_url']
    )
    topic = validate_ntfy_topic(
        payload.get('topic') if isinstance(payload, dict) and 'topic' in payload else cfg['topic'],
        required=True,
    )
    token = cfg.get('token', '')
    if isinstance(payload, dict):
        if payload.get('clear_token'):
            token = ''
        elif isinstance(payload.get('token'), str) and payload['token'].strip():
            raw_tok = payload['token'].strip()
            if any(ch in raw_tok for ch in ('\r', '\n', '\x00')):
                raise ValueError('Invalid token.')
            token = raw_tok
    dash_url = _validate_optional_dashboard_url(
        payload.get('dashboard_url') if isinstance(payload, dict) and 'dashboard_url' in payload else cfg['dashboard_url']
    ) or default_dashboard_url
    sender(
        server_url=server_url,
        topic=topic,
        title='Staff dashboard test',
        message='ntfy.sh push notifications are connected.',
        priority=3,
        tags=['white_check_mark'],
        click=dash_url or None,
        actions=None,
        token=token,
    )
    return {'ok': True, 'message': f'Test notification sent to {topic}.'}


def _assistant_turn_meta_py(messages):
    asst_count = 0
    last_asst = None
    for m in messages or ():
        if m.get('role') == 'assistant':
            asst_count += 1
            last_asst = m
    if last_asst is None:
        return '', '', ''
    text = str(last_asst.get('text') or '')
    ts = str(last_asst.get('timestamp_iso') or last_asst.get('timestamp') or '')
    run_id = last_asst.get('runId')
    if run_id is not None and str(run_id) != '':
        return f'run:{run_id}', text, ts
    if ts:
        return f'ts:{ts}:{text[:64]}', text, ts
    return f'idx:{asst_count}:{text[:80]}', text, ts


def _assistant_turn_key_py(messages):
    key, text, _ts = _assistant_turn_meta_py(messages)
    return key, text


def _build_role_snapshot(role, data):
    status_low = str(data.get('status') or '').lower()
    running = bool(
        data.get('activeRunId')
        or status_low in ('running', 'queued', 'in_progress', 'streaming')
    )
    waiting = bool(data.get('waitingForInput', False))
    cur_key, _cur_text, cur_ts = _assistant_turn_meta_py(data.get('messages') or ())
    return {
        'role': role,
        'title': data.get('title') or role,
        'status': data.get('status') or 'unknown',
        'running': running,
        'waitingForInput': waiting,
        'last_assistant_key': cur_key,
        'last_assistant_at': cur_ts or str(data.get('updatedAt') or ''),
        'updated_monotonic': time.monotonic(),
    }


def fetch_chat_summary(root, t3_runner, monitor=None, cache_ttl=25.0):
    """Return lightweight unread/activity summaries for all bound staff threads."""
    directory = load_directory_and_jobs(root)
    bound_rows = [row for row in (directory.get('directory') or ()) if row.get('thread')]
    bound_rows.sort(key=lambda r: (0 if r.get('role') == 'chief' else (1 if r.get('role') == 'briefings' else 2), r.get('role') or ''))
    now_mono = time.monotonic()
    roles_out = {}
    for row in bound_rows:
        role = row.get('role') or ''
        if not role:
            continue
        snap = monitor.get_role_snapshot(role) if monitor is not None else None
        if snap is not None and (now_mono - float(snap.get('updated_monotonic', 0.0))) <= float(cache_ttl):
            roles_out[role] = {k: v for k, v in snap.items() if k != 'updated_monotonic'}
            continue
        try:
            data = fetch_chat_thread(root, role, 5, t3_runner, allow_dirs=None)
            built = _build_role_snapshot(role, data)
            if monitor is not None:
                monitor.record_thread_snapshot(role, data)
            roles_out[role] = {k: v for k, v in built.items() if k != 'updated_monotonic'}
        except (NotFoundError, T3UnavailableError, UnsafePathError, ValueError):
            if snap is not None:
                roles_out[role] = {k: v for k, v in snap.items() if k != 'updated_monotonic'}
            else:
                roles_out[role] = {
                    'role': role,
                    'title': row.get('title') or role,
                    'status': 'unavailable',
                    'running': False,
                    'waitingForInput': False,
                    'last_assistant_key': '',
                    'last_assistant_at': '',
                }
    return {'roles': roles_out}


class NtfyMonitor:
    """Background watcher that dispatches ntfy.sh alerts for replies and 1-min meeting starts."""

    def __init__(self, root, t3_runner, ntfy_sender, default_dashboard_url=''):
        self.root = Path(root)
        self.t3_runner = t3_runner
        self.ntfy_sender = ntfy_sender
        self.default_dashboard_url = default_dashboard_url
        self._sent_meetings = set()
        self._last_asst = {}
        self._last_waiting = {}
        self._presence_lock = threading.Lock()
        self._active_chat_until = {}
        self._role_snapshots = {}
        self._stop_event = threading.Event()
        self._thread = None

    def record_thread_snapshot(self, role, data):
        if not role or not isinstance(data, dict):
            return
        snap = _build_role_snapshot(role, data)
        with self._presence_lock:
            self._role_snapshots[role] = snap

    def get_role_snapshot(self, role):
        with self._presence_lock:
            snap = self._role_snapshots.get(role)
            return dict(snap) if snap is not None else None

    def mark_chat_active(self, role, is_active, ttl_seconds=12.0):
        if not role:
            return
        with self._presence_lock:
            if is_active:
                self._active_chat_until[role] = time.monotonic() + float(ttl_seconds)
            else:
                self._active_chat_until.pop(role, None)

    def is_chat_active(self, role):
        with self._presence_lock:
            return self._active_chat_until.get(role, 0.0) > time.monotonic()

    def poll_once(self, now=None):
        sent = []
        try:
            cfg = load_ntfy_config(self.root, include_secret=True)
        except UnsafePathError:
            return sent
        if not cfg.get('enabled') or not cfg.get('topic'):
            return sent

        now_dt = (now or datetime.now(TZ)).astimezone(TZ)
        dash_url = cfg.get('dashboard_url') or self.default_dashboard_url
        server_url = cfg['server_url']
        topic = cfg['topic']
        token = cfg.get('token', '')

        if cfg.get('notify_meetings'):
            try:
                cal = load_calendar(self.root)
            except UnsafePathError:
                cal = {'events': []}
            for ev in cal.get('events') or ():
                if ev.get('all_day') or not ev.get('start'):
                    continue
                start_raw = ev['start']
                iso_s = start_raw[:-1] + '+00:00' if start_raw.endswith('Z') else start_raw
                try:
                    dt_s = datetime.fromisoformat(iso_s)
                    if dt_s.tzinfo is None:
                        dt_s = dt_s.replace(tzinfo=TZ)
                    dt_s = dt_s.astimezone(TZ)
                except ValueError:
                    continue
                secs_until = (dt_s - now_dt).total_seconds()
                if -15 <= secs_until <= 75:
                    mkey = f'{ev.get("event_id") or ev.get("title")}@{start_raw}'
                    if mkey in self._sent_meetings:
                        continue
                    bits = []
                    if ev.get('time_label'):
                        bits.append(ev['time_label'])
                    if ev.get('meeting_code'):
                        bits.append(f'ID {ev["meeting_code"]}')
                    if ev.get('passcode'):
                        bits.append(f'Passcode {ev["passcode"]}')
                    if ev.get('dial_in'):
                        bits.append(f'Dial-in {ev["dial_in"]}')
                    body = ' · '.join(bits) if bits else 'Starting in 1 minute.'
                    vurl = ev.get('video_url') or ''
                    vlabel = ev.get('video_label') or 'Join call'
                    actions = [{'label': vlabel, 'url': vurl}] if vurl else None
                    try:
                        self.ntfy_sender(
                            server_url=server_url,
                            topic=topic,
                            title=f'Meeting in 1 min: {ev.get("title") or "Meeting"}',
                            message=body,
                            priority=4,
                            tags=['calendar', 'bell'],
                            click=vurl or dash_url or None,
                            actions=actions,
                            token=token,
                        )
                        self._sent_meetings.add(mkey)
                        sent.append(('meeting', mkey))
                    except NtfyError:
                        pass

        if cfg.get('notify_replies'):
            for role in cfg.get('roles') or ('chief',):
                try:
                    data = fetch_chat_thread(self.root, role, 10, self.t3_runner, allow_dirs=None)
                except (NotFoundError, T3UnavailableError, UnsafePathError, ValueError):
                    continue
                self.record_thread_snapshot(role, data)
                status_low = str(data.get('status') or '').lower()
                running = bool(
                    data.get('activeRunId')
                    or status_low in ('running', 'queued', 'in_progress', 'streaming')
                )
                waiting = bool(data.get('waitingForInput', False))
                cur_key, cur_text = _assistant_turn_key_py(data.get('messages') or ())
                title = data.get('title') or role

                if role not in self._last_asst:
                    self._last_asst[role] = cur_key
                    self._last_waiting[role] = waiting
                    continue

                prev_key = self._last_asst[role]
                prev_waiting = self._last_waiting.get(role, False)
                viewer_active = self.is_chat_active(role)

                if waiting and not prev_waiting:
                    if not viewer_active:
                        try:
                            self.ntfy_sender(
                                server_url=server_url,
                                topic=topic,
                                title=f'{title} needs your input',
                                message=_plain_preview_text(cur_text) or 'A staff thread is waiting for your input.',
                                priority=4,
                                tags=['warning'],
                                click=dash_url or None,
                                actions=None,
                                token=token,
                            )
                            sent.append(('waiting', role))
                        except NtfyError:
                            pass
                elif (not running) and cur_key and cur_key != prev_key:
                    if not viewer_active:
                        try:
                            self.ntfy_sender(
                                server_url=server_url,
                                topic=topic,
                                title=title,
                                message=_plain_preview_text(cur_text) or 'New reply waiting in Staff dashboard.',
                                priority=3,
                                tags=['speech_balloon'],
                                click=dash_url or None,
                                actions=None,
                                token=token,
                            )
                            sent.append(('reply', role))
                        except NtfyError:
                            pass

                if not running or waiting:
                    self._last_asst[role] = cur_key
                self._last_waiting[role] = waiting

        return sent

    def start(self, interval_seconds=15):
        if self._thread is not None:
            return
        self._stop_event.clear()

        def _loop():
            while not self._stop_event.is_set():
                try:
                    self.poll_once()
                except Exception:
                    pass
                self._stop_event.wait(interval_seconds)

        self._thread = threading.Thread(target=_loop, name='staff-ntfy-monitor', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None


def default_allow_dirs(workspace_root):
    dirs = [Path(workspace_root).resolve()]
    if DEFAULT_EXTRA_ALLOW_DIR.is_dir():
        extra = DEFAULT_EXTRA_ALLOW_DIR.resolve()
        if extra not in dirs:
            dirs.append(extra)
    return dirs


def validate_host(host):
    """Permit only localhost, loopback (127.0.0.0/8, ::1), or Tailscale CGNAT (100.64.0.0/10)."""
    if not isinstance(host, str) or not host.strip():
        raise ValueError('Bind host must be a non-empty IP address or localhost.')
    cleaned = host.strip()
    if cleaned.lower() == 'localhost':
        return '127.0.0.1'
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        raise ValueError(
            f'Refusing unsafe bind host {host!r}. '
            'Only localhost, 127.0.0.0/8, ::1, or Tailscale 100.64.0.0/10 are allowed.'
        )
    if isinstance(ip, ipaddress.IPv4Address):
        if ip in LOOPBACK_V4 or ip in TAILSCALE_CGNAT:
            return str(ip)
    elif isinstance(ip, ipaddress.IPv6Address):
        if ip in LOOPBACK_V6 and ip.scope_id is None:
            return str(ip)
    raise ValueError(
        f'Refusing unsafe bind host {host!r}. '
        'Only localhost, 127.0.0.0/8, ::1, or Tailscale 100.64.0.0/10 are allowed.'
    )


def e(value):
    return html.escape('' if value is None else str(value), quote=True)


def url_seg(value):
    return urllib.parse.quote(str(value), safe='')


def format_time_12h(dt):
    return dt.strftime('%I:%M %p').lstrip('0')


def format_datetime_12h(dt):
    return f'{dt.strftime("%Y-%m-%d")} {format_time_12h(dt)} {dt.strftime("%Z")}'


def format_timestamp(value):
    if not value:
        return '-'
    text = str(value).strip()
    iso = text[:-1] + '+00:00' if text.endswith('Z') else text
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return text
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone(TZ)
    return format_datetime_12h(local_dt)


def date_flag(iso_date, today_iso):
    if not iso_date:
        return None
    if iso_date < today_iso:
        return 'overdue'
    if iso_date == today_iso:
        return 'today'
    return None


def is_bryan_owner(owner):
    text = (owner or '').strip().casefold()
    return text in ('bryan', 'me') or text.startswith('bryan ')


def group_commitments(items, today_iso):
    needs_bryan = []
    waiting_external = []
    closed = []
    decisions_count = 0
    open_count = 0
    waiting_count = 0
    overdue_or_today = 0

    for raw in items:
        item = dict(raw)
        st = item.get('status') or ''
        bryan = is_bryan_owner(item.get('owner'))
        item['is_bryan'] = bryan
        if st in CLOSED_STATUSES:
            item['due_flag'] = None
            item['review_flag'] = None
            item['delegated'] = False
            closed.append(item)
            continue

        d_flag = date_flag(item.get('due'), today_iso)
        r_flag = date_flag(item.get('review_on'), today_iso)
        item['due_flag'] = d_flag
        item['review_flag'] = r_flag
        if d_flag or r_flag:
            overdue_or_today += 1

        if st == 'decision':
            decisions_count += 1
        elif st == 'open':
            open_count += 1
        elif st == 'waiting':
            waiting_count += 1

        if st == 'decision' or (st in ('open', 'waiting') and bryan) or (st not in ACTIVE_STATUSES and bryan):
            item['delegated'] = False
            needs_bryan.append(item)
        else:
            item['delegated'] = (st == 'open')
            waiting_external.append(item)

    return {
        'needs_bryan': needs_bryan,
        'waiting_external': waiting_external,
        'closed': closed,
        'counts': {
            'needs_bryan': len(needs_bryan),
            'waiting_external': len(waiting_external),
            'closed': len(closed),
            'overdue_or_today': overdue_or_today,
            'decisions': decisions_count,
            'open': open_count,
            'waiting': waiting_count,
        },
    }


def check_staff_dir(root):
    staff_dir = root / '.staff'
    if staff_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked .staff directory.')
    if not staff_dir.exists():
        return None
    if not staff_dir.is_dir():
        raise UnsafePathError('Expected .staff to be a directory.')
    return staff_dir


def ensure_staff_dir(root):
    staff_dir = root / '.staff'
    if staff_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked .staff directory.')
    if not staff_dir.exists():
        staff_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(staff_dir, 0o700)
    if staff_dir.is_symlink() or not staff_dir.is_dir():
        raise UnsafePathError('Refusing unsafe .staff directory.')
    return staff_dir


def check_notes_dir(root):
    mem_dir = root / 'memory'
    if mem_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked memory directory.')
    if not mem_dir.exists():
        return None
    if not mem_dir.is_dir():
        raise UnsafePathError('Expected memory to be a directory.')
    private_dir = mem_dir / 'private'
    if private_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked memory/private directory.')
    if not private_dir.exists():
        return None
    if not private_dir.is_dir():
        raise UnsafePathError('Expected memory/private to be a directory.')
    return private_dir


def check_meetings_dir(root):
    private_dir = check_notes_dir(root)
    if private_dir is None:
        return None
    meetings_dir = private_dir / 'meetings'
    if meetings_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked memory/private/meetings directory.')
    if not meetings_dir.exists():
        return None
    if not meetings_dir.is_dir():
        raise UnsafePathError('Expected memory/private/meetings to be a directory.')
    return meetings_dir


def ensure_meetings_dir(root):
    mem_dir = root / 'memory'
    if mem_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked memory directory.')
    if not mem_dir.exists():
        mem_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(mem_dir, 0o700)
    if mem_dir.is_symlink() or not mem_dir.is_dir():
        raise UnsafePathError('Refusing unsafe memory directory.')

    private_dir = mem_dir / 'private'
    if private_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked memory/private directory.')
    if not private_dir.exists():
        private_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(private_dir, 0o700)
    if private_dir.is_symlink() or not private_dir.is_dir():
        raise UnsafePathError('Refusing unsafe memory/private directory.')

    meetings_dir = private_dir / 'meetings'
    if meetings_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked memory/private/meetings directory.')
    if not meetings_dir.exists():
        meetings_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(meetings_dir, 0o700)
    if meetings_dir.is_symlink() or not meetings_dir.is_dir():
        raise UnsafePathError('Refusing unsafe memory/private/meetings directory.')
    return meetings_dir


def check_db_symlinks(path):
    if path.is_symlink():
        raise UnsafePathError(f'Refusing symlinked database file: {path.name}.')
    for suffix in ('-wal', '-shm', '-journal'):
        if path.with_name(path.name + suffix).is_symlink():
            raise UnsafePathError(
                f'Refusing symlinked database companion file: {path.name}{suffix}.'
            )


def open_readonly_db(path):
    """Open an existing SQLite file strictly read-only without creating files."""
    check_db_symlinks(path)
    if not path.exists():
        return None
    if not path.is_file():
        raise UnsafePathError(f'Expected regular database file: {path.name}.')
    parent_resolved = path.parent.resolve(strict=True)
    path_resolved = path.resolve(strict=True)
    if path_resolved.parent != parent_resolved:
        raise UnsafePathError(f'Refusing database outside state directory: {path.name}.')
    uri = path_resolved.as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON')
    except BaseException:
        conn.close()
        raise
    return conn


def open_writable_staff_db(root):
    """Open .staff/staff.sqlite3 for serialized writes with 0o700/0o600 and symlink checks."""
    staff_dir = ensure_staff_dir(root)
    db_path = staff_dir / 'staff.sqlite3'
    check_db_symlinks(db_path)
    if not db_path.exists():
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0)
        try:
            fd = os.open(str(db_path), flags, 0o600)
            os.close(fd)
            os.chmod(db_path, 0o600)
        except FileExistsError:
            pass
    check_db_symlinks(db_path)
    if not db_path.is_file():
        raise UnsafePathError('Expected regular database file: staff.sqlite3.')
    parent_resolved = staff_dir.resolve(strict=True)
    path_resolved = db_path.resolve(strict=True)
    if path_resolved.parent != parent_resolved:
        raise UnsafePathError('Refusing database outside state directory: staff.sqlite3.')
    conn = sqlite3.connect(str(path_resolved), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE IF NOT EXISTS items (
        key TEXT PRIMARY KEY, action TEXT NOT NULL, owner TEXT NOT NULL,
        status TEXT NOT NULL, due TEXT, review_on TEXT, source TEXT NOT NULL,
        updated TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY, key TEXT NOT NULL, reason TEXT NOT NULL,
        snapshot TEXT NOT NULL)''')
    return conn


def table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def read_bytes_nofollow(path, max_bytes=None):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafePathError(f'Refusing symlinked file: {path.name}.')
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafePathError(f'Refusing non-regular file: {path.name}.')
        if max_bytes is not None and st.st_size > max_bytes:
            raise OverflowError(f'File exceeds maximum allowed size ({max_bytes} bytes).')
        with os.fdopen(fd, 'rb') as fh:
            fd = -1
            if max_bytes is not None:
                data = fh.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise OverflowError(f'File exceeds maximum allowed size ({max_bytes} bytes).')
            else:
                data = fh.read()
    finally:
        if fd != -1:
            os.close(fd)
    return data, st


def read_text_nofollow(path):
    data, st = read_bytes_nofollow(path)
    return data.decode('utf-8', errors='replace'), st


def atomic_write_bytes(directory, filename, data, must_exist=False):
    """Write raw bytes via a 0o600 temp file and os.replace, refusing symlinks."""
    if directory.is_symlink() or not directory.is_dir():
        raise UnsafePathError(f'Refusing unsafe directory: {directory.name}.')
    target = directory / filename
    if target.is_symlink():
        raise UnsafePathError(f'Refusing symlinked file: {filename}.')
    if must_exist and not target.exists():
        raise NotFoundError(f'File does not exist: {filename}.')
    if target.exists():
        if not target.is_file():
            raise UnsafePathError(f'Expected regular file: {filename}.')
        if target.resolve(strict=True).parent != directory.resolve(strict=True):
            raise UnsafePathError(f'Refusing path outside directory: {filename}.')
    tmp_name = f'.tmp-{secrets.token_hex(8)}'
    tmp_path = directory / tmp_name
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(str(tmp_path), flags, 0o600)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fd = -1
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        if target.is_symlink():
            raise UnsafePathError(f'Refusing symlinked file: {filename}.')
        os.replace(str(tmp_path), str(target))
    except BaseException:
        if fd != -1:
            os.close(fd)
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return target.stat()


def atomic_write_text(directory, filename, content, must_exist=False):
    """Write UTF-8 content via a 0o600 temp file and os.replace, refusing symlinks."""
    return atomic_write_bytes(directory, filename, content.encode('utf-8'), must_exist=must_exist)


def check_uploads_dir(root):
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return None
    uploads_dir = staff_dir / 'uploads'
    if uploads_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked .staff/uploads directory.')
    if not uploads_dir.exists():
        return None
    if not uploads_dir.is_dir():
        raise UnsafePathError('Expected .staff/uploads to be a directory.')
    return uploads_dir


def ensure_uploads_dir(root):
    staff_dir = ensure_staff_dir(root)
    uploads_dir = staff_dir / 'uploads'
    if uploads_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked .staff/uploads directory.')
    if not uploads_dir.exists():
        uploads_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(uploads_dir, 0o700)
    if uploads_dir.is_symlink() or not uploads_dir.is_dir():
        raise UnsafePathError('Refusing unsafe .staff/uploads directory.')
    return uploads_dir


def is_valid_upload_basename(name):
    if (
        not isinstance(name, str)
        or not name
        or name.startswith('.')
        or '/' in name
        or '\\' in name
        or '\x00' in name
        or name in ('.', '..')
        or Path(name).name != name
    ):
        return False
    ext = Path(name).suffix.lower()
    return ext in UPLOAD_EXTENSIONS and name != ext


def resolve_upload_path(root, raw_name):
    if not raw_name or '/' in raw_name or '\\' in raw_name:
        raise ValueError('Invalid upload filename.')
    name = urllib.parse.unquote(raw_name)
    if not is_valid_upload_basename(name):
        raise ValueError('Upload filename must be a plain image filename.')
    uploads_dir = check_uploads_dir(root)
    if uploads_dir is None:
        return None
    candidate = uploads_dir / name
    if candidate.is_symlink():
        raise UnsafePathError(f'Refusing symlinked upload: {name}.')
    if not candidate.exists():
        return None
    if not candidate.is_file():
        raise UnsafePathError(f'Refusing non-regular upload: {name}.')
    if candidate.resolve(strict=True).parent != uploads_dir.resolve(strict=True):
        raise UnsafePathError(f'Refusing upload outside .staff/uploads: {name}.')
    return candidate


def _detect_image_type(data):
    if not data or len(data) < 12:
        return None
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png', '.png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg', '.jpg'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif', '.gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp', '.webp'
    return None


def save_chat_upload(root, payload):
    raw_b64 = payload.get('data_base64')
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        raise ValueError('Missing image data.')
    b64_str = raw_b64.strip()
    if b64_str.startswith('data:'):
        comma = b64_str.find(',')
        if comma == -1:
            raise ValueError('Invalid data URL.')
        b64_str = b64_str[comma + 1:]
    try:
        raw_bytes = base64.b64decode(b64_str, validate=True)
    except (ValueError, TypeError):
        raise ValueError('Invalid base64 image payload.')
    if not raw_bytes:
        raise ValueError('Image is empty.')
    if len(raw_bytes) > MAX_UPLOAD_IMAGE_BYTES:
        raise OverflowError('Image exceeds 10 MB limit.')

    detected = _detect_image_type(raw_bytes)
    if detected is None:
        raise ValueError('Unsupported image format. Drop a PNG, JPEG, WebP, or GIF image.')
    mime, ext = detected

    raw_orig = payload.get('filename')
    orig_clean = _clean_single_line(raw_orig or f'screenshot{ext}', 80) if isinstance(raw_orig, str) else f'screenshot{ext}'
    orig_clean = orig_clean.replace('"', '').replace('/', '-').replace('\\', '-').strip() or f'screenshot{ext}'
    stem = Path(orig_clean).stem
    slug = re.sub(r'[^a-z0-9]+', '-', stem.lower()).strip('-')[:36] or 'screenshot'
    stamp = datetime.now(TZ).strftime('%Y%m%d-%H%M%S')
    filename = f'{stamp}-{secrets.token_hex(4)}-{slug}{ext}'

    uploads_dir = ensure_uploads_dir(root)
    st = atomic_write_bytes(uploads_dir, filename, raw_bytes, must_exist=False)
    saved_path = (uploads_dir / filename).resolve(strict=True)
    return {
        'ok': True,
        'name': filename,
        'original_name': orig_clean,
        'path': str(saved_path),
        'url': '/api/upload/' + url_seg(filename),
        'mime': mime,
        'size': st.st_size,
    }


def is_valid_note_basename(name):
    return (
        bool(name)
        and not name.startswith('.')
        and '/' not in name
        and '\\' not in name
        and '\x00' not in name
        and name not in ('.', '..')
        and Path(name).name == name
        and name.endswith('.md')
        and name != '.md'
    )


def validate_route_segment(raw_value, label):
    """Reject empty segments, slashes, backslashes, null bytes, and dot-segments."""
    if not raw_value or '/' in raw_value or '\\' in raw_value:
        raise ValueError(f'Invalid {label}.')
    value = urllib.parse.unquote(raw_value)
    if not value or '/' in value or '\\' in value or '\x00' in value or value in ('.', '..'):
        raise ValueError(f'Invalid {label}.')
    return value


def resolve_note_path(root, raw_name):
    """Strictly validate a basename .md note directly inside memory/private/."""
    if not raw_name or '/' in raw_name or '\\' in raw_name:
        raise ValueError('Invalid note name.')
    name = urllib.parse.unquote(raw_name)
    if not is_valid_note_basename(name):
        raise ValueError('Note name must be a plain .md filename.')
    private_dir = check_notes_dir(root)
    if private_dir is None:
        return None
    candidate = private_dir / name
    if candidate.is_symlink():
        raise UnsafePathError(f'Refusing symlinked note: {name}.')
    if not candidate.exists():
        return None
    if not candidate.is_file():
        raise UnsafePathError(f'Refusing non-regular note path: {name}.')
    base_resolved = private_dir.resolve(strict=True)
    cand_resolved = candidate.resolve(strict=True)
    if cand_resolved.parent != base_resolved:
        raise UnsafePathError(f'Refusing note outside memory/private: {name}.')
    return candidate


def resolve_meeting_path(root, raw_name):
    """Strictly validate a basename .md note directly inside memory/private/meetings/."""
    if not raw_name or '/' in raw_name or '\\' in raw_name:
        raise ValueError('Invalid meeting note name.')
    name = urllib.parse.unquote(raw_name)
    if not is_valid_note_basename(name):
        raise ValueError('Meeting note name must be a plain .md filename.')
    meetings_dir = check_meetings_dir(root)
    if meetings_dir is None:
        return None
    candidate = meetings_dir / name
    if candidate.is_symlink():
        raise UnsafePathError(f'Refusing symlinked meeting note: {name}.')
    if not candidate.exists():
        return None
    if not candidate.is_file():
        raise UnsafePathError(f'Refusing non-regular meeting note path: {name}.')
    base_resolved = meetings_dir.resolve(strict=True)
    cand_resolved = candidate.resolve(strict=True)
    if cand_resolved.parent != base_resolved:
        raise UnsafePathError(f'Refusing meeting note outside memory/private/meetings: {name}.')
    return candidate


def _find_allow_base(path_obj, allow_roots):
    for base in allow_roots:
        if path_obj.is_relative_to(base):
            return base
    return None


def _check_relative_parts_safe(rel_parts):
    if not rel_parts:
        raise UnsafePathError('Expected a file path inside allowed directories.')
    for part in rel_parts:
        if part.startswith('.'):
            raise UnsafePathError('Refusing hidden or dot-prefixed path.')
        lowered = part.lower()
        for pat in SENSITIVE_GLOBS:
            if fnmatch.fnmatch(lowered, pat):
                raise UnsafePathError('Refusing sensitive file path.')


def validate_allowed_file(raw_path, allow_dirs):
    """Strictly validate a file path inside allow_dirs without leaking hidden or secret paths."""
    if not isinstance(raw_path, str) or not raw_path.strip() or '\x00' in raw_path or '\\' in raw_path:
        raise ValueError('File path must be a valid absolute path.')
    cleaned = raw_path.strip()
    p = Path(cleaned)
    if not p.is_absolute():
        raise ValueError('File path must be absolute.')

    allow_roots = [Path(d).resolve() for d in (allow_dirs or ()) if Path(d).exists() and Path(d).is_dir()]
    if not allow_roots:
        raise UnsafePathError('No allowed directories configured.')

    norm = Path(os.path.normpath(cleaned))
    pre_base = _find_allow_base(norm, allow_roots)
    if pre_base is None:
        raise UnsafePathError('Path is outside allowed directories.')
    _check_relative_parts_safe(norm.relative_to(pre_base).parts)
    if norm.suffix.lower() not in ALLOWED_FILE_EXTENSIONS:
        raise UnsafePathError('File extension is not permitted.')

    if not p.exists() and not p.is_symlink():
        raise NotFoundError('File not found.')
    try:
        resolved = p.resolve(strict=True)
    except OSError:
        raise UnsafePathError('Refusing broken or inaccessible symlink.')

    post_base = _find_allow_base(resolved, allow_roots)
    if post_base is None:
        raise UnsafePathError('Symlink escapes allowed directories.')
    _check_relative_parts_safe(resolved.relative_to(post_base).parts)
    if resolved.suffix.lower() not in ALLOWED_FILE_EXTENSIONS:
        raise UnsafePathError('Resolved file extension is not permitted.')
    if not resolved.is_file():
        raise UnsafePathError('Expected a regular file.')
    return resolved


def load_file_preview(raw_path, root, allow_dirs):
    resolved = validate_allowed_file(raw_path, allow_dirs)
    ext = resolved.suffix.lower()
    content_type = ALLOWED_FILE_EXTENSIONS[ext]
    raw_url = '/file?path=' + urllib.parse.quote(str(resolved), safe='')
    st = resolved.stat()
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    base_payload = {
        'path': str(resolved),
        'name': resolved.name,
        'ext': ext,
        'size': st.st_size,
        'modified': format_datetime_12h(mtime),
        'content_type': content_type,
        'raw_url': raw_url,
    }

    if ext == '.pdf':
        base_payload['kind'] = 'pdf'
        return base_payload
    if ext in IMAGE_EXTENSIONS:
        base_payload['kind'] = 'image'
        return base_payload

    raw_bytes, _ = read_bytes_nofollow(resolved, max_bytes=MAX_FILE_PREVIEW_BYTES)
    text = raw_bytes.decode('utf-8', errors='replace')
    if ext == '.md':
        base_payload['kind'] = 'markdown'
        base_payload['rendered_html'] = render_markdown(text, root=root, allow_dirs=allow_dirs)
        base_payload['text'] = text
        return base_payload
    if ext == '.csv':
        reader = csv.reader(io.StringIO(text))
        headers = []
        rows = []
        total_rows = 0
        for idx, row in enumerate(reader):
            if idx == 0:
                headers = row
            else:
                total_rows += 1
                if len(rows) < MAX_CSV_PREVIEW_ROWS:
                    rows.append(row)
        base_payload['kind'] = 'csv'
        base_payload['headers'] = headers
        base_payload['rows'] = rows
        base_payload['total_rows'] = total_rows
        base_payload['truncated'] = total_rows > MAX_CSV_PREVIEW_ROWS
        return base_payload

    base_payload['kind'] = 'text'
    base_payload['text'] = text
    return base_payload


def _safe_disposition_filename(name):
    cleaned = re.sub(r'[^A-Za-z0-9._ -]', '_', name or 'file')
    cleaned = cleaned.strip().replace('"', '_')
    return cleaned or 'file'


def _decode_yaml_scalar(raw):
    val = raw.strip()
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        try:
            decoded = json.loads(val)
            if isinstance(decoded, str):
                return decoded
        except ValueError:
            return val[1:-1]
    if len(val) >= 2 and val.startswith("'") and val.endswith("'"):
        return val[1:-1].replace("''", "'")
    return val


def parse_frontmatter(text):
    """Parse minimal YAML frontmatter from a Markdown meeting note."""
    norm = text.replace('\r\n', '\n').replace('\r', '\n')
    if not norm.startswith('---\n'):
        return {}, norm
    end_idx = norm.find('\n---\n', 4)
    if end_idx == -1:
        if norm.endswith('\n---'):
            end_idx = len(norm) - 4
            body = ''
        else:
            return {}, norm
    else:
        body = norm[end_idx + 5:]
    header_block = norm[4:end_idx]
    meta = {}
    current_list_key = None
    for line in header_block.split('\n'):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if current_list_key is not None and line.startswith((' ', '\t')) and stripped.startswith('- '):
            meta[current_list_key].append(_decode_yaml_scalar(stripped[2:]))
            continue
        current_list_key = None
        if ':' not in line:
            continue
        k, v = line.split(':', 1)
        key = k.strip()
        val = v.strip()
        if not val:
            meta[key] = []
            current_list_key = key
        elif val.startswith('[') and val.endswith(']'):
            inner = val[1:-1].strip()
            if not inner:
                meta[key] = []
            else:
                meta[key] = [_decode_yaml_scalar(part) for part in inner.split(',') if part.strip()]
        elif val.lower() in ('true', 'false'):
            meta[key] = (val.lower() == 'true')
        else:
            meta[key] = _decode_yaml_scalar(val)
    return meta, body


def _sanitize_single_line(value):
    return re.sub(r'[\r\n\u0085\u2028\u2029]+', ' ', str(value or '')).strip()


def _yaml_quote(value):
    return json.dumps(_sanitize_single_line(value), ensure_ascii=False)


def build_meeting_template(meta):
    title = _sanitize_single_line(meta.get('title') or 'Meeting') or 'Meeting'
    attendees = meta.get('attendees') or []
    lines = [
        '---',
        f'date: {_yaml_quote(meta.get("date") or "")}',
        f'start: {_yaml_quote(meta.get("start") or "")}',
        f'calendar_id: {_yaml_quote(meta.get("calendar_id") or "primary")}',
        f'event_id: {_yaml_quote(meta.get("event_id") or "")}',
        f'title: {_yaml_quote(title)}',
    ]
    if attendees:
        lines.append('attendees:')
        for person in attendees:
            lines.append(f'  - {_yaml_quote(person)}')
    else:
        lines.append('attendees: []')
    lines.append(f'status: {_yaml_quote(meta.get("status") or "draft")}')
    lines.append(f'reconciled: {"true" if meta.get("reconciled") else "false"}')
    lines.append('---')
    lines.append('')
    return '\n'.join(lines)


def slugify_meeting_title(title):
    slug = re.sub(r'[^a-z0-9]+', '-', (title or '').lower()).strip('-')
    return (slug[:50].strip('-') or 'meeting')


def list_meeting_notes(root):
    meetings_dir = check_meetings_dir(root)
    if meetings_dir is None:
        return {'dir_present': False, 'meetings': [], 'skipped_symlinks': 0}
    meetings = []
    skipped_symlinks = 0
    for entry in sorted(meetings_dir.iterdir(), key=lambda p: p.name.lower(), reverse=True):
        if entry.name.startswith('.') or not entry.name.endswith('.md'):
            continue
        if entry.is_symlink():
            skipped_symlinks += 1
            continue
        if not entry.is_file():
            continue
        try:
            content, st = read_text_nofollow(entry)
        except (OSError, UnsafePathError):
            continue
        meta, _ = parse_frontmatter(content)
        mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
        meetings.append({
            'name': entry.name,
            'date': str(meta.get('date') or ''),
            'start': str(meta.get('start') or ''),
            'calendar_id': str(meta.get('calendar_id') or ''),
            'event_id': str(meta.get('event_id') or ''),
            'title': str(meta.get('title') or entry.stem),
            'attendees': meta.get('attendees') if isinstance(meta.get('attendees'), list) else [],
            'status': str(meta.get('status') or ''),
            'reconciled': bool(meta.get('reconciled', False)),
            'size': st.st_size,
            'modified': format_datetime_12h(mtime),
        })
    return {'dir_present': True, 'meetings': meetings, 'skipped_symlinks': skipped_symlinks}


def load_meeting_note(root, raw_name, allow_dirs=None):
    path = resolve_meeting_path(root, raw_name)
    if path is None:
        return None
    content, st = read_text_nofollow(path)
    meta, body = parse_frontmatter(content)
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    rendered = (
        render_markdown(body, root=root, allow_dirs=allow_dirs)
        if body.strip()
        else '<div class="empty-state">This meeting note is empty.</div>'
    )
    return {
        'name': path.name,
        'content': content,
        'frontmatter': meta,
        'body': body,
        'rendered_html': rendered,
        'size': st.st_size,
        'modified': format_datetime_12h(mtime),
    }


def _extract_detroit_date_and_hhmm(start_str, date_str, now_detroit):
    if isinstance(start_str, str) and start_str.strip():
        text = start_str.strip()
        iso = text[:-1] + '+00:00' if text.endswith('Z') else text
        try:
            if len(iso) == 10:
                d = date.fromisoformat(iso)
                return d.isoformat(), '0000'
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            local = dt.astimezone(TZ)
            return local.date().isoformat(), local.strftime('%H%M')
        except ValueError:
            pass
    if isinstance(date_str, str) and date_str.strip():
        try:
            d = date.fromisoformat(date_str.strip())
            return d.isoformat(), now_detroit.strftime('%H%M')
        except ValueError:
            pass
    return now_detroit.date().isoformat(), now_detroit.strftime('%H%M')


def save_meeting_note(root, payload, allow_dirs=None, now=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    raw_name = payload.get('name')
    if raw_name is not None and str(raw_name).strip():
        name = str(raw_name).strip()
        if not is_valid_note_basename(name):
            raise ValueError('Meeting note name must be a plain .md filename.')
        meetings_dir = ensure_meetings_dir(root)
        if 'body' in payload and payload.get('content') is None:
            new_body = payload.get('body')
            if not isinstance(new_body, str):
                raise ValueError('Expected text body for meeting note.')
            existing_path = meetings_dir / name
            header_prefix = ''
            if existing_path.is_symlink():
                raise UnsafePathError(f'Refusing symlinked meeting note: {name}.')
            if existing_path.exists() and existing_path.is_file():
                existing_text, _ = read_text_nofollow(existing_path)
                norm = existing_text.replace('\r\n', '\n').replace('\r', '\n')
                if norm.startswith('---\n'):
                    end_idx = norm.find('\n---\n', 4)
                    if end_idx != -1:
                        header_prefix = norm[:end_idx + 5]
                    elif norm.endswith('\n---'):
                        header_prefix = norm + '\n'
            content = header_prefix + new_body
        else:
            content = payload.get('content')
            if not isinstance(content, str):
                raise ValueError('Expected text content for meeting note.')
        st = atomic_write_text(meetings_dir, name, content, must_exist=False)
        meta, body = parse_frontmatter(content)
        mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
        rendered = (
            render_markdown(body, root=root, allow_dirs=allow_dirs)
            if body.strip()
            else '<div class="empty-state">This meeting note is empty.</div>'
        )
        return {
            'ok': True,
            'created': False,
            'name': name,
            'content': content,
            'frontmatter': meta,
            'body': body,
            'rendered_html': rendered,
            'size': st.st_size,
            'modified': format_datetime_12h(mtime),
        }

    # Create or open meeting note from calendar event or new meeting details.
    event_id = str(payload.get('event_id') or '').strip()
    content = payload.get('content')
    if event_id and content is None:
        existing_list = list_meeting_notes(root)['meetings']
        for item in existing_list:
            if item.get('event_id') == event_id:
                loaded = load_meeting_note(root, item['name'], allow_dirs=allow_dirs)
                if loaded is not None:
                    loaded['ok'] = True
                    loaded['created'] = False
                    return loaded

    title = str(payload.get('title') or '').strip()
    if not title:
        raise ValueError('Meeting title is required.')
    start_str = str(payload.get('start') or '').strip()
    date_str = str(payload.get('date') or '').strip()
    day_iso, hhmm = _extract_detroit_date_and_hhmm(start_str, date_str, now_detroit)
    calendar_id = str(payload.get('calendar_id') or 'primary').strip() or 'primary'
    raw_attendees = payload.get('attendees')
    attendees = []
    if isinstance(raw_attendees, list):
        attendees = [str(a).strip() for a in raw_attendees if str(a).strip()]
    elif isinstance(raw_attendees, str) and raw_attendees.strip():
        attendees = [s.strip() for s in raw_attendees.split(',') if s.strip()]

    slug = slugify_meeting_title(title)
    meetings_dir = ensure_meetings_dir(root)
    candidate_name = f'{day_iso}-{slug}.md'
    if (meetings_dir / candidate_name).exists() or (meetings_dir / candidate_name).is_symlink():
        candidate_name = f'{day_iso}-{slug}-{hhmm}.md'
        counter = 2
        while (meetings_dir / candidate_name).exists() or (meetings_dir / candidate_name).is_symlink():
            candidate_name = f'{day_iso}-{slug}-{hhmm}-{counter}.md'
            counter += 1

    if content is None:
        meta_init = {
            'date': day_iso,
            'start': start_str or day_iso,
            'calendar_id': calendar_id,
            'event_id': event_id,
            'title': title,
            'attendees': attendees,
            'status': 'draft',
            'reconciled': False,
        }
        content = build_meeting_template(meta_init)
    elif not isinstance(content, str):
        raise ValueError('Expected text content for meeting note.')

    st = atomic_write_text(meetings_dir, candidate_name, content, must_exist=False)
    meta, body = parse_frontmatter(content)
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    rendered = (
        render_markdown(body, root=root, allow_dirs=allow_dirs)
        if body.strip()
        else '<div class="empty-state">This meeting note is empty.</div>'
    )
    return {
        'ok': True,
        'created': True,
        'name': candidate_name,
        'content': content,
        'frontmatter': meta,
        'body': body,
        'rendered_html': rendered,
        'size': st.st_size,
        'modified': format_datetime_12h(mtime),
    }


def delete_meeting_note(root, raw_name):
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError('Missing meeting note name.')
    path = resolve_meeting_path(root, raw_name)
    if path is None:
        raise NotFoundError('Meeting note does not exist.')
    if path.is_symlink():
        raise UnsafePathError(f'Refusing symlinked meeting note: {path.name}.')
    path.unlink()
    return {'ok': True, 'deleted': path.name}


VIDEO_URL_RE = re.compile(
    r'https?://(?:[a-z0-9.-]+\.)?(?:teams\.microsoft\.com|teams\.live\.com|meet\.google\.com|'
    r'zoom\.us|webex\.com|whereby\.com|gotomeeting\.com|bluejeans\.com|chime\.aws)[^\s<>"\')]+',
    re.IGNORECASE,
)
MEETING_ID_RE = re.compile(r'(?:Meeting\s+ID|Conference\s+ID)\s*[:#]\s*([0-9][0-9 \-]{4,28})', re.IGNORECASE)
PASSCODE_RE = re.compile(r'(?:Passcode|Password|PIN)\s*[:#]\s*([A-Za-z0-9_\-]{3,32})', re.IGNORECASE)
RESERVATION_CODE_RE = re.compile(
    r'\b(?:confirmation(?:\s+(?:code|number|no\.?|id))?|record\s+locator|booking(?:\s+(?:ref(?:erence)?|code|number|id))?|'
    r'reservation(?:\s+(?:code|number|no\.?|id))?|itinerary(?:\s+(?:number|no\.?|id))?)\s*(?:[:#]|is\s+)\s*'
    r'([A-Z0-9][A-Z0-9\-]{3,20})\b',
    re.IGNORECASE,
)
RESERVATION_KEYWORD_RE = re.compile(
    r'\b(?:reservation|reserved|opentable|resy|exploretock|sevenrooms|flight\s+(?:to|from|\d|#)|'
    r'boarding\s+pass|amtrak|stay\s+at\b|hotel\b|airbnb|vrbo|marriott|hilton|hyatt|westin|sheraton|'
    r'four\s+seasons|ritz[\s-]carlton|check[\s-]in\b|car\s+rental|rental\s+car|hertz|national\s+car|'
    r'enterprise\s+rent|avis\s+rental|delta\s+air|united\s+airlines|american\s+airlines|southwest\s+air|'
    r'jetblue|alaska\s+air|table\s+for\s+\d+|ticketmaster|eventbrite|stubhub)\b',
    re.IGNORECASE,
)


def _safe_http_url(raw_url):
    if not isinstance(raw_url, str):
        return ''
    url = raw_url.strip().rstrip(')>.,;]')
    if not url or any(ch.isspace() or ch in '<>"\'' for ch in url):
        return ''
    low = url.lower()
    if not (low.startswith('https://') or low.startswith('http://')):
        return ''
    return url


def _infer_video_label(url, solution_name=''):
    hay = f'{solution_name} {url}'.lower()
    if 'teams.microsoft.com' in hay or 'teams.live.com' in hay or 'microsoft teams' in hay:
        return 'Join Teams'
    if 'meet.google.com' in hay or 'google meet' in hay or 'hangoutsmeet' in hay:
        return 'Join Meet'
    if 'zoom.us' in hay or 'zoom' in hay:
        return 'Join Zoom'
    if 'webex.com' in hay or 'webex' in hay:
        return 'Join Webex'
    return 'Join call'


def _clean_single_line(val, max_len=120):
    if val is None:
        return ''
    s = re.sub(r'[\r\n\u2028\u2029\t]+', ' ', str(val)).strip()
    s = re.sub(r'\s{2,}', ' ', s)
    return s[:max_len]


def _extract_meeting_join_info(raw):
    location = str(raw.get('location') or '').strip()
    description = str(raw.get('description') or '')
    conf = raw.get('conferenceData') if isinstance(raw.get('conferenceData'), dict) else {}
    solution = conf.get('conferenceSolution') if isinstance(conf.get('conferenceSolution'), dict) else {}
    solution_name = str(solution.get('name') or '').strip()
    entry_points = conf.get('entryPoints') if isinstance(conf.get('entryPoints'), list) else []

    video_url = _safe_http_url(raw.get('video_url') or raw.get('videoUrl') or '')
    meeting_code = _clean_single_line(raw.get('meeting_code') or raw.get('meetingCode') or '', 48)
    passcode = _clean_single_line(raw.get('passcode') or '', 48)
    dial_in = _clean_single_line(raw.get('dial_in') or raw.get('dialIn') or '', 96)

    for ep in entry_points:
        if not isinstance(ep, dict):
            continue
        ep_type = str(ep.get('entryPointType') or '').lower()
        if ep_type == 'video':
            if not video_url:
                video_url = _safe_http_url(ep.get('uri') or '')
            if not meeting_code and ep.get('meetingCode'):
                meeting_code = _clean_single_line(ep.get('meetingCode'), 48)
            if not passcode and (ep.get('passcode') or ep.get('pin')):
                passcode = _clean_single_line(ep.get('passcode') or ep.get('pin'), 48)
        elif ep_type == 'phone' and not dial_in:
            phone_lbl = _clean_single_line(ep.get('label') or str(ep.get('uri') or '').replace('tel:', ''), 48)
            phone_pin = _clean_single_line(ep.get('pin') or '', 32)
            if phone_lbl and phone_pin:
                dial_in = f'{phone_lbl} (PIN {phone_pin})'
            elif phone_lbl:
                dial_in = phone_lbl

    if not video_url:
        video_url = _safe_http_url(raw.get('hangoutLink') or raw.get('hangout_link') or '')

    if not video_url:
        for text_src in (location, description):
            if not text_src:
                continue
            m = VIDEO_URL_RE.search(text_src)
            if m:
                video_url = _safe_http_url(m.group(0))
                if video_url:
                    break

    if description:
        if not meeting_code:
            m_id = MEETING_ID_RE.search(description)
            if m_id:
                meeting_code = _clean_single_line(m_id.group(1), 48)
        if not passcode:
            m_pc = PASSCODE_RE.search(description)
            if m_pc:
                passcode = _clean_single_line(m_pc.group(1), 48)

    raw_label = _clean_single_line(raw.get('video_label') or raw.get('videoLabel') or '', 32)
    video_label = raw_label if (raw_label and video_url) else (_infer_video_label(video_url, solution_name) if video_url else '')
    html_link = _safe_http_url(raw.get('html_link') or raw.get('htmlLink') or '')

    org_raw = raw.get('organizer')
    if isinstance(org_raw, dict):
        organizer = _clean_single_line(org_raw.get('displayName') or org_raw.get('email') or '', 96)
    else:
        organizer = _clean_single_line(org_raw or '', 96)

    return {
        'video_url': video_url,
        'video_label': video_label,
        'meeting_code': meeting_code,
        'passcode': passcode,
        'dial_in': dial_in,
        'html_link': html_link,
        'organizer': organizer,
    }


def _extract_reservation_info(raw):
    explicit = _clean_single_line(raw.get('reservation_info') or raw.get('reservationInfo') or '', 96)
    if explicit:
        return explicit
    title = str(raw.get('title') or raw.get('summary') or '')
    location = str(raw.get('location') or '')
    description = str(raw.get('description') or '')
    source = raw.get('source') if isinstance(raw.get('source'), dict) else {}
    source_title = _clean_single_line(source.get('title') or '', 64)
    source_url = _safe_http_url(source.get('url') or '')
    event_type = str(raw.get('eventType') or raw.get('event_type') or '').strip()

    combined = '\n'.join(p for p in (title, location, description, source_title, source_url) if p)
    m_code = RESERVATION_CODE_RE.search(combined)
    if m_code:
        code = _clean_single_line(m_code.group(1), 24)
        if code and not code.lower() in ('email', 'details', 'info', 'below', 'here', 'sent', 'your'):
            return f'Conf. {code}'
    if event_type.lower() == 'fromgmail':
        return source_title or 'Reservation'
    m_kw = RESERVATION_KEYWORD_RE.search(combined)
    if m_kw:
        return _clean_single_line(source_title or 'Reservation', 64)
    return ''


def _normalize_calendar_event(raw):
    if not isinstance(raw, dict):
        return None
    event_id = str(raw.get('event_id') or raw.get('id') or '').strip()
    title = str(raw.get('title') or raw.get('summary') or 'Untitled event').strip()
    calendar_id = str(raw.get('calendar_id') or raw.get('calendarId') or 'primary').strip()
    start_raw = raw.get('start')
    if isinstance(start_raw, dict):
        start = str(start_raw.get('dateTime') or start_raw.get('date') or '').strip()
    else:
        start = str(start_raw or '').strip()
    end_raw = raw.get('end')
    if isinstance(end_raw, dict):
        end = str(end_raw.get('dateTime') or end_raw.get('date') or '').strip()
    else:
        end = str(end_raw or '').strip()
    all_day = bool(raw.get('all_day', False)) or (len(start) == 10)
    location = str(raw.get('location') or '').strip()
    status = str(raw.get('status') or 'confirmed').strip()
    raw_att = raw.get('attendees') or []
    attendees = []
    if isinstance(raw_att, list):
        for entry in raw_att:
            if isinstance(entry, dict):
                label = entry.get('displayName') or entry.get('email') or ''
                if label:
                    attendees.append(str(label).strip())
            elif entry:
                attendees.append(str(entry).strip())
    attendee_count = raw.get('attendee_count')
    if not isinstance(attendee_count, int):
        attendee_count = len(attendees)
    join_info = _extract_meeting_join_info(raw)
    reservation_info = _extract_reservation_info(raw)
    ev = {
        'event_id': event_id,
        'calendar_id': calendar_id,
        'title': title,
        'start': start,
        'end': end,
        'all_day': all_day,
        'location': location,
        'attendees': attendees,
        'attendee_count': attendee_count,
        'status': status,
        'video_url': join_info['video_url'],
        'video_label': join_info['video_label'],
        'meeting_code': join_info['meeting_code'],
        'passcode': join_info['passcode'],
        'dial_in': join_info['dial_in'],
        'html_link': join_info['html_link'],
        'organizer': join_info['organizer'],
        'reservation_info': reservation_info,
    }
    ev['dismiss_key'] = _calendar_dismiss_key(ev)
    return ev


def _calendar_dismiss_key(ev):
    event_id = str(ev.get('event_id') or '').strip()
    if event_id:
        return f'id:{event_id}'
    start = str(ev.get('start') or '').strip()
    title = str(ev.get('title') or '').strip().casefold()
    return f'ev:{start}|{title}'


def has_meeting_or_reservation_info(ev):
    """Return True if an event has a video/dial-in meeting link or reservation info."""
    if not isinstance(ev, dict):
        return False
    return bool(
        (ev.get('video_url') or '').strip()
        or (ev.get('dial_in') or '').strip()
        or (ev.get('meeting_code') or '').strip()
        or (ev.get('passcode') or '').strip()
        or (ev.get('reservation_info') or '').strip()
    )


def _format_event_day_and_time(ev):
    start = ev.get('start') or ''
    end = ev.get('end') or ''
    all_day = bool(ev.get('all_day')) or len(start) == 10
    if not start:
        return '9999-12-31', 'Unscheduled', 'TBD'
    if all_day:
        try:
            d = date.fromisoformat(start[:10])
            return d.isoformat(), d.strftime('%a, %b %d'), 'All day'
        except ValueError:
            return start[:10], start[:10], 'All day'
    try:
        iso_s = start[:-1] + '+00:00' if start.endswith('Z') else start
        dt_s = datetime.fromisoformat(iso_s)
        if dt_s.tzinfo is None:
            dt_s = dt_s.replace(tzinfo=TZ)
        local_s = dt_s.astimezone(TZ)
        day_key = local_s.date().isoformat()
        day_label = local_s.strftime('%a, %b %d')
        t_start = format_time_12h(local_s)
        if end:
            iso_e = end[:-1] + '+00:00' if end.endswith('Z') else end
            dt_e = datetime.fromisoformat(iso_e)
            if dt_e.tzinfo is None:
                dt_e = dt_e.replace(tzinfo=TZ)
            local_e = dt_e.astimezone(TZ)
            return day_key, day_label, f'{t_start} - {format_time_12h(local_e)}'
        return day_key, day_label, t_start
    except ValueError:
        return start[:10], start[:10], start


def load_calendar_filters(root):
    """Load optional private .staff/calendar_filters.json rules (symlink-checked)."""
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return {}
    path = staff_dir / 'calendar_filters.json'
    if path.is_symlink():
        raise UnsafePathError('Refusing symlinked calendar_filters.json.')
    if not path.exists():
        return {}
    if not path.is_file():
        raise UnsafePathError('Expected calendar_filters.json to be a regular file.')
    if path.resolve(strict=True).parent != staff_dir.resolve(strict=True):
        raise UnsafePathError('Refusing calendar_filters.json outside .staff directory.')
    try:
        raw_text, _ = read_text_nofollow(path)
        parsed = json.loads(raw_text)
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_dismissed_keys(filters):
    keys = set()
    for entry in (filters.get('dismissed_events') or []):
        if isinstance(entry, str) and entry.strip():
            keys.add(entry.strip())
        elif isinstance(entry, dict):
            k = str(entry.get('key') or '').strip()
            if k:
                keys.add(k)
    return keys


def save_calendar_filters(root, filters):
    staff_dir = ensure_staff_dir(root)
    path = staff_dir / 'calendar_filters.json'
    if path.is_symlink():
        raise UnsafePathError('Refusing symlinked calendar_filters.json.')
    atomic_write_text(
        staff_dir,
        'calendar_filters.json',
        json.dumps(filters, ensure_ascii=False, indent=2) + '\n',
        must_exist=False,
    )


def dismiss_calendar_event(root, payload):
    if not isinstance(payload, dict):
        raise ValueError('Expected JSON object.')
    dismiss_key = str(payload.get('dismiss_key') or '').strip()
    event_id = str(payload.get('event_id') or '').strip()
    title = _clean_single_line(payload.get('title') or '', 120)
    start = _clean_single_line(payload.get('start') or '', 64)
    if not dismiss_key:
        if event_id:
            dismiss_key = f'id:{event_id}'
        elif start or title:
            dismiss_key = f'ev:{start}|{title.casefold()}'
        else:
            raise ValueError('Missing event identifier to dismiss.')
    if len(dismiss_key) > 240 or any(ch in dismiss_key for ch in ('\r', '\n', '\x00')):
        raise ValueError('Invalid event identifier.')

    filters = load_calendar_filters(root)
    existing_raw = filters.get('dismissed_events')
    dismissed = list(existing_raw) if isinstance(existing_raw, list) else []
    known = _extract_dismissed_keys({'dismissed_events': dismissed})
    if dismiss_key not in known:
        dismissed.append({
            'key': dismiss_key,
            'title': title or dismiss_key,
            'start': start,
            'dismissed_at': datetime.now(TZ).isoformat(timespec='seconds'),
        })
        filters['dismissed_events'] = dismissed[-200:]
        save_calendar_filters(root, filters)
    cal = load_calendar(root)
    cal['ok'] = True
    cal['dismissed_key'] = dismiss_key
    return cal


def restore_calendar_events(root, payload):
    if not isinstance(payload, dict):
        raise ValueError('Expected JSON object.')
    restore_all = bool(payload.get('all', False))
    target_key = str(payload.get('dismiss_key') or '').strip()
    if not restore_all and not target_key:
        raise ValueError('Provide dismiss_key or all=true.')
    filters = load_calendar_filters(root)
    existing_raw = filters.get('dismissed_events')
    dismissed = list(existing_raw) if isinstance(existing_raw, list) else []
    if restore_all:
        next_dismissed = []
    else:
        next_dismissed = []
        for entry in dismissed:
            k = entry.strip() if isinstance(entry, str) else str((entry or {}).get('key') or '').strip()
            if k != target_key:
                next_dismissed.append(entry)
    filters['dismissed_events'] = next_dismissed
    save_calendar_filters(root, filters)
    cal = load_calendar(root)
    cal['ok'] = True
    return cal


def should_exclude_calendar_event(ev, filters):
    """Return True if an event is dismissed, fails default meeting/reservation filter, or matches private filters."""
    cfg = filters if isinstance(filters, dict) else {}
    title = (ev.get('title') or '').strip()
    title_low = title.casefold()
    event_id = (ev.get('event_id') or '').strip()
    cal_id = (ev.get('calendar_id') or '').strip().casefold()
    dismiss_key = ev.get('dismiss_key') or _calendar_dismiss_key(ev)

    dismissed_keys = _extract_dismissed_keys(cfg)
    if dismiss_key in dismissed_keys or (event_id and f'id:{event_id}' in dismissed_keys):
        return True

    require_mr = cfg.get('require_meeting_or_reservation', True)
    if require_mr and not has_meeting_or_reservation_info(ev):
        return True

    excl_cals = {str(x).strip().casefold() for x in (cfg.get('exclude_calendars') or []) if str(x).strip()}
    if cal_id and cal_id in excl_cals:
        return True

    for prefix in (cfg.get('exclude_event_id_prefixes') or []):
        p = str(prefix or '').strip()
        if p and event_id.startswith(p):
            return True

    excl_titles = {str(x).strip().casefold() for x in (cfg.get('exclude_exact_titles') or []) if str(x).strip()}
    if title_low and title_low in excl_titles:
        return True

    for pattern in (cfg.get('exclude_title_regex') or []):
        pat = str(pattern or '').strip()
        if not pat:
            continue
        try:
            if re.search(pat, title, re.IGNORECASE):
                return True
        except re.error:
            continue

    if cfg.get('exclude_zero_duration_solo'):
        start = (ev.get('start') or '').strip()
        end = (ev.get('end') or '').strip()
        attendees = ev.get('attendees') or []
        location = (ev.get('location') or '').strip()
        if not ev.get('all_day') and start and end and start == end and not attendees and not location:
            return True

    return False


def load_calendar(root):
    staff_dir = check_staff_dir(root)
    empty = {
        'present': False,
        'synced_at': None,
        'synced_at_formatted': None,
        'window_days': 10,
        'events': [],
        'days': [],
        'filtered_count': 0,
        'dismissed_count': 0,
        'require_meeting_or_reservation': True,
        'error': None,
    }
    if staff_dir is None:
        return empty
    cache_path = staff_dir / 'calendar_cache.json'
    if cache_path.is_symlink():
        raise UnsafePathError('Refusing symlinked calendar_cache.json.')
    if not cache_path.exists():
        return empty
    if not cache_path.is_file():
        raise UnsafePathError('Expected calendar_cache.json to be a regular file.')
    if cache_path.resolve(strict=True).parent != staff_dir.resolve(strict=True):
        raise UnsafePathError('Refusing calendar_cache.json outside .staff directory.')

    try:
        raw_text, _ = read_text_nofollow(cache_path)
        parsed = json.loads(raw_text)
    except (OSError, ValueError) as exc:
        empty['present'] = True
        empty['error'] = f'Could not read calendar_cache.json: {exc}'
        return empty

    if not isinstance(parsed, dict) or not isinstance(parsed.get('events'), list):
        empty['present'] = True
        empty['error'] = 'Invalid calendar_cache.json structure.'
        return empty

    meetings_info = list_meeting_notes(root)
    event_to_note = {}
    for m in meetings_info['meetings']:
        if m.get('event_id'):
            event_to_note[m['event_id']] = m['name']

    filters = load_calendar_filters(root)
    dismissed_keys = _extract_dismissed_keys(filters)
    enriched = []
    filtered_count = 0
    for raw_ev in parsed['events']:
        ev = _normalize_calendar_event(raw_ev)
        if ev is None:
            continue
        if should_exclude_calendar_event(ev, filters):
            filtered_count += 1
            continue
        day_key, day_label, time_label = _format_event_day_and_time(ev)
        ev['day_key'] = day_key
        ev['day_label'] = day_label
        ev['time_label'] = time_label
        ev['note_name'] = event_to_note.get(ev['event_id']) if ev['event_id'] else None
        enriched.append(ev)

    enriched.sort(key=lambda x: (x['day_key'], x['start'], x['title'].lower()))
    days_map = {}
    for ev in enriched:
        dk = ev['day_key']
        if dk not in days_map:
            days_map[dk] = {'date': dk, 'label': ev['day_label'], 'events': []}
        days_map[dk]['events'].append(ev)

    synced_at = parsed.get('synced_at')
    return {
        'present': True,
        'synced_at': synced_at,
        'synced_at_formatted': format_timestamp(synced_at) if synced_at else None,
        'window_days': parsed.get('window_days', 10),
        'events': enriched,
        'days': [days_map[k] for k in sorted(days_map)],
        'filtered_count': filtered_count,
        'dismissed_count': len(dismissed_keys),
        'require_meeting_or_reservation': bool(filters.get('require_meeting_or_reservation', True)),
        'error': None,
    }


def default_calendar_sync_runner(root, window_days=10):
    """Fetch next window_days of Google Calendar events read-only via Executor agy CLI."""
    exe = shutil.which('agy')
    if not exe:
        raise CalendarSyncError('agy CLI is not installed or not on PATH.')
    prompt = (
        f'Use Executor Google Calendar read-only tools to list upcoming events for the next {window_days} days '
        'in America/Detroit timezone. For each event extract video call join URLs (from conferenceData.entryPoints, '
        'hangoutLink, location, or description for Teams/Meet/Zoom/Webex), meeting ID, passcode, dial-in phone+PIN, '
        'reservation details (flight, hotel, dining, car rental, confirmation number, or fromGmail source), '
        'organizer, and htmlLink. Return ONLY raw JSON with shape '
        '{"synced_at": "<ISO timestamp>", "window_days": '
        f'{window_days}, "events": [{{"event_id": "...", "calendar_id": "primary", "title": "...", '
        '"start": "<ISO>", "end": "<ISO>", "all_day": false, "location": "...", '
        '"video_url": "...", "video_label": "...", "meeting_code": "...", "passcode": "...", '
        '"dial_in": "...", "reservation_info": "...", "html_link": "...", "organizer": "...", '
        '"attendees": ["..."], "status": "confirmed"}}]}. No prose.'
    )
    settings = '{"permissions":{"allow":["mcp(*)","mcp(executor)","mcp(executor:*)"]}}'
    try:
        proc = subprocess.run(
            [exe, '--effort', 'low', '--settings', settings, '--print-timeout', '180s', '-p', prompt],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=185,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CalendarSyncError(f'Calendar sync failed: {exc}')
    if proc.returncode != 0:
        detail = proc.stderr.strip()[-240:] or f'exit status {proc.returncode}'
        raise CalendarSyncError(f'Calendar sync failed: {detail}')
    out = proc.stdout.strip()
    fence = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', out, re.DOTALL)
    candidate = fence.group(1) if fence else out
    if not candidate.startswith('{'):
        start_idx = candidate.find('{')
        end_idx = candidate.rfind('}')
        if start_idx != -1 and end_idx > start_idx:
            candidate = candidate[start_idx:end_idx + 1]
    try:
        return json.loads(candidate)
    except ValueError as exc:
        raise CalendarSyncError(f'Calendar sync returned invalid JSON: {exc}')


def sync_calendar(root, runner, window_days=10):
    raw_data = runner(root, window_days=window_days)
    if isinstance(raw_data, list):
        raw_events = raw_data
        synced_at = datetime.now(TZ).isoformat(timespec='seconds')
    elif isinstance(raw_data, dict) and isinstance(raw_data.get('events'), list):
        raw_events = raw_data['events']
        synced_at = str(raw_data.get('synced_at') or datetime.now(TZ).isoformat(timespec='seconds'))
    else:
        raise CalendarSyncError('Calendar sync payload must contain an events list.')

    normalized_events = []
    for raw_ev in raw_events:
        ev = _normalize_calendar_event(raw_ev)
        if ev is not None:
            normalized_events.append(ev)

    cache_obj = {
        'synced_at': synced_at,
        'window_days': window_days,
        'events': normalized_events,
    }
    staff_dir = ensure_staff_dir(root)
    atomic_write_text(
        staff_dir,
        'calendar_cache.json',
        json.dumps(cache_obj, ensure_ascii=False, indent=2) + '\n',
        must_exist=False,
    )
    return load_calendar(root)


def validate_commitment_key(value):
    if not isinstance(value, str):
        raise ValueError('Use a stable slug of 1-80 lower-case letters, numbers, or hyphens.')
    cleaned = value.strip()
    if not KEY_RE.fullmatch(cleaned):
        raise ValueError('Use a stable slug of 1-80 lower-case letters, numbers, or hyphens.')
    return cleaned


def validate_nonempty_field(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Expected non-empty {label}.')
    return value.strip()


def validate_iso_date(value, label):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f'Invalid {label} date, use YYYY-MM-DD or clear.')
    cleaned = value.strip()
    if cleaned == '' or cleaned == 'clear':
        return None
    try:
        if date.fromisoformat(cleaned).isoformat() != cleaned:
            raise ValueError
    except ValueError:
        raise ValueError(f'Invalid {label} date, use YYYY-MM-DD or clear.')
    return cleaned


def add_commitment(root, payload):
    key = validate_commitment_key(payload.get('key'))
    action = validate_nonempty_field(payload.get('action'), 'action')
    owner = validate_nonempty_field(payload.get('owner'), 'owner')
    source = validate_nonempty_field(payload.get('source'), 'source')
    raw_status = payload.get('status')
    status = 'open' if raw_status in (None, '') else str(raw_status).strip()
    if status not in ACTIVE_STATUSES:
        raise ValueError('Status for a new commitment must be open, waiting, or decision.')
    due = validate_iso_date(payload.get('due'), 'due')
    raw_review = payload.get('review_on') if 'review_on' in payload else payload.get('check')
    review_on = validate_iso_date(raw_review, 'review_on')

    conn = open_writable_staff_db(root)
    with closing(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            existing = conn.execute('SELECT key FROM items WHERE key=?', (key,)).fetchone()
            if existing is not None:
                conn.execute('ROLLBACK')
                raise ConflictError('Key exists. Check history and use update only for a real change.')
            item = {
                'key': key,
                'action': action,
                'owner': owner,
                'status': status,
                'due': due,
                'review_on': review_on,
                'source': source,
                'updated': datetime.now(timezone.utc).isoformat(),
            }
            conn.execute(
                '''INSERT INTO items (key, action, owner, status, due, review_on, source, updated)
                   VALUES (:key, :action, :owner, :status, :due, :review_on, :source, :updated)''',
                item,
            )
            conn.execute(
                'INSERT INTO events (key, reason, snapshot) VALUES (?, ?, ?)',
                (key, 'created', json.dumps(item)),
            )
            conn.execute('COMMIT')
            return item
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK')
            raise


def update_commitment(root, payload):
    key = validate_commitment_key(payload.get('key'))
    raw_reason = payload.get('reason')
    if raw_reason is None or (isinstance(raw_reason, str) and not raw_reason.strip()):
        reason = 'Updated via dashboard'
    elif isinstance(raw_reason, str):
        reason = raw_reason.strip()
    else:
        raise ValueError('Invalid reason.')

    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        raise NotFoundError('Unknown key. Check all items first.')
    db_path = staff_dir / 'staff.sqlite3'
    check_db_symlinks(db_path)
    if not db_path.exists():
        raise NotFoundError('Unknown key. Check all items first.')

    conn = open_writable_staff_db(root)
    with closing(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            row = conn.execute(
                'SELECT key, action, owner, status, due, review_on, source, updated FROM items WHERE key=?',
                (key,),
            ).fetchone()
            if row is None:
                conn.execute('ROLLBACK')
                raise NotFoundError('Unknown key. Check all items first.')
            item = dict(row)
            for field in ('action', 'owner', 'source'):
                if field in payload and payload[field] is not None:
                    item[field] = validate_nonempty_field(payload[field], field)
            if 'status' in payload and payload['status'] not in (None, ''):
                status = str(payload['status']).strip()
                if status not in ALL_STATUSES:
                    raise ValueError('Status must be open, waiting, decision, done, or dropped.')
                item['status'] = status
            if 'due' in payload:
                item['due'] = validate_iso_date(payload['due'], 'due')
            if 'review_on' in payload:
                item['review_on'] = validate_iso_date(payload['review_on'], 'review_on')
            elif 'check' in payload:
                item['review_on'] = validate_iso_date(payload['check'], 'review_on')

            if item == dict(row):
                conn.execute('ROLLBACK')
                return item, False

            item['updated'] = datetime.now(timezone.utc).isoformat()
            conn.execute(
                '''INSERT OR REPLACE INTO items
                   (key, action, owner, status, due, review_on, source, updated)
                   VALUES (:key, :action, :owner, :status, :due, :review_on, :source, :updated)''',
                item,
            )
            conn.execute(
                'INSERT INTO events (key, reason, snapshot) VALUES (?, ?, ?)',
                (key, reason, json.dumps(item)),
            )
            conn.execute('COMMIT')
            return item, True
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK')
            raise


def save_priorities(root, content, allow_dirs=None):
    if not isinstance(content, str):
        raise ValueError('Expected text content for priorities.')
    staff_dir = ensure_staff_dir(root)
    atomic_write_text(staff_dir, 'priorities.md', content, must_exist=False)
    rendered = (
        render_markdown(content, root=root, allow_dirs=allow_dirs)
        if content.strip()
        else '<div class="empty-state">.staff/priorities.md is empty.</div>'
    )
    return {'ok': True, 'content': content, 'rendered_html': rendered}


def save_note(root, raw_name, content, allow_dirs=None):
    if not isinstance(content, str):
        raise ValueError('Expected text content for note.')
    path = resolve_note_path(root, raw_name)
    if path is None:
        raise NotFoundError('The requested private note does not exist.')
    st = atomic_write_text(path.parent, path.name, content, must_exist=True)
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    rendered = (
        render_markdown(content, root=root, allow_dirs=allow_dirs)
        if content.strip()
        else '<div class="empty-state">This note is empty.</div>'
    )
    return {
        'ok': True,
        'name': path.name,
        'content': content,
        'rendered_html': rendered,
        'size': st.st_size,
        'modified': format_datetime_12h(mtime),
    }


def delete_note(root, raw_name):
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError('Missing note name.')
    path = resolve_note_path(root, raw_name)
    if path is None:
        raise NotFoundError('Note does not exist.')
    if path.is_symlink():
        raise UnsafePathError(f'Refusing symlinked note: {path.name}.')
    path.unlink()
    return {'ok': True, 'deleted': path.name}


def load_commitments(root):
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return {'db_present': False, 'items': [], 'error': None}
    db_path = staff_dir / 'staff.sqlite3'
    try:
        conn = open_readonly_db(db_path)
        if conn is None:
            return {'db_present': False, 'items': [], 'error': None}
        with closing(conn):
            if not table_exists(conn, 'items'):
                return {'db_present': True, 'items': [], 'error': None}
            rows = conn.execute(
                """SELECT key, action, owner, status, due, review_on, source, updated
                   FROM items
                   ORDER BY min(coalesce(due, '9999-12-31'), coalesce(review_on, '9999-12-31')), key"""
            ).fetchall()
            return {'db_present': True, 'items': [dict(r) for r in rows], 'error': None}
    except sqlite3.Error as exc:
        return {'db_present': True, 'items': [], 'error': f'Could not read staff.sqlite3: {exc}'}


def load_item_detail(root, key):
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return None, [], False, None
    db_path = staff_dir / 'staff.sqlite3'
    try:
        conn = open_readonly_db(db_path)
        if conn is None:
            return None, [], False, None
        with closing(conn):
            item = None
            if table_exists(conn, 'items'):
                row = conn.execute(
                    'SELECT key, action, owner, status, due, review_on, source, updated FROM items WHERE key=?',
                    (key,),
                ).fetchone()
                if row is not None:
                    item = dict(row)
            events = []
            if table_exists(conn, 'events'):
                erows = conn.execute(
                    'SELECT id, key, reason, snapshot FROM events WHERE key=? ORDER BY id ASC',
                    (key,),
                ).fetchall()
                for erow in erows:
                    try:
                        snap = json.loads(erow['snapshot'])
                        if not isinstance(snap, dict):
                            snap = {}
                    except ValueError:
                        snap = {}
                    events.append({
                        'id': erow['id'],
                        'reason': erow['reason'],
                        'snapshot': snap,
                        'updated_formatted': format_timestamp(snap.get('updated')),
                    })
            return item, events, True, None
    except sqlite3.Error as exc:
        return None, [], True, f'Could not read staff.sqlite3: {exc}'


def load_priorities(root):
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return {'present': False, 'content': ''}
    path = staff_dir / 'priorities.md'
    if path.is_symlink():
        raise UnsafePathError('Refusing symlinked priorities.md.')
    if not path.exists():
        return {'present': False, 'content': ''}
    if not path.is_file():
        raise UnsafePathError('Expected priorities.md to be a regular file.')
    parent_resolved = staff_dir.resolve(strict=True)
    path_resolved = path.resolve(strict=True)
    if path_resolved.parent != parent_resolved:
        raise UnsafePathError('Refusing priorities.md outside .staff directory.')
    content, _st = read_text_nofollow(path)
    return {'present': True, 'content': content}


def list_notes(root):
    private_dir = check_notes_dir(root)
    if private_dir is None:
        return {'dir_present': False, 'notes': [], 'skipped_symlinks': 0}
    notes = []
    skipped_symlinks = 0
    for entry in sorted(private_dir.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith('.') or not entry.name.endswith('.md'):
            continue
        if entry.is_symlink():
            skipped_symlinks += 1
            continue
        if not entry.is_file():
            continue
        st = entry.stat()
        mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
        notes.append({
            'name': entry.name,
            'size': st.st_size,
            'modified': format_datetime_12h(mtime),
        })
    return {'dir_present': True, 'notes': notes, 'skipped_symlinks': skipped_symlinks}


def load_note(root, raw_name, allow_dirs=None):
    path = resolve_note_path(root, raw_name)
    if path is None:
        return None
    content, st = read_text_nofollow(path)
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    rendered = (
        render_markdown(content, root=root, allow_dirs=allow_dirs)
        if content.strip()
        else '<div class="empty-state">This note is empty.</div>'
    )
    return {
        'name': path.name,
        'content': content,
        'rendered_html': rendered,
        'size': st.st_size,
        'modified': format_datetime_12h(mtime),
    }


def load_directory_and_jobs(root):
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return {'db_present': False, 'directory': [], 'assignments': [], 'error': None}
    db_path = staff_dir / 'directory.sqlite3'
    try:
        conn = open_readonly_db(db_path)
        if conn is None:
            return {'db_present': False, 'directory': [], 'assignments': [], 'error': None}
        with closing(conn):
            directory = []
            if table_exists(conn, 'directory'):
                rows = conn.execute(
                    'SELECT role, thread, title, created FROM directory ORDER BY role ASC'
                ).fetchall()
                directory = [dict(r) for r in rows]
            assignments = []
            if table_exists(conn, 'assignments'):
                rows = conn.execute(
                    """SELECT ticket, role, thread, state, run, created, updated
                       FROM assignments
                       ORDER BY updated DESC, ticket ASC
                       LIMIT 50"""
                ).fetchall()
                assignments = [dict(r) for r in rows]
            return {
                'db_present': True,
                'directory': directory,
                'assignments': assignments,
                'error': None,
            }
    except sqlite3.Error as exc:
        return {
            'db_present': True,
            'directory': [],
            'assignments': [],
            'error': f'Could not read directory.sqlite3: {exc}',
        }


def load_job_detail(root, ticket):
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        return None, False, None
    db_path = staff_dir / 'directory.sqlite3'
    try:
        conn = open_readonly_db(db_path)
        if conn is None:
            return None, False, None
        with closing(conn):
            if not table_exists(conn, 'assignments'):
                return None, True, None
            row = conn.execute(
                """SELECT ticket, role, thread, brief, state, run, reply, created, updated
                   FROM assignments
                   WHERE ticket=?""",
                (ticket,),
            ).fetchone()
            return (dict(row) if row is not None else None), True, None
    except sqlite3.Error as exc:
        return None, True, f'Could not read directory.sqlite3: {exc}'


def lookup_bound_role(root, role):
    """Look up a bound thread ID by role in .staff/directory.sqlite3."""
    staff_dir = check_staff_dir(root)
    if staff_dir is None:
        raise NotFoundError('Role is not bound to a staff thread.')
    db_path = staff_dir / 'directory.sqlite3'
    try:
        conn = open_readonly_db(db_path)
        if conn is None:
            raise NotFoundError('Role is not bound to a staff thread.')
        with closing(conn):
            if not table_exists(conn, 'directory'):
                raise NotFoundError('Role is not bound to a staff thread.')
            row = conn.execute(
                'SELECT role, thread, title FROM directory WHERE role=?', (role,)
            ).fetchone()
    except sqlite3.Error as exc:
        raise T3UnavailableError(f'Could not read directory.sqlite3: {exc}')
    if row is None or not row['thread']:
        raise NotFoundError('Role is not bound to a staff thread.')
    tid = row['thread']
    if not isinstance(tid, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', tid):
        raise UnsafePathError('Invalid thread identifier in staff directory.')
    return dict(row)


def default_t3_runner(argv, cwd, prompt=None, timeout=20):
    """Invoke the active T3 CLI with JSON output and shell=False."""
    import bootstrap

    try:
        exe = bootstrap.active_cli()
        proc = subprocess.run(
            [exe, 'thread', *argv, '--json'],
            cwd=str(cwd),
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise T3UnavailableError(f'T3 unavailable: {exc}')
    if proc.returncode != 0:
        detail = proc.stderr.strip()[-240:] or f'exit status {proc.returncode}'
        raise T3UnavailableError(f'T3 command failed: {detail}')
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise T3UnavailableError(f'Invalid JSON from T3: {exc}')


def normalize_local_file_target(target):
    """Convert /abs/path or file:///abs/path (with optional :line or #L10) to a local /abs/path reference."""
    if not isinstance(target, str):
        return ''
    cleaned = target.strip()
    if not cleaned or '\\' in cleaned or '\x00' in cleaned:
        return ''
    low = cleaned.lower()
    if low.startswith('file:///'):
        cleaned = cleaned[len('file://'):]
    elif low.startswith('file://localhost/'):
        cleaned = cleaned[len('file://localhost'):]
    if not cleaned.startswith('/') or cleaned.startswith('//'):
        return ''
    if '#' in cleaned:
        path_part, frag = cleaned.split('#', 1)
        path_part = urllib.parse.unquote(path_part)
        if '\\' in path_part or '\x00' in path_part:
            return ''
        return f'{path_part}#{frag}'
    unquoted = urllib.parse.unquote(cleaned)
    if '\\' in unquoted or '\x00' in unquoted:
        return ''
    return unquoted


def extract_output_files(text, allow_dirs):
    if not allow_dirs or not text:
        return []
    found = []
    seen = set()
    for match in INLINE_TOKEN_RE.finditer(text):
        code_text, link_label, link_target = match.groups()
        if code_text is not None or not link_target:
            continue
        local_ref = normalize_local_file_target(link_target)
        if not local_ref:
            continue
        m = ABS_FILE_REF_RE.match(local_ref)
        if not m:
            continue
        try:
            resolved = validate_allowed_file(m.group(1), allow_dirs)
        except (ValueError, UnsafePathError, NotFoundError):
            continue
        rstr = str(resolved)
        if rstr in seen:
            continue
        seen.add(rstr)
        found.append({
            'label': link_label,
            'path': rstr,
            'raw_url': '/file?path=' + urllib.parse.quote(rstr, safe=''),
        })
    return found


def extract_chat_attachments(text, root):
    """Separate [Attached image ...] markers from chat text into structured attachments."""
    if not text:
        return text, []
    uploads_dir = None
    try:
        u = check_uploads_dir(root)
        if u is not None:
            uploads_dir = u.resolve(strict=True)
    except (UnsafePathError, OSError):
        uploads_dir = None

    attachments = []
    kept_lines = []
    for line in text.splitlines():
        m = ATTACHED_IMG_LINE_RE.match(line.strip())
        if m:
            label = m.group(1).strip()
            raw_path = m.group(2).strip()
            entry = {'label': label, 'url': None, 'is_image': False}
            if uploads_dir is not None and raw_path.startswith('/'):
                try:
                    cand = Path(raw_path)
                    if is_valid_upload_basename(cand.name) and not cand.is_symlink() and cand.exists():
                        resolved = cand.resolve(strict=True)
                        if resolved.parent == uploads_dir and resolved.is_file():
                            entry['url'] = '/api/upload/' + url_seg(resolved.name)
                            entry['is_image'] = True
                except (OSError, ValueError):
                    pass
            attachments.append(entry)
            continue
        if attachments and ATTACHED_IMG_HINT_RE.match(line.strip()):
            continue
        kept_lines.append(line)
    cleaned = '\n'.join(kept_lines).strip()
    return cleaned, attachments


def fetch_chat_thread(root, role, limit, t3_runner, allow_dirs=None):
    bound = lookup_bound_role(root, role)
    tid = bound['thread']
    clamped = max(1, min(50, limit))
    data = t3_runner(['show', tid, '--messages', str(clamped)], cwd=root, prompt=None, timeout=20)
    if not isinstance(data, dict):
        raise T3UnavailableError('Unexpected response from T3 show.')
    info = data.get('thread') if isinstance(data.get('thread'), dict) else {}
    raw_messages = data.get('messages') if isinstance(data.get('messages'), list) else []
    messages = []
    for msg in raw_messages:
        if not isinstance(msg, dict):
            continue
        text = str(msg.get('text') or '')
        display_text, attachments = extract_chat_attachments(text, root)
        entry = {
            'role': str(msg.get('role') or 'unknown'),
            'text': text,
            'rendered_html': render_markdown(display_text, root=root, allow_dirs=allow_dirs) if display_text else '',
            'output_files': extract_output_files(display_text, allow_dirs),
            'attachments': attachments,
        }
        if msg.get('runId') is not None:
            entry['runId'] = msg['runId']
        ts = msg.get('timestamp') or msg.get('createdAt') or msg.get('created')
        if ts is not None:
            entry['timestamp'] = format_timestamp(ts)
            entry['timestamp_iso'] = str(ts)
        messages.append(entry)
    return {
        'role': bound['role'],
        'title': info.get('title') or bound['title'],
        'threadId': info.get('threadId') or tid,
        'status': info.get('status') or 'unknown',
        'providerInstanceId': info.get('providerInstanceId'),
        'model': info.get('model'),
        'waitingForInput': bool(info.get('waitingForInput', False)),
        'activeRunId': info.get('activeRunId'),
        'updatedAt': info.get('updatedAt') or '',
        'messages': messages,
    }


def send_chat_message(root, role, message, t3_runner, attachments=None):
    if message is None:
        message = ''
    if not isinstance(message, str):
        raise ValueError('Message must be text.')
    att_lines = []
    if attachments is not None:
        if not isinstance(attachments, list):
            raise ValueError('Attachments must be a list.')
        if len(attachments) > MAX_CHAT_ATTACHMENTS:
            raise ValueError(f'At most {MAX_CHAT_ATTACHMENTS} images can be attached per message.')
        for item in attachments:
            if not isinstance(item, dict):
                raise ValueError('Invalid attachment entry.')
            saved_name = item.get('name')
            resolved = resolve_upload_path(root, saved_name)
            if resolved is None:
                raise NotFoundError('Attached image was not found.')
            raw_orig = item.get('original_name') or saved_name
            orig_label = _clean_single_line(raw_orig, 80).replace('"', '') or resolved.name
            att_lines.append(f'[Attached image "{orig_label}" is saved at: {resolved}]')

    body = message.strip()
    if att_lines:
        hint = '(Inspect the attached image file with your file-reading tool.)'
        att_block = '\n'.join(att_lines) + '\n' + hint
        full_message = f'{body}\n\n{att_block}' if body else att_block
    else:
        full_message = message

    if not full_message.strip() or len(full_message) > MAX_CHAT_CHARS:
        raise ValueError(f'Message must be between 1 and {MAX_CHAT_CHARS} characters.')
    bound = lookup_bound_role(root, role)
    tid = bound['thread']
    result = t3_runner(['send', tid, '-'], cwd=root, prompt=full_message, timeout=20)
    if not isinstance(result, dict):
        result = {}
    return {
        'ok': True,
        'role': bound['role'],
        'threadId': tid,
        'status': result.get('status') or 'running',
        'result': result,
    }


def resolve_markdown_note_link(target, root=None):
    """Map safe relative links targeting memory/private/<name>.md to /note/<encoded>."""
    if not target or '\\' in target or '\x00' in target or '?' in target or '#' in target:
        return None
    unquoted = urllib.parse.unquote(target)
    if '\\' in unquoted or '\x00' in unquoted:
        return None
    candidate_name = None
    for prefix in ('../memory/private/', './memory/private/', 'memory/private/', './'):
        if unquoted.startswith(prefix):
            candidate_name = unquoted[len(prefix):]
            break
    if candidate_name is None or not is_valid_note_basename(candidate_name):
        return None
    if root is not None:
        private_dir = root / 'memory' / 'private'
        if (root / 'memory').is_symlink() or private_dir.is_symlink():
            return None
        cand_path = private_dir / candidate_name
        if cand_path.is_symlink():
            return None
    return f'/note/{url_seg(candidate_name)}'


def is_local_file_ref(target):
    local_ref = normalize_local_file_target(target)
    if not local_ref:
        return False
    m = ABS_FILE_REF_RE.match(local_ref)
    if not m:
        return False
    return '/' in m.group(1)[1:]


def format_emphasis(text):
    escaped = e(text)
    escaped = re.sub(
        r'\*\*\*(?=\S)([^*<>]+?)(?<=\S)\*\*\*',
        r'<strong><em>\1</em></strong>',
        escaped,
    )
    escaped = re.sub(
        r'(?<!\*)\*\*(?!\*)(?=\S)(.+?)(?<=\S)(?<!\*)\*\*(?!\*)',
        r'<strong>\1</strong>',
        escaped,
    )
    escaped = re.sub(
        r'(?<!\*)\*(?!\*)(?=\S)([^*<>]+?)(?<=\S)(?<!\*)\*(?!\*)',
        r'<em>\1</em>',
        escaped,
    )
    return escaped


def render_inline(text, root=None, allow_dirs=None):
    out = []
    pos = 0
    for match in INLINE_TOKEN_RE.finditer(text):
        if match.start() > pos:
            out.append(format_emphasis(text[pos:match.start()]))
        code_text, link_label, link_target = match.groups()
        if code_text is not None:
            out.append(f'<code>{e(code_text)}</code>')
        else:
            target = link_target.strip()
            lower_target = target.lower()
            local_ref = normalize_local_file_target(target)
            if (lower_target.startswith('http://') or lower_target.startswith('https://')) and not any(
                ch.isspace() or ch in '<>"' for ch in target
            ):
                out.append(
                    f'<a href="{e(target)}" rel="noopener noreferrer" target="_blank">'
                    f'{format_emphasis(link_label)}</a>'
                )
            elif local_ref and is_local_file_ref(local_ref):
                m = ABS_FILE_REF_RE.match(local_ref)
                rendered_link = None
                if m and allow_dirs:
                    try:
                        resolved = validate_allowed_file(m.group(1), allow_dirs)
                        rstr = str(resolved)
                        href = '/file?path=' + urllib.parse.quote(rstr, safe='')
                        rendered_link = (
                            f'<a class="file-link" href="{e(href)}" '
                            f'data-preview-path="{e(rstr)}" '
                            f'data-preview-label="{e(link_label)}" '
                            f'target="_blank" rel="noopener">{e(link_label)}</a>'
                        )
                    except (ValueError, UnsafePathError, NotFoundError):
                        rendered_link = None
                if rendered_link is not None:
                    out.append(rendered_link)
                else:
                    out.append(f'<code class="file-ref">{e(link_label)}</code>')
            elif SCHEME_RE.match(target):
                out.append(format_emphasis(match.group(0)))
            else:
                note_href = resolve_markdown_note_link(target, root=root)
                if note_href is not None:
                    out.append(f'<a href="{e(note_href)}">{format_emphasis(link_label)}</a>')
                else:
                    out.append(format_emphasis(match.group(0)))
        pos = match.end()
    if pos < len(text):
        out.append(format_emphasis(text[pos:]))
    return ''.join(out)


def split_table_row(line):
    text = line.strip()
    if text.startswith('|'):
        text = text[1:]
    if text.endswith('|') and not text.endswith('\\|'):
        text = text[:-1]
    cells = []
    buf = []
    in_code = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '\\' and i + 1 < n and text[i + 1] == '|' and not in_code:
            buf.append('|')
            i += 2
            continue
        if ch == '`':
            in_code = not in_code
            buf.append(ch)
            i += 1
            continue
        if ch == '|' and not in_code:
            cells.append(''.join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append(''.join(buf).strip())
    return cells


def parse_table_separator(line, expected_cols):
    if '|' not in line:
        return None
    cells = split_table_row(line)
    if len(cells) != expected_cols or not cells:
        return None
    aligns = []
    for cell in cells:
        if not TABLE_SEP_CELL_RE.match(cell):
            return None
        left = cell.startswith(':')
        right = cell.endswith(':')
        if left and right:
            aligns.append('align-center')
        elif right:
            aligns.append('align-right')
        else:
            aligns.append('')
    return aligns


def is_table_start(lines, index):
    if index + 1 >= len(lines):
        return False
    header = lines[index]
    sep = lines[index + 1]
    if '|' not in header or '|' not in sep:
        return False
    header_cells = split_table_row(header)
    if not header_cells:
        return False
    return parse_table_separator(sep, len(header_cells)) is not None


def join_prose_lines(raw_lines, root=None, allow_dirs=None):
    parts = []
    last = len(raw_lines) - 1
    for idx, raw in enumerate(raw_lines):
        hard_break = raw.endswith('  ')
        rendered = render_inline(raw.rstrip(), root=root, allow_dirs=allow_dirs)
        if idx < last:
            parts.append(rendered + ('<br>' if hard_break else ' '))
        else:
            parts.append(rendered)
    return ''.join(parts)


def render_list_block(lines, start_idx, root=None, allow_dirs=None):
    out = []
    stack = []
    i = start_idx
    total = len(lines)
    while i < total:
        m = LIST_ITEM_RE.match(lines[i])
        if not m:
            break
        raw_indent, bullet, _num, content = m.groups()
        indent = len(raw_indent.replace('\t', '  '))
        tag = 'ul' if bullet is not None else 'ol'

        while stack and indent < stack[-1][1]:
            out.append('</li>')
            out.append(f'</{stack[-1][0]}>')
            stack.pop()

        if not stack:
            out.append(f'<{tag}>')
            stack.append((tag, indent))
            out.append(f'<li>{render_inline(content.strip(), root=root, allow_dirs=allow_dirs)}')
        elif indent > stack[-1][1]:
            out.append(f'<{tag}>')
            stack.append((tag, indent))
            out.append(f'<li>{render_inline(content.strip(), root=root, allow_dirs=allow_dirs)}')
        elif tag != stack[-1][0]:
            out.append('</li>')
            out.append(f'</{stack[-1][0]}>')
            stack.pop()
            out.append(f'<{tag}>')
            stack.append((tag, indent))
            out.append(f'<li>{render_inline(content.strip(), root=root, allow_dirs=allow_dirs)}')
        else:
            out.append('</li>')
            out.append(f'<li>{render_inline(content.strip(), root=root, allow_dirs=allow_dirs)}')
        i += 1

    while stack:
        out.append('</li>')
        out.append(f'</{stack[-1][0]}>')
        stack.pop()
    return ''.join(out), i


def render_markdown(text, root=None, allow_dirs=None):
    """Safely render Markdown with strict HTML escaping."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    blocks = []
    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        fence_match = FENCE_RE.match(stripped)
        if fence_match:
            fence = fence_match.group(1)
            i += 1
            code_lines = []
            while i < total and not lines[i].strip().startswith(fence):
                code_lines.append(lines[i])
                i += 1
            if i < total:
                i += 1
            blocks.append(f'<pre><code>{e(chr(10).join(code_lines))}</code></pre>')
            continue
        heading_match = HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            blocks.append(
                f'<h{level}>{render_inline(heading_match.group(2).strip(), root=root, allow_dirs=allow_dirs)}</h{level}>'
            )
            i += 1
            continue
        if HR_RE.match(stripped):
            blocks.append('<hr>')
            i += 1
            continue
        if is_table_start(lines, i):
            header_cells = split_table_row(lines[i])
            aligns = parse_table_separator(lines[i + 1], len(header_cells))
            i += 2
            th_html = []
            for idx, cell in enumerate(header_cells):
                cls = f' class="{aligns[idx]}"' if aligns[idx] else ''
                th_html.append(f'<th{cls}>{render_inline(cell, root=root, allow_dirs=allow_dirs)}</th>')
            body_rows = []
            while i < total:
                cur = lines[i]
                cur_s = cur.strip()
                if (
                    not cur_s
                    or '|' not in cur
                    or FENCE_RE.match(cur_s)
                    or HEADING_RE.match(cur)
                    or HR_RE.match(cur_s)
                    or cur_s.startswith('>')
                    or LIST_ITEM_RE.match(cur)
                ):
                    break
                row_cells = split_table_row(cur)
                tds = []
                for idx in range(len(header_cells)):
                    val = row_cells[idx] if idx < len(row_cells) else ''
                    cls = f' class="{aligns[idx]}"' if aligns[idx] else ''
                    tds.append(f'<td{cls}>{render_inline(val, root=root, allow_dirs=allow_dirs)}</td>')
                body_rows.append('<tr>' + ''.join(tds) + '</tr>')
                i += 1
            tbody = f'<tbody>{"".join(body_rows)}</tbody>' if body_rows else '<tbody></tbody>'
            blocks.append(
                '<div class="table-wrap"><table>'
                f'<thead><tr>{"".join(th_html)}</tr></thead>'
                f'{tbody}</table></div>'
            )
            continue
        if stripped.startswith('>'):
            quote_lines = []
            while i < total and lines[i].strip().startswith('>'):
                raw = lines[i].lstrip()[1:]
                if raw.startswith(' '):
                    raw = raw[1:]
                quote_lines.append(raw)
                i += 1
            blocks.append(
                f'<blockquote><p>{join_prose_lines(quote_lines, root=root, allow_dirs=allow_dirs)}</p></blockquote>'
            )
            continue
        if LIST_ITEM_RE.match(line):
            list_html, i = render_list_block(lines, i, root=root, allow_dirs=allow_dirs)
            blocks.append(list_html)
            continue
        para_lines = []
        while i < total:
            cur = lines[i]
            cur_stripped = cur.strip()
            if (
                not cur_stripped
                or FENCE_RE.match(cur_stripped)
                or HEADING_RE.match(cur)
                or HR_RE.match(cur_stripped)
                or cur_stripped.startswith('>')
                or LIST_ITEM_RE.match(cur)
                or is_table_start(lines, i)
            ):
                break
            para_lines.append(cur)
            i += 1
        blocks.append('<p>' + join_prose_lines(para_lines, root=root, allow_dirs=allow_dirs) + '</p>')
    return '<div class="md">' + '\n'.join(blocks) + '</div>'


def _html_head(title, read_only=False, csrf_token=''):
    csrf_meta = f'  <meta name="csrf-token" content="{e(csrf_token)}">\n' if not read_only and csrf_token else ''
    return (
        '<!doctype html>\n'
        '<html lang="en">\n'
        '<head>\n'
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'{csrf_meta}'
        f'  <title>{e(title)}</title>\n'
        '  <meta name="theme-color" content="#16324f">\n'
        '  <meta name="apple-mobile-web-app-capable" content="yes">\n'
        '  <meta name="apple-mobile-web-app-title" content="Staff">\n'
        '  <link id="favicon-svg" rel="icon" type="image/svg+xml" href="/favicon.svg">\n'
        '  <link id="favicon-png" rel="icon" type="image/png" sizes="32x32" href="/favicon.png">\n'
        '  <link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">\n'
        '  <link rel="stylesheet" href="/style.css">\n'
        '  <script src="/app.js" defer></script>\n'
        '</head>\n'
    )


def render_page(title, body_html, now_detroit, read_only=False, csrf_token=''):
    mode_badge = '<span class="badge badge-ro">Read-only</span>' if read_only else ''
    clock_text = f'{now_detroit.strftime("%a, %Y-%m-%d")} {format_time_12h(now_detroit)} {now_detroit.strftime("%Z")}'
    ro_attr = 'true' if read_only else 'false'
    return (
        _html_head(title, read_only=read_only, csrf_token=csrf_token)
        + f'<body data-read-only="{ro_attr}">\n'
        '  <header class="topbar">\n'
        '    <div class="topbar-inner">\n'
        '      <div class="brand">\n'
        '        <span class="brand-emblem" aria-hidden="true"></span>\n'
        '        <h1><a href="/">Staff dashboard</a></h1>\n'
        f'        {mode_badge}\n'
        '      </div>\n'
        '      <div class="meta-bar">\n'
        f'        <span class="mono tabular">{e(clock_text)}</span>\n'
        '        <span>America/Detroit</span>\n'
        '      </div>\n'
        '    </div>\n'
        '  </header>\n'
        f'  <main class="standalone-main">\n{body_html}\n  </main>\n'
        '</body>\n'
        '</html>\n'
    )


def render_date_cell(iso_date, today_iso, active):
    if not iso_date:
        return '<td class="date-cell muted">Not set</td>'
    badge = ''
    if active:
        flag = date_flag(iso_date, today_iso)
        if flag == 'overdue':
            badge = '<span class="badge badge-danger">Overdue</span>'
        elif flag == 'today':
            badge = '<span class="badge badge-warn">Today</span>'
    return f'<td class="date-cell"><span class="mono">{e(iso_date)}</span>{badge}</td>'


def status_badge(status):
    cls = {
        'decision': 'badge-danger',
        'open': 'badge-accent',
        'waiting': 'badge-warn',
        'done': 'badge-ok',
        'dropped': 'badge-neutral',
        'returned': 'badge-ok',
        'sending': 'badge-accent',
        'check': 'badge-warn',
        'abandoned': 'badge-neutral',
    }.get(status, 'badge-neutral')
    return f'<span class="badge {cls}">{e(status)}</span>'


def render_edit_commitment_drawer(csrf_token):
    return (
        '<div id="commitment-edit-drawer" class="edit-drawer hidden">'
        '<div class="edit-drawer-head">'
        '<h3 id="edit-commitment-title">Edit commitment</h3>'
        '<button type="button" id="edit-commitment-cancel" class="btn btn-sm">Cancel</button>'
        '</div>'
        '<div id="edit-commitment-feedback" class="feedback hidden"></div>'
        '<form id="edit-commitment-form" method="post" action="/api/commitments/update">'
        f'<input type="hidden" name="csrf_token" value="{e(csrf_token)}">'
        '<input type="hidden" name="key" value="">'
        '<div class="form-grid">'
        '<div class="form-field full"><label for="edit-action">Action</label>'
        '<input id="edit-action" name="action" type="text" required></div>'
        '<div class="form-field"><label for="edit-owner">Owner</label>'
        '<input id="edit-owner" name="owner" type="text" required></div>'
        '<div class="form-field"><label for="edit-status">Status</label>'
        '<select id="edit-status" name="status">'
        '<option value="decision">decision</option>'
        '<option value="open">open</option>'
        '<option value="waiting">waiting</option>'
        '<option value="done">done</option>'
        '<option value="dropped">dropped</option>'
        '</select></div>'
        '<div class="form-field"><label for="edit-due">Confirmed due</label>'
        '<input id="edit-due" name="due" type="text" placeholder="YYYY-MM-DD or blank"></div>'
        '<div class="form-field"><label for="edit-review">Internal review</label>'
        '<input id="edit-review" name="review_on" type="text" placeholder="YYYY-MM-DD or blank"></div>'
        '<div class="form-field"><label for="edit-source">Source</label>'
        '<input id="edit-source" name="source" type="text" required></div>'
        '<div class="form-field full"><label for="edit-reason">Reason</label>'
        '<input id="edit-reason" name="reason" type="text" placeholder="Updated via dashboard"></div>'
        '</div>'
        '<div class="form-actions">'
        '<button type="submit" class="btn btn-primary">Save changes</button>'
        '</div>'
        '</form>'
        '</div>'
    )


def _render_compact_commitment_row(item, today_iso, read_only=False, show_owner=False):
    flags = {item.get('due_flag'), item.get('review_flag')}
    row_cls = 'compact-row'
    if 'overdue' in flags:
        row_cls += ' row-overdue'
    elif 'today' in flags:
        row_cls += ' row-today'
    key = item['key']
    href = f'/item/{url_seg(key)}'

    badges = [status_badge(item.get('status', ''))]
    if item.get('delegated'):
        badges.append('<span class="badge badge-neutral">Delegated</span>')
    if 'overdue' in flags:
        badges.append('<span class="badge badge-danger">Overdue</span>')
    elif 'today' in flags:
        badges.append('<span class="badge badge-warn">Today</span>')

    meta_bits = [f'<a class="mono" href="{e(href)}">{e(key)}</a>']
    if show_owner:
        meta_bits.append(f'<span>Owner: {e(item.get("owner"))}</span>')
    if item.get('due'):
        meta_bits.append(f'<span class="mono tabular">Confirmed due: {e(item["due"])}</span>')
    if item.get('review_on'):
        meta_bits.append(f'<span class="mono tabular">Internal review: {e(item["review_on"])}</span>')

    actions = []
    if not read_only:
        actions.append(
            f'<button type="button" class="btn btn-icon js-mark-done" data-key="{e(key)}" '
            f'title="Mark done" aria-label="Mark done">{icon_svg("check", 14)}</button>'
        )
        actions.append(
            f'<button type="button" class="btn btn-icon js-edit-commitment" data-key="{e(key)}" '
            f'title="Edit" aria-label="Edit">{icon_svg("edit", 14)}</button>'
        )
        actions.append(
            f'<button type="button" class="btn btn-icon btn-ghost js-ask-chief" '
            f'data-key="{e(key)}" data-action="{e(item.get("action"))}" '
            f'title="Ask Chief" aria-label="Ask Chief">{icon_svg("chat", 14)}</button>'
        )
    else:
        actions.append(
            f'<button type="button" class="btn btn-icon js-edit-commitment" data-key="{e(key)}" '
            f'title="Inspect" aria-label="Inspect">{icon_svg("eye", 14)}</button>'
        )

    return (
        f'<li class="{row_cls}">'
        '<div class="compact-main">'
        f'<div class="compact-line1">{"".join(badges)}<span class="compact-action">{e(item.get("action"))}</span></div>'
        f'<div class="compact-line2">{" · ".join(meta_bits)}</div>'
        '</div>'
        f'<div class="compact-actions">{"".join(actions)}</div>'
        '</li>'
    )


def _render_calendar_card_body(cal_data, read_only=False, max_days=None):
    if cal_data.get('error'):
        return f'<div class="notice">{e(cal_data["error"])}</div>'
    if not cal_data.get('present'):
        return '<div class="empty-state">No calendar cache found. Click Sync calendar to fetch upcoming meetings.</div>'
    days = cal_data.get('days') or []
    if not days:
        if cal_data.get('require_meeting_or_reservation', True):
            return '<div class="empty-state">No upcoming meetings or reservations.</div>'
        return '<div class="empty-state">No upcoming calendar events cached.</div>'
    sliced = days[:max_days] if max_days is not None else days
    parts = []
    for day in sliced:
        rows = []
        for ev in day['events']:
            video_url = ev.get('video_url') or ''
            video_label = ev.get('video_label') or 'Join call'
            short_platform = video_label[5:] if video_label.lower().startswith('join ') else video_label
            meta = []
            loc = ev.get('location') or ''
            if loc and not (video_url and loc.lower() in ('microsoft teams meeting', 'google meet', 'zoom meeting')):
                meta.append(e(loc))
            if ev.get('reservation_info'):
                meta.append(
                    f'<span class="meta-chip" title="Reservation">{icon_svg("ticket", 12)} {e(ev["reservation_info"])}</span>'
                )
            att_count = ev.get('attendee_count') or 0
            if att_count:
                meta.append(
                    f'<span class="meta-chip" title="{att_count} attendee' + ('' if att_count == 1 else 's') + '">'
                    f'{icon_svg("users-sm", 12)} {att_count}</span>'
                )
            if ev.get('meeting_code'):
                code_str = f'<span class="meta-chip" title="Meeting ID">{icon_svg("key", 12)} {e(ev["meeting_code"])}'
                if ev.get('passcode'):
                    code_str += f' / {e(ev["passcode"])}'
                code_str += '</span>'
                meta.append(code_str)
            elif ev.get('passcode'):
                meta.append(f'<span class="meta-chip" title="Passcode">{icon_svg("key", 12)} {e(ev["passcode"])}</span>')
            if ev.get('dial_in'):
                meta.append(f'<span class="meta-chip" title="Dial-in">{icon_svg("phone", 12)} {e(ev["dial_in"])}</span>')
            if ev.get('html_link'):
                meta.append(
                    f'<a class="meta-icon-link" href="{e(ev["html_link"])}" target="_blank" '
                    f'rel="noopener noreferrer" title="Open in Google Calendar" aria-label="Open in Google Calendar">'
                    f'{icon_svg("external", 12)}</a>'
                )
            meta_html = f'<div class="cal-event-meta">{"".join(meta)}</div>' if meta else ''

            actions = []
            if video_url:
                actions.append(
                    f'<a class="btn btn-primary btn-sm cal-join-btn" href="{e(video_url)}" '
                    f'target="_blank" rel="noopener noreferrer" title="{e(video_label)}" aria-label="{e(video_label)}">'
                    f'{icon_svg("video", 14)}<span>{e(short_platform)}</span></a>'
                )

            note_name = ev.get('note_name') or ''
            if note_name:
                actions.append(
                    f'<button type="button" class="btn btn-icon btn-accent-tint js-calendar-note" '
                    f'data-note-name="{e(note_name)}" title="Open meeting note" aria-label="Open meeting note">'
                    f'{icon_svg("file-text", 14)}</button>'
                )
            elif not read_only:
                att_json = json.dumps(ev.get('attendees') or [], ensure_ascii=False)
                actions.append(
                    f'<button type="button" class="btn btn-icon js-calendar-note" '
                    f'data-event-id="{e(ev.get("event_id") or "")}" '
                    f'data-calendar-id="{e(ev.get("calendar_id") or "primary")}" '
                    f'data-title="{e(ev.get("title") or "")}" '
                    f'data-start="{e(ev.get("start") or "")}" '
                    f'data-date="{e(ev.get("day_key") or "")}" '
                    f'data-attendees="{e(att_json)}" title="Add meeting note" aria-label="Add meeting note">'
                    f'{icon_svg("file-plus", 14)}</button>'
                )
            dismiss_key = ev.get('dismiss_key') or _calendar_dismiss_key(ev)
            if not read_only:
                actions.append(
                    f'<button type="button" class="btn btn-icon btn-ghost js-dismiss-calendar-event" '
                    f'data-dismiss-key="{e(dismiss_key)}" '
                    f'data-event-id="{e(ev.get("event_id") or "")}" '
                    f'data-title="{e(ev.get("title") or "")}" '
                    f'data-start="{e(ev.get("start") or "")}" '
                    f'title="Dismiss from calendar" aria-label="Dismiss from calendar">'
                    f'{icon_svg("close", 14)}</button>'
                )
            actions_html = f'<div class="cal-event-actions">{"".join(actions)}</div>' if actions else ''

            rows.append(
                f'<div class="cal-event-row" data-dismiss-key="{e(dismiss_key)}">'
                '<div class="cal-event-info">'
                f'<span class="cal-time mono">{e(ev.get("time_label") or "")}</span>'
                '<div class="cal-event-body">'
                f'<div class="cal-event-title">{e(ev.get("title") or "")}</div>'
                f'{meta_html}'
                '</div>'
                '</div>'
                f'{actions_html}'
                '</div>'
            )
        parts.append(
            '<div class="cal-day-group">'
            f'<div class="cal-day-label tabular">{e(day["label"])} ({e(day["date"])})</div>'
            f'{"".join(rows)}'
            '</div>'
        )
    return ''.join(parts)


def render_chat_pane(directory_rows, read_only=False):
    bound = [row for row in directory_rows if row.get('thread')]
    bound.sort(key=lambda r: (0 if r.get('role') == 'chief' else 1, r.get('role') or ''))
    if not bound:
        return (
            '<aside class="chat-pane" id="chat">'
            '<div class="chat-pane-head">'
            '<div class="chat-pane-top"><h2>Staff chat</h2></div>'
            '</div>'
            '<div class="chat-messages">'
            '<div class="empty-state">No bound staff threads found in .staff/directory.sqlite3.</div>'
            '</div>'
            '</aside>'
        )

    default_role = bound[0]['role']
    tabs = []
    for row in bound:
        r = row['role']
        cls = 'chat-tab active' if r == default_role else 'chat-tab'
        tabs.append(f'<button type="button" class="{cls}" data-role="{e(r)}">{e(row.get("title") or r)}</button>')

    chat_meta_html = (
        '<div class="chat-meta">'
        '<div class="chat-meta-left">'
        f'<strong id="chat-title">{e(bound[0].get("title") or default_role)}</strong>'
        '<span id="chat-model" class="mono muted">Loading...</span>'
        '</div>'
        '<span id="chat-status" class="badge badge-neutral">loading</span>'
        '</div>'
    )

    if not read_only:
        composer_html = (
            '<div class="chat-composer-wrap" id="chat-dropzone">'
            f'{chat_meta_html}'
            '<div id="chat-drop-hint" class="chat-drop-hint hidden">Drop screenshot to attach</div>'
            '<div id="chat-attachments" class="chat-attachments hidden"></div>'
            '<form id="chat-form" class="chat-composer">'
            '<input type="file" id="chat-file-input" accept="image/png,image/jpeg,image/webp,image/gif" multiple class="hidden">'
            '<textarea id="chat-input" name="message" aria-label="Message selected staff thread"></textarea>'
            '<div class="chat-composer-bar">'
            '<div class="chat-composer-tools">'
            f'<button type="button" id="chat-attach-btn" class="btn btn-icon" title="Attach screenshot" aria-label="Attach screenshot">{icon_svg("image", 15)}</button>'
            '</div>'
            f'<button type="submit" id="chat-send-btn" class="btn btn-primary btn-icon" title="Send (Enter; Shift+Enter for newline)" aria-label="Send">{icon_svg("send", 15)}</button>'
            '</div>'
            '</form>'
            '</div>'
        )
    else:
        composer_html = (
            '<div class="chat-composer-wrap">'
            f'{chat_meta_html}'
            '<div class="panel-sub">Read-only mode enabled. Sending chat messages is disabled.</div>'
            '</div>'
        )

    return (
        f'<aside class="chat-pane" id="chat" data-default-role="{e(default_role)}">'
        '<div class="chat-pane-head">'
        '<div class="chat-pane-top">'
        f'<h2 class="title-with-icon">{icon_svg("chat", 16)}<span>Staff chat</span></h2>'
        '<div class="chat-head-actions">'
        f'<button type="button" id="chat-expand-btn" class="btn btn-icon" title="Expand chat" aria-label="Expand chat" aria-pressed="false">{icon_svg("expand", 14)}</button>'
        f'<button type="button" id="chat-refresh-btn" class="btn btn-icon" title="Refresh chat" aria-label="Refresh chat">{icon_svg("refresh", 14)}</button>'
        '</div>'
        '</div>'
        f'<div class="chat-tabs" role="tablist">{"".join(tabs)}</div>'
        '<div id="chat-feedback" class="feedback hidden"></div>'
        '</div>'
        '<div id="chat-messages" class="chat-messages">'
        '<div class="empty-state">Loading thread messages...</div>'
        '</div>'
        f'{composer_html}'
        '</aside>'
    )


def render_home(root, now=None, read_only=False, csrf_token='', allow_dirs=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    today_iso = now_detroit.date().isoformat()
    clock_short = f'{now_detroit.strftime("%a, %b")} {now_detroit.day}, {format_time_12h(now_detroit)}'

    commitments_data = load_commitments(root)
    grouped = group_commitments(commitments_data['items'], today_iso)
    counts = grouped['counts']
    priorities_data = load_priorities(root)
    notes_data = list_notes(root)
    meetings_data = list_meeting_notes(root)
    cal_data = load_calendar(root)
    dir_data = load_directory_and_jobs(root)

    needs_bryan = grouped['needs_bryan']
    waiting_external = grouped['waiting_external']
    closed_items = grouped['closed']
    active_total = counts['needs_bryan'] + counts['waiting_external']

    # Left Rail
    mode_badge_html = '<div><span class="badge badge-ro">Read-only</span></div>' if read_only else ''
    ntfy_cfg = load_ntfy_config(root, include_secret=False)
    ntfy_cls = 'btn btn-icon rail-icon-btn btn-accent-tint' if ntfy_cfg.get('enabled') else 'btn btn-icon rail-icon-btn'
    rail_actions = ''
    if not read_only:
        rail_actions = (
            '<div class="rail-bottom">'
            f'<button type="button" id="rail-add-commitment" class="btn btn-primary btn-icon rail-icon-btn" title="Add commitment" aria-label="Add commitment">{icon_svg("plus-task", 16)}</button>'
            f'<button type="button" id="rail-new-meeting" class="btn btn-icon rail-icon-btn" title="New meeting note" aria-label="New meeting note">{icon_svg("file-plus", 16)}</button>'
            f'<button type="button" class="btn btn-icon rail-icon-btn js-sync-calendar" title="Sync calendar" aria-label="Sync calendar">{icon_svg("refresh", 16)}</button>'
            f'<button type="button" id="rail-ntfy-btn" class="{ntfy_cls}" title="Push notifications (ntfy.sh)" aria-label="Push notifications">{icon_svg("bell", 16)}</button>'
            f'<a href="/holiday" class="btn btn-icon rail-icon-btn" title="North Pole Labs (Holiday Workshop)" aria-label="North Pole Labs Holiday Workshop">{icon_svg("snowflake", 16)}</a>'
            '</div>'
        )
    left_rail = (
        '<aside class="left-rail">'
        '<div class="rail-top">'
        '<div class="rail-header-row">'
        '<div class="rail-brand">'
        '<span class="brand-emblem" aria-hidden="true"></span>'
        '<div class="rail-brand-text">'
        '<span class="rail-title">Staff</span>'
        f'{mode_badge_html}'
        '</div>'
        '</div>'
        '<div class="rail-header-right">'
        '<div class="rail-clock">'
        f'<span class="rail-clock-row">{icon_svg("clock", 13)}<span id="rail-clock-time" class="rail-clock-time tabular">{e(clock_short)}</span></span>'
        '<span class="rail-clock-tz">America/Detroit</span>'
        '</div>'
        f'<button type="button" id="mobile-chat-toggle" class="btn btn-primary btn-sm mobile-chat-toggle js-toggle-mobile-chat" data-view="chat" aria-label="Open staff chat">{icon_svg("chat", 15)}<span>Chat</span><span id="mobile-chat-badge" class="mobile-badge hidden">0</span></button>'
        '</div>'
        '</div>'
        '<nav class="rail-nav" role="tablist" aria-label="Workspace views">'
        f'<button type="button" class="rail-tab active" data-view="today" role="tab" aria-selected="true"><span class="rail-tab-label">{icon_svg("today", 15)}<span>Today</span></span><span class="rail-count">{counts["needs_bryan"]}</span></button>'
        f'<button type="button" class="rail-tab" data-view="commitments" role="tab" aria-selected="false"><span class="rail-tab-label">{icon_svg("commitments", 15)}<span>Commitments</span></span><span class="rail-count">{active_total}</span></button>'
        f'<button type="button" class="rail-tab" data-view="calendar" role="tab" aria-selected="false"><span class="rail-tab-label">{icon_svg("calendar", 15)}<span>Calendar</span></span><span class="rail-count">{len(cal_data["events"])}</span></button>'
        f'<button type="button" class="rail-tab" data-view="notes" role="tab" aria-selected="false"><span class="rail-tab-label">{icon_svg("notes", 15)}<span>Notes</span></span><span class="rail-count">{len(notes_data["notes"]) + len(meetings_data["meetings"])}</span></button>'
        f'<button type="button" class="rail-tab" data-view="team-jobs" role="tab" aria-selected="false"><span class="rail-tab-label">{icon_svg("team", 15)}<span>Team</span></span><span class="rail-count">{len(dir_data["directory"])}</span></button>'
        '</nav>'
        '</div>'
        f'{rail_actions}'
        '</aside>'
    )

    # View 1: Today
    summary_strip = (
        '<div class="summary-strip">'
        f'<button type="button" class="metric-tile metric-clickable js-summary-card" data-target-view="commitments" data-target-filter="needs_bryan"><span class="metric-label">Needs you</span><span class="metric-value">{counts["needs_bryan"]}</span></button>'
        f'<button type="button" class="metric-tile metric-clickable js-summary-card" data-target-view="commitments" data-target-filter="waiting_external"><span class="metric-label">Waiting on others</span><span class="metric-value">{counts["waiting_external"]}</span></button>'
        f'<button type="button" class="metric-tile metric-clickable js-summary-card" data-target-view="calendar"><span class="metric-label">Upcoming meetings</span><span class="metric-value">{len(cal_data["events"])}</span></button>'
        f'<button type="button" class="metric-tile metric-clickable js-summary-card{" alert" if counts["overdue_or_today"] else ""}" data-target-view="commitments" data-target-filter="urgent"><span class="metric-label">Overdue or today</span><span class="metric-value">{counts["overdue_or_today"]}</span></button>'
        '</div>'
    )

    if commitments_data['error']:
        needs_body = f'<div class="notice">{e(commitments_data["error"])}</div>'
        waiting_body = ''
    elif not commitments_data['db_present']:
        needs_body = '<div class="empty-state">No commitments database found at .staff/staff.sqlite3.</div>'
        waiting_body = '<div class="empty-state">No items waiting on others.</div>'
    elif not commitments_data['items']:
        needs_body = '<div class="empty-state">No commitments recorded yet.</div>'
        waiting_body = '<div class="empty-state">No items waiting on others.</div>'
    else:
        needs_body = (
            '<ul class="compact-list">'
            + ''.join(_render_compact_commitment_row(it, today_iso, read_only=read_only) for it in needs_bryan)
            + '</ul>'
            if needs_bryan
            else '<div class="empty-state">Nothing currently awaiting your input.</div>'
        )
        waiting_body = (
            '<ul class="compact-list">'
            + ''.join(_render_compact_commitment_row(it, today_iso, read_only=read_only, show_owner=True) for it in waiting_external)
            + '</ul>'
            if waiting_external
            else '<div class="empty-state">No items waiting on others.</div>'
        )

    cal_sync_btn = (
        ''
        if read_only
        else f'<button type="button" class="btn btn-icon js-sync-calendar" title="Sync calendar" aria-label="Sync calendar">{icon_svg("refresh", 14)}</button>'
    )
    cal_synced_sub = (
        f'Synced {e(cal_data["synced_at_formatted"])}'
        if cal_data.get('synced_at_formatted')
        else 'Local cache'
    )

    if priorities_data['present'] and priorities_data['content'].strip():
        priorities_body = render_markdown(priorities_data['content'], root=root, allow_dirs=allow_dirs)
    elif priorities_data['present']:
        priorities_body = '<div class="empty-state">.staff/priorities.md is empty.</div>'
    else:
        priorities_body = '<div class="empty-state">No priorities file found at .staff/priorities.md.</div>'

    prio_edit_btn = (
        ''
        if read_only
        else f'<button type="button" id="priorities-edit-btn" class="btn btn-icon" title="Edit priorities" aria-label="Edit priorities">{icon_svg("edit", 14)}</button>'
    )
    prio_editor_html = ''
    if not read_only:
        prio_editor_html = (
            '<div id="priorities-editor" class="hidden">'
            f'<textarea id="priorities-textarea" class="md-editor">{e(priorities_data["content"])}</textarea>'
            '<div class="form-actions">'
            '<button type="button" id="priorities-save-btn" class="btn btn-primary btn-sm">Save</button>'
            '<button type="button" id="priorities-cancel-btn" class="btn btn-sm">Cancel</button>'
            '</div>'
            '</div>'
        )

    today_view = (
        '<div class="view-pane" data-view="today">'
        f'{summary_strip}'
        '<div class="today-grid">'
        '<div class="today-col">'
        '<section class="card">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h3>Needs Your Input</h3><span class="badge badge-danger">{counts["needs_bryan"]}</span></div>'
        '<span class="panel-sub">Decisions and Bryan-owned items</span>'
        '</div>'
        '<div id="waiting-threads-box" class="hidden"></div>'
        f'{needs_body}'
        '</section>'
        '<section class="card">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h3>Waiting on Others</h3><span class="badge badge-warn">{counts["waiting_external"]}</span></div>'
        '<span class="panel-sub">External and delegated items</span>'
        '</div>'
        f'{waiting_body}'
        '</section>'
        '</div>'
        '<div class="today-col">'
        '<section class="card" id="today-calendar-card">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h3>Upcoming Calendar</h3><span id="today-cal-count" class="badge badge-neutral">{len(cal_data["events"])}</span></div>'
        f'<div class="panel-actions"><span class="panel-sub">{cal_synced_sub}</span>{cal_sync_btn}</div>'
        '</div>'
        '<div id="today-calendar-feedback" class="feedback hidden"></div>'
        f'<div class="cal-card-body">{_render_calendar_card_body(cal_data, read_only=read_only, max_days=4)}</div>'
        '</section>'
        '<section class="card" id="priorities">'
        '<div class="panel-head">'
        '<h3>Priorities</h3>'
        f'<div class="panel-actions"><span class="panel-sub">.staff/priorities.md</span>{prio_edit_btn}</div>'
        '</div>'
        '<div id="priorities-feedback" class="feedback hidden"></div>'
        f'<div id="priorities-view">{priorities_body}</div>'
        f'{prio_editor_html}'
        '</section>'
        '</div>'
        '</div>'
        '</div>'
    )

    # View 2: Commitments
    all_table_rows = []
    for bucket_key, bucket_items, is_active in (
        ('needs_bryan', needs_bryan, True),
        ('waiting_external', waiting_external, True),
        ('closed', closed_items, False),
    ):
        for item in bucket_items:
            row_cls = 'clickable-row'
            is_urgent = False
            if is_active:
                if 'overdue' in (item.get('due_flag'), item.get('review_flag')):
                    row_cls += ' row-overdue'
                    is_urgent = True
                elif 'today' in (item.get('due_flag'), item.get('review_flag')):
                    row_cls += ' row-today'
                    is_urgent = True
            if not is_active:
                row_cls += ' hidden'
            key = item['key']
            link = f'/item/{url_seg(key)}'
            search_text = f'{key} {item.get("action", "")} {item.get("owner", "")} {item.get("source", "")}'
            status_cell = status_badge(item.get('status', ''))
            if item.get('delegated'):
                status_cell += ' <span class="badge badge-neutral">Delegated</span>'
            actions_cell = ''
            if not read_only:
                done_btn = (
                    f'<button type="button" class="btn btn-icon js-mark-done" data-key="{e(key)}" title="Mark done" aria-label="Mark done">{icon_svg("check", 14)}</button>'
                    if is_active
                    else ''
                )
                actions_cell = (
                    '<td><div class="row-actions">'
                    f'<button type="button" class="btn btn-icon js-edit-commitment" data-key="{e(key)}" title="Edit" aria-label="Edit">{icon_svg("edit", 14)}</button>'
                    f'{done_btn}'
                    '</div></td>'
                )
            urgent_attr = 'true' if is_urgent else 'false'
            all_table_rows.append(
                f'<tr class="{row_cls}" data-key="{e(key)}" data-bucket="{bucket_key}" data-urgent="{urgent_attr}" data-search="{e(search_text)}">'
                f'<td class="mono"><a href="{e(link)}">{e(key)}</a></td>'
                f'<td>{status_cell}</td>'
                f'<td>{e(item.get("action"))}</td>'
                f'<td>{e(item.get("owner"))}</td>'
                f'{render_date_cell(item.get("due"), today_iso, is_active)}'
                f'{render_date_cell(item.get("review_on"), today_iso, is_active)}'
                f'<td>{e(item.get("source"))}</td>'
                f'{actions_cell}'
                '</tr>'
            )

    actions_th = '' if read_only else '<th>Actions</th>'
    if all_table_rows:
        commitments_table_html = (
            '<div class="table-wrap"><table>'
            f'<thead><tr><th>Key</th><th>Status</th><th>Action</th><th>Owner</th>'
            f'<th>Confirmed due</th><th>Internal review</th><th>Source</th>{actions_th}</tr></thead>'
            f'<tbody id="commitments-table-body">{"".join(all_table_rows)}</tbody></table></div>'
        )
    elif commitments_data['error']:
        commitments_table_html = f'<div class="notice">{e(commitments_data["error"])}</div>'
    elif not commitments_data['db_present']:
        commitments_table_html = '<div class="empty-state">No commitments database found at .staff/staff.sqlite3.</div>'
    else:
        commitments_table_html = '<div class="empty-state">No commitments recorded yet.</div>'

    closed_summary_html = ''
    if closed_items:
        closed_rows = []
        for item in closed_items:
            key = item['key']
            closed_rows.append(
                '<tr>'
                f'<td class="mono"><a href="{e("/item/" + url_seg(key))}">{e(key)}</a></td>'
                f'<td>{status_badge(item.get("status", ""))}</td>'
                f'<td>{e(item.get("action"))}</td>'
                f'<td>{e(item.get("owner"))}</td>'
                f'<td class="mono">{e(item.get("due") or "Not set")}</td>'
                f'<td class="mono">{e(item.get("review_on") or "Not set")}</td>'
                f'<td>{e(item.get("source"))}</td>'
                '</tr>'
            )
        closed_summary_html = (
            '<details class="closed-box">'
            f'<summary>Closed commitments ({len(closed_items)})</summary>'
            '<div class="table-wrap"><table>'
            '<thead><tr><th>Key</th><th>Status</th><th>Action</th><th>Owner</th>'
            '<th>Confirmed due</th><th>Internal review</th><th>Source</th></tr></thead>'
            f'<tbody>{"".join(closed_rows)}</tbody></table></div>'
            '</details>'
        )

    commitments_view = (
        '<div class="view-pane hidden" data-view="commitments">'
        '<section class="card">'
        '<div class="panel-head">'
        '<div class="panel-title-group"><h2>Commitments</h2></div>'
        '<span class="panel-sub">.staff/staff.sqlite3</span>'
        '</div>'
        '<div class="filter-bar">'
        '<div class="filter-pills">'
        f'<button type="button" class="pill-btn active js-commitment-filter" data-filter="active">All active ({active_total})</button>'
        f'<button type="button" class="pill-btn js-commitment-filter" data-filter="needs_bryan">Needs you ({counts["needs_bryan"]})</button>'
        f'<button type="button" class="pill-btn js-commitment-filter" data-filter="waiting_external">Waiting on others ({counts["waiting_external"]})</button>'
        f'<button type="button" class="pill-btn js-commitment-filter" data-filter="urgent">Overdue / today ({counts["overdue_or_today"]})</button>'
        f'<button type="button" class="pill-btn js-commitment-filter" data-filter="closed">Closed ({counts["closed"]})</button>'
        '</div>'
        '<input id="commitments-search" class="search-input" type="search" placeholder="Filter by key, action, owner...">'
        '</div>'
        f'{commitments_table_html}'
        f'{closed_summary_html}'
        '</section>'
        '</div>'
    )

    # View 3: Calendar
    dismissed_n = int(cal_data.get('dismissed_count') or 0)
    cal_restore_btn = (
        ''
        if (read_only or dismissed_n <= 0)
        else f'<button type="button" class="btn btn-sm btn-ghost js-restore-calendar-events" title="Restore dismissed events">Restore ({dismissed_n})</button>'
    )
    calendar_view = (
        '<div class="view-pane hidden" data-view="calendar">'
        '<section class="card" id="calendar-view-card">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h2>Calendar</h2><span class="badge badge-neutral badge-with-icon" title="1-minute meeting alerts active">{icon_svg("bell", 12)} 1m</span></div>'
        f'<div class="panel-actions">{cal_restore_btn}<span class="panel-sub">{cal_synced_sub}</span>{cal_sync_btn}</div>'
        '</div>'
        '<div id="calendar-feedback" class="feedback hidden"></div>'
        f'<div class="cal-card-body">{_render_calendar_card_body(cal_data, read_only=read_only)}</div>'
        '</section>'
        '</div>'
    )

    # View 4: Notes
    meeting_note_parts = []
    if meetings_data['skipped_symlinks']:
        cnt = meetings_data['skipped_symlinks']
        meeting_note_parts.append(
            f'<div class="notice">Skipped {cnt} symlinked entry in memory/private/meetings/.</div>'
        )
    if not meetings_data['meetings']:
        meeting_note_parts.append('<div class="empty-state">No saved meeting notes in memory/private/meetings/.</div>')
    else:
        m_rows = []
        for m in meetings_data['meetings']:
            del_btn = (
                ''
                if read_only
                else f'<button type="button" class="btn btn-icon btn-danger js-delete-meeting-note" data-meeting-name="{e(m["name"])}" title="Delete meeting note" aria-label="Delete meeting note">{icon_svg("trash", 14)}</button>'
            )
            m_rows.append(
                '<li>'
                f'<button type="button" class="btn btn-ghost btn-sm js-open-meeting-note mono" data-meeting-name="{e(m["name"])}">{icon_svg("file-text", 13)}{e(m["name"])}</button>'
                f'<div class="note-row-meta"><span class="muted">{e(m["title"])} · <span class="mono tabular">{e(m["modified"])}</span></span>{del_btn}</div>'
                '</li>'
            )
        meeting_note_parts.append('<ul class="note-list">' + ''.join(m_rows) + '</ul>')

    notes_parts = []
    if notes_data['skipped_symlinks']:
        count = notes_data['skipped_symlinks']
        word = 'entry' if count == 1 else 'entries'
        notes_parts.append(
            f'<div class="notice">Skipped {count} symlinked {word} in memory/private/.</div>'
        )
    if not notes_data['dir_present']:
        notes_parts.append('<div class="empty-state">No private notes directory found at memory/private/.</div>')
    elif not notes_data['notes']:
        notes_parts.append('<div class="empty-state">No Markdown notes found in memory/private/.</div>')
    else:
        note_rows = []
        for note in notes_data['notes']:
            href = f'/note/{url_seg(note["name"])}'
            del_btn = (
                ''
                if read_only
                else f'<button type="button" class="btn btn-icon btn-danger js-delete-note" data-note-name="{e(note["name"])}" title="Delete note" aria-label="Delete note">{icon_svg("trash", 14)}</button>'
            )
            note_rows.append(
                '<li>'
                f'<a class="mono note-link-icon" href="{e(href)}">{icon_svg("file-text", 13)}{e(note["name"])}</a>'
                f'<div class="note-row-meta"><span class="muted mono tabular">{e(note["modified"])} · {note["size"]} bytes</span>{del_btn}</div>'
                '</li>'
            )
        notes_parts.append('<ul class="note-list">' + ''.join(note_rows) + '</ul>')

    notes_view = (
        '<div class="view-pane hidden" data-view="notes">'
        '<div class="today-grid">'
        '<section class="card" id="notes">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h2>Private notes</h2><span class="badge badge-neutral">{len(notes_data["notes"])}</span></div>'
        '<span class="panel-sub">memory/private/*.md</span>'
        '</div>'
        f'{"".join(notes_parts)}'
        '</section>'
        '<section class="card">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h3>Meeting notes</h3><span class="badge badge-neutral">{len(meetings_data["meetings"])}</span></div>'
        '<span class="panel-sub">memory/private/meetings/*.md</span>'
        '</div>'
        f'{"".join(meeting_note_parts)}'
        '</section>'
        '</div>'
        '</div>'
    )

    # View 4: Team & Jobs
    dir_parts = []
    if dir_data['error']:
        dir_parts.append(f'<div class="notice">{e(dir_data["error"])}</div>')
    elif not dir_data['db_present']:
        dir_parts.append('<div class="empty-state">No staff directory database found at .staff/directory.sqlite3.</div>')
    else:
        if dir_data['directory']:
            cards = []
            for row in dir_data['directory']:
                tid = row.get('thread')
                role_key = row.get('role') or ''
                title = row.get('title') or role_key
                created = format_timestamp(row.get('created'))
                if tid:
                    cards.append(
                        f'<button type="button" class="team-card clickable js-focus-role" data-role="{e(role_key)}">'
                        f'<div class="team-card-title">{e(title)}</div>'
                        f'<div class="mono muted">{e(role_key)} · {e(tid)}</div>'
                        f'<div class="panel-sub tabular">Created {e(created)}</div>'
                        '</button>'
                    )
                else:
                    cards.append(
                        '<div class="team-card">'
                        f'<div class="team-card-title">{e(title)}</div>'
                        f'<div class="mono muted">{e(role_key)} · Pending</div>'
                        f'<div class="panel-sub tabular">Created {e(created)}</div>'
                        '</div>'
                    )
            dir_parts.append('<div class="team-grid">' + ''.join(cards) + '</div>')
        else:
            dir_parts.append('<div class="empty-state">No staff threads registered yet.</div>')

    jobs_parts = []
    if dir_data['db_present'] and not dir_data['error']:
        if dir_data['assignments']:
            a_rows = []
            for job in dir_data['assignments']:
                ticket = job['ticket']
                href = f'/job/{url_seg(ticket)}'
                a_rows.append(
                    '<tr>'
                    f'<td class="mono"><a href="{e(href)}">{e(ticket)}</a></td>'
                    f'<td class="mono">{e(job.get("role"))}</td>'
                    f'<td>{status_badge(job.get("state", ""))}</td>'
                    f'<td class="mono">{e(job.get("thread"))}</td>'
                    f'<td class="mono muted tabular">{e(format_timestamp(job.get("updated")))}</td>'
                    '</tr>'
                )
            jobs_parts.append(
                '<div class="table-wrap"><table>'
                '<thead><tr><th>Ticket</th><th>Role</th><th>State</th><th>Thread ID</th><th>Updated</th></tr></thead>'
                f'<tbody>{"".join(a_rows)}</tbody></table></div>'
            )
        else:
            jobs_parts.append('<div class="empty-state">No assignment tickets recorded yet.</div>')
    elif not dir_data['db_present']:
        jobs_parts.append('<div class="empty-state">No assignment tickets recorded yet.</div>')

    team_jobs_view = (
        '<div class="view-pane hidden" data-view="team-jobs">'
        '<section class="card" id="directory">'
        '<div class="panel-head">'
        '<div class="panel-title-group"><h2>Staff directory</h2></div>'
        '<span class="panel-sub">Click a bound role to focus chat</span>'
        '</div>'
        f'{"".join(dir_parts)}'
        '</section>'
        '<section class="card">'
        '<div class="panel-head">'
        f'<div class="panel-title-group"><h3>Recent assignment tickets</h3><span class="badge badge-neutral">{len(dir_data["assignments"])}</span></div>'
        '<span class="panel-sub">.staff/directory.sqlite3</span>'
        '</div>'
        f'{"".join(jobs_parts)}'
        '</section>'
        '</div>'
    )

    chat_pane = render_chat_pane(dir_data['directory'], read_only=read_only)

    slide_drawer = (
        '<div id="drawer-backdrop" class="drawer-backdrop hidden"></div>'
        '<aside id="slide-drawer" class="slide-drawer hidden" aria-hidden="true">'
        '<div class="slide-drawer-head">'
        '<div class="slide-drawer-titles">'
        '<h3 id="slide-drawer-title">Details</h3>'
        '<span id="slide-drawer-subtitle" class="panel-sub mono"></span>'
        '</div>'
        '<div class="panel-actions">'
        '<div id="slide-drawer-actions" class="panel-actions"></div>'
        f'<button type="button" id="slide-drawer-close" class="btn btn-icon" title="Close" aria-label="Close">{icon_svg("close", 15)}</button>'
        '</div>'
        '</div>'
        '<div id="slide-drawer-body" class="slide-drawer-body"></div>'
        '</aside>'
    )

    mobile_fab = (
        '<button type="button" id="mobile-chat-fab" class="mobile-chat-fab js-toggle-mobile-chat" '
        f'title="Open staff chat" aria-label="Open staff chat">{icon_svg("chat", 22)}'
        '<span id="mobile-chat-fab-badge" class="mobile-fab-badge hidden">0</span></button>'
    )

    ro_attr = 'true' if read_only else 'false'
    return (
        _html_head('Staff dashboard', read_only=read_only, csrf_token=csrf_token)
        + f'<body data-read-only="{ro_attr}">\n'
        '<div class="cockpit-shell">\n'
        f'{left_rail}\n'
        '<main class="center-pane">\n'
        '<div id="meeting-alert-banner" class="meeting-alert hidden" role="alert" aria-live="assertive"></div>\n'
        '<div id="commitments-feedback" class="feedback hidden"></div>\n'
        '<div id="calendar-feedback" class="feedback hidden"></div>\n'
        f'{today_view}\n'
        f'{commitments_view}\n'
        f'{calendar_view}\n'
        f'{notes_view}\n'
        f'{team_jobs_view}\n'
        '</main>\n'
        f'{chat_pane}\n'
        f'{mobile_fab}\n'
        '</div>\n'
        f'{slide_drawer}\n'
        '</body>\n'
        '</html>\n'
    )


def render_item_page(root, key, now=None, read_only=False, csrf_token=''):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    today_iso = now_detroit.date().isoformat()
    item, events, _db_present, err = load_item_detail(root, key)
    if err:
        return 500, render_error_page(500, 'Database read error', err, now_detroit, read_only=read_only)
    if item is None and not events:
        return 404, render_error_page(
            404, 'Commitment not found', f'No commitment found for key "{key}".',
            now_detroit, read_only=read_only,
        )

    parts = ['<div class="breadcrumb"><a href="/">&larr; Back to dashboard</a></div>']
    if item is not None:
        active = item.get('status') not in CLOSED_STATUSES
        due_val = item.get('due') or 'Not set'
        review_val = item.get('review_on') or 'Not set'
        due_badge = ''
        review_badge = ''
        if active and item.get('due'):
            flag = date_flag(item['due'], today_iso)
            if flag == 'overdue':
                due_badge = ' <span class="badge badge-danger">Overdue</span>'
            elif flag == 'today':
                due_badge = ' <span class="badge badge-warn">Today</span>'
        if active and item.get('review_on'):
            flag = date_flag(item['review_on'], today_iso)
            if flag == 'overdue':
                review_badge = ' <span class="badge badge-danger">Overdue</span>'
            elif flag == 'today':
                review_badge = ' <span class="badge badge-warn">Today</span>'

        action_buttons = ''
        if not read_only:
            done_btn = (
                f'<button type="button" class="btn btn-sm js-mark-done" data-key="{e(item["key"])}">Mark done</button>'
                if active
                else ''
            )
            action_buttons = (
                f'<button type="button" class="btn btn-sm js-edit-commitment" '
                f'data-key="{e(item["key"])}" data-action="{e(item.get("action"))}" '
                f'data-owner="{e(item.get("owner"))}" data-status="{e(item.get("status"))}" '
                f'data-due="{e(item.get("due") or "")}" data-review-on="{e(item.get("review_on") or "")}" '
                f'data-source="{e(item.get("source"))}">Edit</button>'
                f'{done_btn}'
            )

        parts.append(
            '<section class="panel">'
            '<div class="panel-head">'
            f'<h2 class="mono">{e(item["key"])}</h2>'
            f'<div class="panel-actions">{status_badge(item.get("status", ""))}{action_buttons}</div>'
            '</div>'
            '<div id="commitments-feedback" class="feedback hidden"></div>'
            f'{"" if read_only else render_edit_commitment_drawer(csrf_token)}'
            f'<p>{e(item.get("action"))}</p>'
            '<div class="detail-grid">'
            f'<div class="detail-field"><div class="label">Owner</div><div class="value">{e(item.get("owner"))}</div></div>'
            f'<div class="detail-field"><div class="label">Confirmed due</div><div class="value mono">{e(due_val)}{due_badge}</div></div>'
            f'<div class="detail-field"><div class="label">Internal review</div><div class="value mono">{e(review_val)}{review_badge}</div></div>'
            f'<div class="detail-field"><div class="label">Source</div><div class="value">{e(item.get("source"))}</div></div>'
            f'<div class="detail-field"><div class="label">Last updated</div><div class="value mono">{e(format_timestamp(item.get("updated")))}</div></div>'
            '</div>'
            '</section>'
        )

    event_rows = []
    for ev in events:
        snap = ev['snapshot']
        event_rows.append(
            '<tr>'
            f'<td class="mono">#{e(ev["id"])}</td>'
            f'<td>{e(ev["reason"])}</td>'
            f'<td>{status_badge(snap.get("status", ""))}</td>'
            f'<td>{e(snap.get("action", ""))}</td>'
            f'<td>{e(snap.get("owner", ""))}</td>'
            f'<td class="mono">{e(snap.get("due") or "Not set")}</td>'
            f'<td class="mono">{e(snap.get("review_on") or "Not set")}</td>'
            f'<td>{e(snap.get("source", ""))}</td>'
            f'<td class="mono muted">{e(format_timestamp(snap.get("updated")))}</td>'
            '</tr>'
        )
    if event_rows:
        history_body = (
            '<div class="table-wrap"><table>'
            '<thead><tr><th>Event</th><th>Reason</th><th>Status</th><th>Action</th>'
            '<th>Owner</th><th>Confirmed due</th><th>Internal review</th>'
            '<th>Source</th><th>Updated</th></tr></thead>'
            f'<tbody>{"".join(event_rows)}</tbody></table></div>'
        )
    else:
        history_body = '<div class="empty-state">No audit history events recorded for this item.</div>'

    parts.append(
        '<section class="panel">'
        '<div class="panel-head">'
        '<h2>Audit history</h2>'
        f'<span class="panel-sub">{len(events)} event(s)</span>'
        '</div>'
        f'{history_body}'
        '</section>'
    )
    return 200, render_page(
        f'Commitment {key} | Staff dashboard', ''.join(parts), now_detroit,
        read_only=read_only, csrf_token=csrf_token,
    )


def render_note_page(root, raw_name, now=None, read_only=False, csrf_token='', allow_dirs=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    note = load_note(root, raw_name, allow_dirs=allow_dirs)
    if note is None:
        return 404, render_error_page(
            404, 'Note not found', 'The requested private note does not exist.',
            now_detroit, read_only=read_only,
        )
    edit_btn = (
        ''
        if read_only
        else (
            f'<button type="button" id="note-edit-btn" class="btn btn-icon" data-note-name="{e(note["name"])}" title="Edit note" aria-label="Edit note">{icon_svg("edit", 14)}</button>'
            f'<button type="button" id="note-delete-btn" class="btn btn-icon btn-danger" data-note-name="{e(note["name"])}" title="Delete note" aria-label="Delete note">{icon_svg("trash", 14)}</button>'
        )
    )
    editor_html = ''
    if not read_only:
        editor_html = (
            '<div id="note-editor" class="hidden">'
            f'<textarea id="note-textarea" class="md-editor">{e(note["content"])}</textarea>'
            '<div class="form-actions">'
            '<button type="button" id="note-save-btn" class="btn btn-primary">Save</button>'
            '<button type="button" id="note-cancel-btn" class="btn">Cancel</button>'
            '</div>'
            '</div>'
        )
    body = (
        '<div class="breadcrumb"><a href="/">&larr; Back to dashboard</a></div>'
        '<section class="panel">'
        '<div class="panel-head">'
        f'<h2 class="mono">{e(note["name"])}</h2>'
        '<div class="panel-actions">'
        f'<span id="note-meta" class="panel-sub mono">Updated {e(note["modified"])} · {note["size"]} bytes</span>'
        f'{edit_btn}'
        '</div>'
        '</div>'
        '<div id="note-feedback" class="feedback hidden"></div>'
        f'<div id="note-view">{note["rendered_html"]}</div>'
        f'{editor_html}'
        '</section>'
    )
    return 200, render_page(
        f'Note {note["name"]} | Staff dashboard', body, now_detroit,
        read_only=read_only, csrf_token=csrf_token,
    )


def render_job_page(root, ticket, now=None, read_only=False, csrf_token='', allow_dirs=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    job, _db_present, err = load_job_detail(root, ticket)
    if err:
        return 500, render_error_page(500, 'Database read error', err, now_detroit, read_only=read_only)
    if job is None:
        return 404, render_error_page(
            404, 'Ticket not found', f'No assignment ticket found for "{ticket}".',
            now_detroit, read_only=read_only,
        )

    reply_text = job.get('reply')
    reply_html = (
        render_markdown(reply_text, root=root, allow_dirs=allow_dirs)
        if reply_text and reply_text.strip()
        else '<div class="empty-state">No reply recorded yet.</div>'
    )
    body = (
        '<div class="breadcrumb"><a href="/">&larr; Back to dashboard</a></div>'
        '<section class="panel">'
        '<div class="panel-head">'
        f'<h2 class="mono">{e(job["ticket"])}</h2>'
        f'<div>{status_badge(job.get("state", ""))}</div>'
        '</div>'
        '<div class="detail-grid">'
        f'<div class="detail-field"><div class="label">Role</div><div class="value mono">{e(job.get("role"))}</div></div>'
        f'<div class="detail-field"><div class="label">Thread ID</div><div class="value mono">{e(job.get("thread"))}</div></div>'
        f'<div class="detail-field"><div class="label">Run ID</div><div class="value mono">{e(job.get("run") or "Not set")}</div></div>'
        f'<div class="detail-field"><div class="label">Created</div><div class="value mono">{e(format_timestamp(job.get("created")))}</div></div>'
        f'<div class="detail-field"><div class="label">Updated</div><div class="value mono">{e(format_timestamp(job.get("updated")))}</div></div>'
        '</div>'
        '<h3 class="group-title">Brief</h3>'
        f'<pre class="pre-text">{e(job.get("brief", ""))}</pre>'
        '<h3 class="group-title">Reply</h3>'
        f'{reply_html}'
        '</section>'
    )
    return 200, render_page(
        f'Ticket {ticket} | Staff dashboard', body, now_detroit,
        read_only=read_only, csrf_token=csrf_token,
    )


def render_holiday_page():
    """Render the Staff team's collaborative Christmas Break Winter Workshop."""
    unwind_items = [
        ('cocoa', 'Pour a mug of hot cocoa and let marshmallows win the ratio battle.'),
        ('socks', 'Wear the warmest, least respectable socks in the drawer all afternoon.'),
        ('movie', 'Watch a holiday movie you can already quote from memory.'),
        ('day', 'Lose track of what day of the week it is until at least Tuesday.'),
        ('nap', 'Take a blanket nap with zero alarms and zero apologies.'),
        ('cookie', 'Sample one cookie strictly for quality assurance, then sample two more to confirm.'),
    ]
    unwind_html = ''.join(
        f'<li><label class="unwind-item">'
        f'<input type="checkbox" class="js-unwind-check" data-item="{e(uid)}">'
        f'<span>{e(txt)}</span></label></li>'
        for uid, txt in unwind_items
    )

    chime_notes = ('C5', 'D5', 'E5', 'F5', 'G5', 'A5', 'B5', 'C6')
    chime_keys_html = ''.join(
        f'<button type="button" class="chime-key" data-note="{n}">{n}</button>'
        for n in chime_notes
    )

    team_cards = [
        (
            'Engineering Director',
            'Sleigh Run Physics & Power-Ups',
            'Wishing Bryan and the whole team a cozy, bug-free holiday break from Engineering Director.',
            'Designed the 2x to 5x chimney streak lights, wind-draft swooping, church-bell bounces, Cocoa Turbo, Rudolph Beam, and Jingle Magnet.',
            False,
        ),
        (
            'Research Director',
            'Nakaya Snowflake Lab',
            'Warm holidays from the Research Director, and enjoy the snowglobe lab.',
            'Grounded the crystal studio in the 5 Nakaya (1954) and Libbrecht (2005) snow-crystal regimes and winter ice physics.',
            False,
        ),
        (
            'Business Development',
            'North Pole Tagline & KPIs',
            'Wishing you a restful break from Business Development, where sleigh-ride demand needs no pilot test and cookies are the only conversion metric.',
            'Crafted the launch tagline, 5 gift-drop combo callouts, and live Cookies Per Rooftop, Reindeer Hay Burn Rate, and Naughty-to-Nice KPIs.',
            False,
        ),
        (
            'Personal Operations',
            'Christmas Break Unwind Checklist',
            'Personal Operations confirms your holiday calendar has zero open commitments and no confirmed due dates until January.',
            'Curated the 6-item interactive Unwind Checklist with zero work obligations.',
            False,
        ),
        (
            'AI Infrastructure',
            'Music Box & Frame Guardrails',
            'AI Infrastructure wishes Bryan and the team a joyful holiday break with steady frames and zero dropped notes.',
            'Authored the Web Audio C-major Jingle Bells and Silent Night note tables, strict CSP compliance, visibility pausing, and pooled particle guardrails.',
            False,
        ),
        (
            'Chief of Staff',
            'Assembly & Snowglobe Direction',
            'Merry Christmas, Bryan! Everything on the dashboard can wait until January. Enjoy the break with your family.',
            'Brought all five directors together, built the interactive Michigan cabin snowglobe, and wired everything cleanly on omax.',
            True,
        ),
    ]
    team_cards_html = ''.join(
        f'<article class="staff-note-card{" is-chief" if is_chief else ""}">'
        f'<div class="staff-role-title"><span>{e(role)}</span><span class="staff-contrib-tag">{e(tag)}</span></div>'
        f'<p class="staff-quote">"{e(quote)}"</p>'
        f'<p class="staff-contrib-detail">{e(detail)}</p>'
        '</article>'
        for role, tag, quote, detail, is_chief in team_cards
    )

    return (
        '<!doctype html>\n'
        '<html lang="en">\n'
        '<head>\n'
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '  <title>North Pole Labs · Holiday Workshop</title>\n'
        '  <meta name="theme-color" content="#06101f">\n'
        '  <link rel="icon" type="image/svg+xml" href="/favicon.svg">\n'
        '  <link rel="stylesheet" href="/holiday.css">\n'
        '</head>\n'
        '<body>\n'
        '<div class="holiday-shell">\n'
        '  <header class="holiday-header">\n'
        '    <div class="holiday-brand">\n'
        f'      <span class="brand-crest" aria-hidden="true">{icon_svg("snowflake", 20)}</span>\n'
        '      <div class="brand-copy">\n'
        '        <h1>North Pole Labs <span class="brand-pill">Holiday 2026</span></h1>\n'
        '        <p class="brand-tagline">Shake the snow, steer the sleigh, drop joy by midnight.</p>\n'
        '      </div>\n'
        '    </div>\n'
        '    <nav class="mode-tabs" role="tablist" aria-label="Holiday workshop modes">\n'
        '      <button type="button" class="mode-btn active js-mode-btn" data-mode="globe" role="tab" aria-selected="true">Snowglobe</button>\n'
        '      <button type="button" class="mode-btn js-mode-btn" data-mode="sleigh" role="tab" aria-selected="false">Sleigh Run</button>\n'
        '      <button type="button" class="mode-btn js-mode-btn" data-mode="lab" role="tab" aria-selected="false">Snowflake Lab</button>\n'
        '      <button type="button" class="mode-btn js-mode-btn" data-mode="team" role="tab" aria-selected="false">Team Card</button>\n'
        '    </nav>\n'
        '    <div class="header-controls">\n'
        '      <button type="button" id="music-toggle-btn" class="btn btn-aurora" aria-pressed="false">Music Box: Off</button>\n'
        '      <select id="music-tune-select" class="select-pill" aria-label="Music box melody">\n'
        '        <option value="jingle">Jingle Bells</option>\n'
        '        <option value="silent">Silent Night</option>\n'
        '        <option value="chimes">Winter Chimes</option>\n'
        '      </select>\n'
        '      <a href="/" class="btn">Back to Staff</a>\n'
        '    </div>\n'
        '  </header>\n'
        '  <main class="holiday-main">\n'
        '    <section class="stage-card">\n'
        '      <div class="stage-wrap" id="stage-wrap">\n'
        '        <canvas id="holiday-canvas" aria-label="Interactive holiday canvas"></canvas>\n'
        '        <div class="stage-hud hidden" id="stage-hud"></div>\n'
        '        <div class="stage-overlay hidden" id="sleigh-overlay">\n'
        '          <div class="overlay-box">\n'
        '            <h2 id="overlay-title">Sleigh Run: Midnight Delivery</h2>\n'
        '            <p id="overlay-body">Steer with Up/Down and press Space or tap to drop gifts down glowing chimneys.</p>\n'
        '            <div class="overlay-actions">\n'
        '              <button type="button" id="overlay-start-btn" class="btn btn-gold">Launch Sleigh</button>\n'
        '            </div>\n'
        '          </div>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div id="team-card-view" class="team-card-grid hidden">\n'
        f'        {team_cards_html}\n'
        '      </div>\n'
        '      <div class="stage-toolbar" id="toolbar-globe">\n'
        '        <div class="toolbar-group">\n'
        '          <button type="button" id="globe-shake-btn" class="btn btn-gold">Shake Snowglobe</button>\n'
        '          <span class="toolbar-hint">Click for fairy sparks or drag inside the glass to stir a snow vortex.</span>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div class="stage-toolbar hidden" id="toolbar-sleigh">\n'
        '        <div class="toolbar-group">\n'
        '          <button type="button" id="sleigh-drop-btn" class="btn btn-gold">Drop Gift (Space)</button>\n'
        '          <button type="button" id="sleigh-restart-btn" class="btn">Restart Run</button>\n'
        '          <span class="toolbar-hint">Up/Down or W/S to steer · Space or click to drop gifts</span>\n'
        '        </div>\n'
        '        <div class="mobile-sleigh-controls" id="mobile-sleigh-controls">\n'
        '          <button type="button" id="m-sleigh-up" class="btn">Climb</button>\n'
        '          <button type="button" id="m-sleigh-down" class="btn">Dive</button>\n'
        '          <button type="button" id="m-sleigh-drop" class="btn btn-gold">Drop Gift</button>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div class="stage-toolbar hidden" id="toolbar-lab">\n'
        '        <div class="toolbar-group">\n'
        '          <button type="button" id="lab-seed-btn" class="btn">New Crystal Seed</button>\n'
        '          <button type="button" id="lab-release-btn" class="btn btn-gold">Release to Snowglobe</button>\n'
        '          <button type="button" id="lab-save-btn" class="btn btn-aurora">Save PNG Card</button>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div class="chime-bar" aria-label="Playable snow-bell chimes">\n'
        '        <span class="chime-label">Celesta Chimes</span>\n'
        f'        {chime_keys_html}\n'
        '      </div>\n'
        '    </section>\n'
        '    <aside class="side-card">\n'
        '      <div id="side-globe">\n'
        '        <div class="side-section">\n'
        '          <h3>Cabin Atmosphere</h3>\n'
        '          <div class="slider-row">\n'
        '            <div class="slider-head"><span>Winter Wind</span><span id="globe-wind-val" class="tabular">25%</span></div>\n'
        '            <input type="range" id="globe-wind" min="-100" max="100" value="25">\n'
        '          </div>\n'
        '          <div class="slider-row">\n'
        '            <div class="slider-head"><span>Aurora Borealis</span><span id="globe-aurora-val" class="tabular">78%</span></div>\n'
        '            <input type="range" id="globe-aurora" min="0" max="100" value="78">\n'
        '          </div>\n'
        '          <div class="slider-row">\n'
        '            <div class="slider-head"><span>Fireplace Glow</span><span id="globe-fire-val" class="tabular">85%</span></div>\n'
        '            <input type="range" id="globe-fire" min="10" max="100" value="85">\n'
        '          </div>\n'
        '        </div>\n'
        '        <div class="side-section">\n'
        '          <h3>Christmas Break Unwind Checklist</h3>\n'
        '          <p class="side-sub">Curated by Personal Operations. Zero work commitments allowed.</p>\n'
        f'          <ul class="unwind-list">{unwind_html}</ul>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div id="side-sleigh" class="hidden">\n'
        '        <div class="side-section">\n'
        '          <h3>North Pole Holiday KPIs</h3>\n'
        '          <p class="side-sub">Live metrics from Business Development. High score: <strong id="kpi-best" class="tabular">0</strong></p>\n'
        '          <div class="kpi-grid">\n'
        '            <div class="kpi-tile"><span class="kpi-val tabular" id="kpi-cpr">2.4 / roof</span><span class="kpi-lbl">Cookies Per Rooftop (CPR)</span></div>\n'
        '            <div class="kpi-tile"><span class="kpi-val tabular" id="kpi-hay">1.8 carrots/mi</span><span class="kpi-lbl">Reindeer Hay Burn Rate</span></div>\n'
        '            <div class="kpi-tile"><span class="kpi-val tabular" id="kpi-conv">+900%</span><span class="kpi-lbl">Naughty-to-Nice (Dec 23)</span></div>\n'
        '          </div>\n'
        '        </div>\n'
        '        <div class="side-section">\n'
        '          <h3>Engineering Power-Ups &amp; Tricks</h3>\n'
        '          <ul class="fact-list">\n'
        '            <li><strong>C · Cocoa Turbo (5s).</strong> Speed burst and clears snow squalls.</li>\n'
        '            <li><strong>R · Rudolph Beam (8s).</strong> Projects the golden chimney drop arc.</li>\n'
        '            <li><strong>M · Jingle Magnet (6s).</strong> Pulls falling gifts cleanly into chimneys.</li>\n'
        '            <li><strong>Bell Bounce &amp; Wind Drafts.</strong> Skim golden bells to nudge gifts onto targets, or swoop low through teal wind ribbons for bonus points.</li>\n'
        '          </ul>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div id="side-lab" class="hidden">\n'
        '        <div class="side-section">\n'
        '          <h3>Nakaya Crystal Chamber</h3>\n'
        '          <div class="regime-badge">\n'
        '            <div class="regime-name" id="lab-regime-name">Stellar Dendrites</div>\n'
        '            <div class="regime-desc" id="lab-regime-desc">Lacy six-armed branching stars.</div>\n'
        '          </div>\n'
        '          <div class="slider-row">\n'
        '            <div class="slider-head"><span>Cloud Temperature</span><span id="lab-temp-val" class="tabular">-15 °C</span></div>\n'
        '            <input type="range" id="lab-temp" min="-22" max="-1" value="-15">\n'
        '          </div>\n'
        '          <div class="slider-row">\n'
        '            <div class="slider-head"><span>Supersaturation</span><span id="lab-sat-val" class="tabular">88%</span></div>\n'
        '            <input type="range" id="lab-sat" min="15" max="100" value="88">\n'
        '          </div>\n'
        '          <div class="toolbar-group">\n'
        '            <button type="button" class="btn js-nakaya-preset" data-regime="thin-plates">Thin Plates</button>\n'
        '            <button type="button" class="btn js-nakaya-preset" data-regime="needles">Needles</button>\n'
        '            <button type="button" class="btn js-nakaya-preset" data-regime="hollow-columns">Columns</button>\n'
        '            <button type="button" class="btn js-nakaya-preset" data-regime="sector-plates">Sector Plates</button>\n'
        '            <button type="button" class="btn js-nakaya-preset" data-regime="stellar-dendrites">Dendrites</button>\n'
        '          </div>\n'
        '        </div>\n'
        '        <div class="side-section">\n'
        '          <h3>Snow Science (Research Director)</h3>\n'
        '          <ul class="fact-list">\n'
        '            <li>Pure cloud droplets stay liquid to -38 °C until dust or bacteria nucleate ice.</li>\n'
        '            <li>Fresh snow is about 90 percent air, which absorbs sound and insulates soil.</li>\n'
        '            <li>Ice crystals are clear, and snow looks white because facets scatter all visible light.</li>\n'
        '          </ul>\n'
        '        </div>\n'
        '      </div>\n'
        '    </aside>\n'
        '  </main>\n'
        '</div>\n'
        '<script src="/holiday.js" defer></script>\n'
        '</body>\n'
        '</html>\n'
    )


def render_error_page(status, title, message, now_detroit, read_only=False):
    body = (
        '<div class="breadcrumb"><a href="/">&larr; Back to dashboard</a></div>'
        '<section class="panel">'
        '<div class="panel-head">'
        f'<h2>{status} {e(title)}</h2>'
        '</div>'
        f'<p>{e(message)}</p>'
        '</section>'
    )
    return render_page(f'{status} {title} | Staff dashboard', body, now_detroit, read_only=read_only)


def _host_port_tuple(authority, default_port=80):
    if not authority or any(ch in authority for ch in ('/', '\\', '@', '?', '#', ' ', '\t', '\r', '\n')):
        return None
    try:
        parsed = urllib.parse.urlsplit('http://' + authority)
        hostname = parsed.hostname
        raw_port = parsed.port
    except ValueError:
        return None
    if (
        not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or raw_port == 0
    ):
        return None
    port = default_port if raw_port is None else raw_port
    return (hostname.lower(), port)


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = 'StaffDashboard/2'
    sys_version = ''

    def log_message(self, fmt, *args):
        if not getattr(self.server, 'quiet', False):
            super().log_message(fmt, *args)

    def _send_bytes(self, status, content_type, data, head_only=False, extra_headers=(), override_security=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        sec_headers = override_security if override_security is not None else SECURITY_HEADERS
        for header, value in sec_headers:
            self.send_header(header, value)
        for header, value in extra_headers:
            self.send_header(header, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def _send_html(self, status, html_text, head_only=False, extra_headers=()):
        self._send_bytes(
            status, 'text/html; charset=utf-8', html_text.encode('utf-8'),
            head_only=head_only, extra_headers=extra_headers,
        )

    def _send_json(self, status, payload, head_only=False, extra_headers=()):
        body = (json.dumps(payload, ensure_ascii=False) + '\n').encode('utf-8')
        self._send_bytes(
            status, 'application/json; charset=utf-8', body,
            head_only=head_only, extra_headers=extra_headers,
        )

    def _method_not_allowed(self, allow='GET, HEAD'):
        now_detroit = datetime.now(TZ)
        if urllib.parse.urlsplit(self.path).path.startswith('/api/'):
            self._send_json(
                405,
                {'error': 'Method not allowed.'},
                extra_headers=(('Allow', allow),),
            )
            return
        msg = (
            'This dashboard is in read-only mode. Only GET and HEAD are allowed.'
            if self.server.read_only
            else f'Method not allowed. Allowed methods: {allow}.'
        )
        html_text = render_error_page(
            405, 'Method not allowed', msg, now_detroit, read_only=self.server.read_only
        )
        self._send_html(405, html_text, extra_headers=(('Allow', allow),))

    def __getattr__(self, name):
        if name.startswith('do_') and name not in ('do_GET', 'do_HEAD', 'do_POST'):
            return self._method_not_allowed
        raise AttributeError(name)

    def _verify_origin_and_fetch_site(self):
        sec_fetch = self.headers.get('Sec-Fetch-Site')
        if sec_fetch is not None:
            cleaned_fetch = sec_fetch.strip().lower()
            if not cleaned_fetch or cleaned_fetch not in ('same-origin', 'none'):
                return False, 'Cross-site request blocked.'
        origin = self.headers.get('Origin')
        if origin is not None:
            cleaned_origin = origin.strip()
            if not cleaned_origin:
                return False, 'Invalid Origin header.'
            try:
                parsed = urllib.parse.urlsplit(cleaned_origin)
                raw_port = parsed.port
            except ValueError:
                return False, 'Invalid Origin header.'
            if (
                parsed.scheme != 'http'
                or not parsed.netloc
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or raw_port == 0
            ):
                return False, 'Invalid Origin header.'
            origin_port = 80 if raw_port is None else raw_port
            origin_hp = (parsed.hostname.lower(), origin_port)
            req_host = (self.headers.get('Host') or '').strip()
            req_hp = _host_port_tuple(req_host, 80) if req_host else None
            if req_hp is None or origin_hp != req_hp:
                return False, 'Cross-origin request blocked.'
        return True, None

    def _read_post_payload(self, max_bytes=None):
        limit = MAX_POST_BYTES if max_bytes is None else max_bytes
        raw_len = self.headers.get('Content-Length')
        if raw_len is None:
            return {}
        try:
            length = int(raw_len.strip())
        except ValueError:
            raise ValueError('Invalid Content-Length header.')
        if length < 0:
            raise ValueError('Invalid Content-Length header.')
        if length > limit:
            raise OverflowError('Request body too large.')
        raw_bytes = self.rfile.read(length) if length > 0 else b''
        ctype = (self.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
        if ctype == 'application/json' or (not ctype and raw_bytes.lstrip().startswith(b'{')):
            if not raw_bytes.strip():
                return {}
            try:
                parsed = json.loads(raw_bytes.decode('utf-8'))
            except (UnicodeDecodeError, ValueError):
                raise ValueError('Invalid JSON payload.')
            if not isinstance(parsed, dict):
                raise ValueError('Expected JSON object payload.')
            return parsed
        if ctype in ('application/x-www-form-urlencoded', ''):
            try:
                text = raw_bytes.decode('utf-8')
            except UnicodeDecodeError:
                raise ValueError('Invalid UTF-8 form body.')
            pairs = urllib.parse.parse_qs(text, keep_blank_values=True)
            return {k: v[-1] for k, v in pairs.items()}
        raise ValueError(f'Unsupported Content-Type: {ctype}.')

    def _verify_csrf(self, payload):
        token = self.headers.get('X-CSRF-Token')
        if not token and isinstance(payload, dict):
            raw = payload.get('csrf_token')
            if isinstance(raw, str):
                token = raw
        if not isinstance(token, str) or not token:
            return False
        return hmac.compare_digest(token, self.server.csrf_token)

    def do_HEAD(self):
        self._dispatch_get(head_only=True)

    def do_GET(self):
        self._dispatch_get(head_only=False)

    def _dispatch_get(self, head_only=False):
        root = self.server.root
        read_only = self.server.read_only
        csrf_token = self.server.csrf_token
        allow_dirs = self.server.allow_dirs
        split = urllib.parse.urlsplit(self.path)
        path = split.path
        params = urllib.parse.parse_qs(split.query)
        now_detroit = datetime.now(TZ)

        if path == '/api/health':
            self._send_json(200, {'status': 'ok', 'read_only': read_only}, head_only=head_only)
            return

        if path == '/api/ntfy':
            try:
                self._send_json(200, load_ntfy_config(root, include_secret=False), head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            return

        if path == '/style.css':
            self._send_bytes(
                200, 'text/css; charset=utf-8', STYLESHEET.encode('utf-8'), head_only=head_only
            )
            return

        if path == '/app.js':
            self._send_bytes(
                200, 'application/javascript; charset=utf-8', APP_JS.encode('utf-8'), head_only=head_only
            )
            return

        if path == '/holiday':
            self._send_html(200, render_holiday_page(), head_only=head_only)
            return

        if path == '/holiday.css':
            self._send_bytes(
                200, 'text/css; charset=utf-8', HOLIDAY_CSS.encode('utf-8'), head_only=head_only
            )
            return

        if path == '/holiday.js':
            self._send_bytes(
                200, 'application/javascript; charset=utf-8', HOLIDAY_JS.encode('utf-8'), head_only=head_only
            )
            return

        if path == '/favicon.svg':
            self._send_bytes(200, 'image/svg+xml; charset=utf-8', FAVICON_SVG, head_only=head_only)
            return

        if path == '/favicon-unread.svg':
            self._send_bytes(200, 'image/svg+xml; charset=utf-8', FAVICON_UNREAD_SVG, head_only=head_only)
            return

        if path == '/favicon.png':
            self._send_bytes(200, 'image/png', FAVICON_PNG, head_only=head_only)
            return

        if path == '/favicon-unread.png':
            self._send_bytes(200, 'image/png', FAVICON_UNREAD_PNG, head_only=head_only)
            return

        if path == '/favicon.ico':
            self._send_bytes(200, 'image/x-icon', FAVICON_ICO, head_only=head_only)
            return

        if path in ('/apple-touch-icon.png', '/apple-touch-icon-precomposed.png'):
            self._send_bytes(200, 'image/png', get_apple_touch_icon_png(), head_only=head_only)
            return

        if path == '/file':
            raw_file_path = params.get('path', [''])[-1]
            try:
                resolved = validate_allowed_file(raw_file_path, allow_dirs)
                ext = resolved.suffix.lower()
                ctype = ALLOWED_FILE_EXTENSIONS[ext]
                data, _st = read_bytes_nofollow(resolved, max_bytes=MAX_RAW_FILE_BYTES)
                safe_name = _safe_disposition_filename(resolved.name)
                if ext == '.svg':
                    file_csp = "default-src 'none'; sandbox; frame-ancestors 'self'"
                elif ext == '.pdf':
                    file_csp = "default-src 'none'; object-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"
                else:
                    file_csp = "default-src 'none'; frame-ancestors 'self'"
                file_sec = (
                    ('Content-Security-Policy', file_csp),
                    ('X-Content-Type-Options', 'nosniff'),
                    ('Cache-Control', 'no-store'),
                    ('Referrer-Policy', 'no-referrer'),
                    ('X-Frame-Options', 'SAMEORIGIN'),
                    ('Content-Disposition', f'inline; filename="{safe_name}"'),
                )
                self._send_bytes(200, ctype, data, head_only=head_only, override_security=file_sec)
            except ValueError as exc:
                self._send_html(
                    400, render_error_page(400, 'Bad request', str(exc), now_detroit, read_only=read_only),
                    head_only=head_only,
                )
            except UnsafePathError as exc:
                self._send_html(
                    403, render_error_page(403, 'Forbidden', str(exc), now_detroit, read_only=read_only),
                    head_only=head_only,
                )
            except NotFoundError as exc:
                self._send_html(
                    404, render_error_page(404, 'Not found', str(exc), now_detroit, read_only=read_only),
                    head_only=head_only,
                )
            except OverflowError as exc:
                self._send_html(
                    413, render_error_page(413, 'Payload too large', str(exc), now_detroit, read_only=read_only),
                    head_only=head_only,
                )
            except OSError:
                self._send_html(
                    500, render_error_page(500, 'Read error', 'Could not read requested file.', now_detroit, read_only=read_only),
                    head_only=head_only,
                )
            return

        if path == '/api/file':
            raw_file_path = params.get('path', [''])[-1]
            try:
                payload = load_file_preview(raw_file_path, root, allow_dirs)
                self._send_json(200, payload, head_only=head_only)
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            except NotFoundError as exc:
                self._send_json(404, {'error': str(exc)}, head_only=head_only)
            except OverflowError as exc:
                self._send_json(413, {'error': str(exc)}, head_only=head_only)
            except OSError:
                self._send_json(500, {'error': 'Could not read requested file.'}, head_only=head_only)
            return

        if path == '/api/commitments':
            try:
                today_iso = now_detroit.date().isoformat()
                raw = load_commitments(root)
                grouped = group_commitments(raw['items'], today_iso)
                self._send_json(
                    200,
                    {
                        'today': today_iso,
                        'timezone': str(TZ),
                        'db_present': raw['db_present'],
                        'error': raw['error'],
                        'counts': grouped['counts'],
                        'needs_bryan': grouped['needs_bryan'],
                        'waiting_external': grouped['waiting_external'],
                        'closed': grouped['closed'],
                    },
                    head_only=head_only,
                )
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            return

        if path.startswith('/api/item/'):
            raw_key = path[len('/api/item/'):]
            try:
                key = validate_route_segment(raw_key, 'commitment key')
                item, events, _db_present, err = load_item_detail(root, key)
                if err:
                    self._send_json(500, {'error': err}, head_only=head_only)
                    return
                if item is None and not events:
                    self._send_json(404, {'error': f'No commitment found for key "{key}".'}, head_only=head_only)
                    return
                self._send_json(200, {'item': item, 'events': events}, head_only=head_only)
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            return

        if path.startswith('/api/job/'):
            raw_ticket = path[len('/api/job/'):]
            try:
                ticket = validate_route_segment(raw_ticket, 'ticket identifier')
                job, _db_present, err = load_job_detail(root, ticket)
                if err:
                    self._send_json(500, {'error': err}, head_only=head_only)
                    return
                if job is None:
                    self._send_json(404, {'error': f'No assignment ticket found for "{ticket}".'}, head_only=head_only)
                    return
                reply_text = job.get('reply') or ''
                reply_html = render_markdown(reply_text, root=root, allow_dirs=allow_dirs) if reply_text.strip() else ''
                self._send_json(
                    200,
                    {
                        'job': job,
                        'reply_html': reply_html,
                        'updated_formatted': format_timestamp(job.get('updated')),
                    },
                    head_only=head_only,
                )
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            return

        if path.startswith('/api/note/'):
            raw_name = path[len('/api/note/'):]
            try:
                note = load_note(root, raw_name, allow_dirs=allow_dirs)
                if note is None:
                    self._send_json(404, {'error': 'The requested private note does not exist.'}, head_only=head_only)
                    return
                self._send_json(200, note, head_only=head_only)
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            except OSError:
                self._send_json(500, {'error': 'Could not read private note.'}, head_only=head_only)
            return

        if path == '/api/calendar':
            try:
                self._send_json(200, load_calendar(root), head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            return

        if path == '/api/meetings':
            try:
                self._send_json(200, list_meeting_notes(root), head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            return

        if path.startswith('/api/meetings/'):
            raw_name = path[len('/api/meetings/'):]
            try:
                note = load_meeting_note(root, raw_name, allow_dirs=allow_dirs)
                if note is None:
                    self._send_json(404, {'error': 'The requested meeting note does not exist.'}, head_only=head_only)
                    return
                self._send_json(200, note, head_only=head_only)
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            except OSError:
                self._send_json(500, {'error': 'Could not read meeting note.'}, head_only=head_only)
            return

        if path.startswith('/api/upload/'):
            raw_name = path[len('/api/upload/'):]
            try:
                resolved = resolve_upload_path(root, raw_name)
                if resolved is None:
                    self._send_json(404, {'error': 'Upload not found.'}, head_only=head_only)
                    return
                data, _st = read_bytes_nofollow(resolved, max_bytes=MAX_UPLOAD_IMAGE_BYTES)
                detected = _detect_image_type(data)
                ctype = detected[0] if detected else UPLOAD_EXTENSIONS.get(resolved.suffix.lower(), 'application/octet-stream')
                upload_sec = (
                    ('Content-Security-Policy', "default-src 'none'; frame-ancestors 'self'"),
                    ('X-Content-Type-Options', 'nosniff'),
                    ('Cache-Control', 'no-store'),
                    ('Referrer-Policy', 'no-referrer'),
                    ('X-Frame-Options', 'SAMEORIGIN'),
                )
                self._send_bytes(200, ctype, data, head_only=head_only, override_security=upload_sec)
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            except OverflowError as exc:
                self._send_json(413, {'error': str(exc)}, head_only=head_only)
            except OSError:
                self._send_json(500, {'error': 'Could not read uploaded image.'}, head_only=head_only)
            return

        if path == '/api/chat/summary':
            try:
                summary = fetch_chat_summary(
                    root,
                    self.server.t3_runner,
                    monitor=self.server.ntfy_monitor,
                )
                self._send_json(200, summary, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            except OSError:
                self._send_json(500, {'error': 'Could not read staff directory.'}, head_only=head_only)
            return

        if path.startswith('/api/chat/'):
            raw_role = path[len('/api/chat/'):]
            try:
                role = validate_route_segment(raw_role, 'role')
                if params.get('presence') == ['0']:
                    if not head_only:
                        self.server.ntfy_monitor.mark_chat_active(role, False)
                    self._send_json(200, {'ok': True}, head_only=head_only)
                    return
                if not head_only:
                    active_param = params.get('active', [''])[-1]
                    if active_param == '1':
                        self.server.ntfy_monitor.mark_chat_active(role, True)
                    elif active_param == '0':
                        self.server.ntfy_monitor.mark_chat_active(role, False)
                limit = 25
                if 'messages' in params and params['messages']:
                    try:
                        limit = int(params['messages'][-1])
                    except ValueError:
                        raise ValueError('messages query parameter must be an integer.')
                data = fetch_chat_thread(root, role, limit, self.server.t3_runner, allow_dirs=allow_dirs)
                if not head_only:
                    self.server.ntfy_monitor.record_thread_snapshot(role, data)
                self._send_json(200, data, head_only=head_only)
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)}, head_only=head_only)
            except UnsafePathError as exc:
                self._send_json(403, {'error': str(exc)}, head_only=head_only)
            except NotFoundError as exc:
                self._send_json(404, {'error': str(exc)}, head_only=head_only)
            except T3UnavailableError as exc:
                self._send_json(503, {'error': str(exc)}, head_only=head_only)
            return

        try:
            if path == '/':
                self._send_html(
                    200,
                    render_home(
                        root, now=now_detroit, read_only=read_only,
                        csrf_token=csrf_token, allow_dirs=allow_dirs,
                    ),
                    head_only=head_only,
                )
                return

            if path.startswith('/item/'):
                raw_key = path[len('/item/'):]
                key = validate_route_segment(raw_key, 'commitment key')
                status, page = render_item_page(
                    root, key, now=now_detroit, read_only=read_only, csrf_token=csrf_token
                )
                self._send_html(status, page, head_only=head_only)
                return

            if path.startswith('/note/'):
                raw_name = path[len('/note/'):]
                status, page = render_note_page(
                    root, raw_name, now=now_detroit, read_only=read_only,
                    csrf_token=csrf_token, allow_dirs=allow_dirs,
                )
                self._send_html(status, page, head_only=head_only)
                return

            if path.startswith('/job/'):
                raw_ticket = path[len('/job/'):]
                ticket = validate_route_segment(raw_ticket, 'ticket identifier')
                status, page = render_job_page(
                    root, ticket, now=now_detroit, read_only=read_only,
                    csrf_token=csrf_token, allow_dirs=allow_dirs,
                )
                self._send_html(status, page, head_only=head_only)
                return

            self._send_html(
                404,
                render_error_page(
                    404, 'Not found', 'The requested page does not exist.',
                    now_detroit, read_only=read_only,
                ),
                head_only=head_only,
            )
        except ValueError as exc:
            self._send_html(
                400,
                render_error_page(400, 'Bad request', str(exc), now_detroit, read_only=read_only),
                head_only=head_only,
            )
        except UnsafePathError as exc:
            self._send_html(
                403,
                render_error_page(403, 'Forbidden', str(exc), now_detroit, read_only=read_only),
                head_only=head_only,
            )
        except OSError:
            self._send_html(
                500,
                render_error_page(
                    500, 'Read error', 'Could not read local workspace file.',
                    now_detroit, read_only=read_only,
                ),
                head_only=head_only,
            )

    def do_POST(self):
        if self.server.read_only:
            self._method_not_allowed(allow='GET, HEAD')
            return

        path = urllib.parse.urlsplit(self.path).path
        writable_route = (
            path in (
                '/api/commitments/add',
                '/api/commitments/update',
                '/api/priorities',
                '/api/calendar/sync',
                '/api/calendar/dismiss',
                '/api/calendar/restore',
                '/api/meetings/save',
                '/api/meetings/delete',
                '/api/note/delete',
                '/api/markdown/preview',
                '/api/upload',
                '/api/ntfy',
                '/api/ntfy/test',
            )
            or path.startswith('/api/note/')
            or path.startswith('/api/chat/')
        )
        if not writable_route:
            self._method_not_allowed(allow='GET, HEAD')
            return

        ok_origin, origin_err = self._verify_origin_and_fetch_site()
        if not ok_origin:
            self._send_json(403, {'error': origin_err})
            return

        try:
            max_body = MAX_UPLOAD_POST_BYTES if path == '/api/upload' else MAX_POST_BYTES
            payload = self._read_post_payload(max_bytes=max_body)
        except OverflowError as exc:
            self._send_json(413, {'error': str(exc)})
            return
        except ValueError as exc:
            self._send_json(400, {'error': str(exc)})
            return

        if not self._verify_csrf(payload):
            self._send_json(403, {'error': 'Invalid or missing CSRF token.'})
            return

        root = self.server.root
        allow_dirs = self.server.allow_dirs
        try:
            if path == '/api/commitments/add':
                item = add_commitment(root, payload)
                self._send_json(200, {'ok': True, 'item': item})
                return

            if path == '/api/commitments/update':
                item, changed = update_commitment(root, payload)
                self._send_json(200, {'ok': True, 'item': item, 'changed': changed})
                return

            if path == '/api/priorities':
                if 'content' not in payload:
                    raise ValueError('Missing content field.')
                result = save_priorities(root, payload['content'], allow_dirs=allow_dirs)
                self._send_json(200, result)
                return

            if path == '/api/calendar/sync':
                result = sync_calendar(root, self.server.calendar_sync_runner, window_days=10)
                self._send_json(200, result)
                return

            if path == '/api/calendar/dismiss':
                result = dismiss_calendar_event(root, payload)
                self._send_json(200, result)
                return

            if path == '/api/calendar/restore':
                result = restore_calendar_events(root, payload)
                self._send_json(200, result)
                return

            if path == '/api/meetings/save':
                result = save_meeting_note(root, payload, allow_dirs=allow_dirs)
                self._send_json(200, result)
                return

            if path == '/api/meetings/delete':
                result = delete_meeting_note(root, payload.get('name'))
                self._send_json(200, result)
                return

            if path == '/api/note/delete':
                result = delete_note(root, payload.get('name'))
                self._send_json(200, result)
                return

            if path == '/api/markdown/preview':
                content = payload.get('content', '')
                if not isinstance(content, str):
                    raise ValueError('Expected text content.')
                rendered = (
                    render_markdown(content, root=root, allow_dirs=allow_dirs)
                    if content.strip()
                    else '<div class="empty-state">Nothing to preview.</div>'
                )
                self._send_json(200, {'rendered_html': rendered})
                return

            if path.startswith('/api/note/'):
                raw_name = path[len('/api/note/'):]
                if 'content' not in payload:
                    raise ValueError('Missing content field.')
                result = save_note(root, raw_name, payload['content'], allow_dirs=allow_dirs)
                self._send_json(200, result)
                return

            if path == '/api/ntfy':
                result = save_ntfy_config(root, payload)
                self._send_json(200, result)
                return

            if path == '/api/ntfy/test':
                result = send_ntfy_test(
                    root,
                    payload,
                    self.server.ntfy_sender,
                    default_dashboard_url=self.server.default_dashboard_url,
                )
                self._send_json(200, result)
                return

            if path == '/api/upload':
                result = save_chat_upload(root, payload)
                self._send_json(200, result)
                return

            if path.startswith('/api/chat/'):
                raw_role = path[len('/api/chat/'):]
                role = validate_route_segment(raw_role, 'role')
                msg = payload.get('message') if 'message' in payload else payload.get('prompt')
                atts = payload.get('attachments')
                result = send_chat_message(root, role, msg, self.server.t3_runner, attachments=atts)
                self._send_json(200, result)
                return
        except ValueError as exc:
            self._send_json(400, {'error': str(exc)})
        except UnsafePathError as exc:
            self._send_json(403, {'error': str(exc)})
        except NotFoundError as exc:
            self._send_json(404, {'error': str(exc)})
        except ConflictError as exc:
            self._send_json(409, {'error': str(exc)})
        except (T3UnavailableError, CalendarSyncError, NtfyError) as exc:
            self._send_json(503, {'error': str(exc)})
        except (sqlite3.Error, OSError) as exc:
            self._send_json(500, {'error': f'Storage write failed: {exc}'})


class DashboardServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(
    host='127.0.0.1',
    port=8765,
    root=None,
    quiet=False,
    read_only=False,
    t3_runner=None,
    allow_dirs=None,
    calendar_sync_runner=None,
    ntfy_sender=None,
):
    bind_host = validate_host(host)
    if not isinstance(port, int) or port < 0 or port > 65535:
        raise ValueError(f'Invalid port {port!r}: expected 0-65535.')
    workspace_root = Path(root).resolve() if root is not None else ROOT
    family = socket.AF_INET6 if ':' in bind_host else socket.AF_INET

    class _BoundServer(DashboardServer):
        address_family = family

    server = _BoundServer((bind_host, port), DashboardHandler)
    server.root = workspace_root
    server.quiet = quiet
    server.read_only = bool(read_only)
    server.csrf_token = secrets.token_urlsafe(32)
    server.t3_runner = t3_runner if t3_runner is not None else default_t3_runner
    server.calendar_sync_runner = (
        calendar_sync_runner if calendar_sync_runner is not None else default_calendar_sync_runner
    )
    server.ntfy_sender = ntfy_sender if ntfy_sender is not None else default_ntfy_sender
    host_disp = f'[{server.server_address[0]}]' if ':' in server.server_address[0] else server.server_address[0]
    server.default_dashboard_url = f'http://{host_disp}:{server.server_address[1]}'
    server.ntfy_monitor = NtfyMonitor(
        workspace_root,
        server.t3_runner,
        server.ntfy_sender,
        default_dashboard_url=server.default_dashboard_url,
    )
    if allow_dirs is None:
        server.allow_dirs = default_allow_dirs(workspace_root)
    else:
        resolved = []
        for entry in allow_dirs:
            p = Path(entry).resolve()
            if p not in resolved:
                resolved.append(p)
        server.allow_dirs = resolved
    return server


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--host',
        default='127.0.0.1',
        help='Bind address: localhost, 127.0.0.0/8, ::1, or 100.64.0.0/10',
    )
    parser.add_argument('--port', type=int, default=8765, help='TCP port (default: 8765)')
    parser.add_argument('--root', default=str(ROOT), help='Workspace root path')
    parser.add_argument(
        '--read-only',
        action='store_true',
        help='Disable all write endpoints and hide edit controls',
    )
    parser.add_argument(
        '--allow-dir',
        action='append',
        default=[],
        metavar='PATH',
        help='Additional allowed directory for read-only file previews (repeatable)',
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    allow_dirs = None
    if args.allow_dir:
        allow_dirs = [Path(args.root), *[Path(p) for p in args.allow_dir]]
    server = create_server(
        args.host,
        args.port,
        root=args.root,
        read_only=args.read_only,
        allow_dirs=allow_dirs,
    )
    host_display = (
        f'[{server.server_address[0]}]'
        if ':' in server.server_address[0]
        else server.server_address[0]
    )
    actual_port = server.server_address[1]
    mode = 'read-only' if server.read_only else 'interactive'
    print(f'Staff dashboard ({mode}) listening on http://{host_display}:{actual_port}', flush=True)
    if not server.read_only:
        server.ntfy_monitor.start(interval_seconds=15)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.ntfy_monitor.stop()
        server.server_close()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
