"""Minimal read-only local web dashboard for the Staff workspace. Python 3.9+."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import errno
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import sys
import urllib.parse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo('America/Detroit')
LOOPBACK_V4 = ipaddress.ip_network('127.0.0.0/8')
LOOPBACK_V6 = ipaddress.ip_network('::1/128')
TAILSCALE_CGNAT = ipaddress.ip_network('100.64.0.0/10')

ACTIVE_STATUSES = ('decision', 'open', 'waiting')
CLOSED_STATUSES = ('done', 'dropped')

CSP_HEADER = (
    "default-src 'none'; "
    "style-src 'self'; "
    "script-src 'none'; "
    "img-src 'none'; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)

SECURITY_HEADERS = (
    ('Content-Security-Policy', CSP_HEADER),
    ('X-Content-Type-Options', 'nosniff'),
    ('Cache-Control', 'no-store'),
    ('Referrer-Policy', 'no-referrer'),
    ('X-Frame-Options', 'DENY'),
)

INLINE_TOKEN_RE = re.compile(r'`([^`]+)`|\[([^\]]+)\]\((https?://[^\s<>")]+)\)')
HEADING_RE = re.compile(r'^(#{1,6})\s+(.*)$')
UL_RE = re.compile(r'^[-*+]\s+(.*)$')
OL_RE = re.compile(r'^\d+\.\s+(.*)$')
HR_RE = re.compile(r'^(?:---+|\*\*\*+|___+)\s*$')
FENCE_RE = re.compile(r'^(`{3,}|~{3,})')

STYLESHEET = """\
:root {
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-alt: #f0f2f6;
  --border: #d8dee6;
  --text: #18202c;
  --muted: #526071;
  --accent: #1d5fa7;
  --accent-soft: #e8f1fb;
  --ok-bg: #e7f6ec;
  --ok-fg: #17663a;
  --warn-bg: #fff4df;
  --warn-fg: #8c5200;
  --danger-bg: #fdebec;
  --danger-fg: #a61b29;
  --neutral-bg: #edf0f4;
  --neutral-fg: #3b4758;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f141b;
    --surface: #171e28;
    --surface-alt: #1e2734;
    --border: #2b3646;
    --text: #e6edf5;
    --muted: #98a6b8;
    --accent: #74b3ff;
    --accent-soft: #1b2d44;
    --ok-bg: #153324;
    --ok-fg: #7de2a8;
    --warn-bg: #3b2b10;
    --warn-fg: #ffd07a;
    --danger-bg: #3d1920;
    --danger-fg: #ff98a2;
    --neutral-bg: #232d3b;
    --neutral-fg: #c2cedc;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.5;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code, .mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.9em;
}
.topbar {
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 10;
}
.topbar-inner, main {
  max-width: 1120px;
  margin: 0 auto;
  padding: 0 1rem;
}
.topbar-inner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding-top: 0.8rem;
  padding-bottom: 0.8rem;
}
.brand {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}
.brand h1 {
  margin: 0;
  font-size: 1.15rem;
  font-weight: 700;
}
.meta-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  font-size: 0.88rem;
  color: var(--muted);
}
.nav-links {
  display: flex;
  flex-wrap: wrap;
  gap: 0.9rem;
  font-size: 0.88rem;
}
main {
  padding-top: 1.25rem;
  padding-bottom: 3rem;
}
.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 0.75rem;
  margin-bottom: 1.5rem;
}
.stat-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.75rem 0.9rem;
}
.stat-label {
  font-size: 0.78rem;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.stat-value {
  font-size: 1.45rem;
  font-weight: 700;
  margin-top: 0.15rem;
}
.stat-card.alert .stat-value { color: var(--danger-fg); }
section.panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1.1rem 1.2rem;
  margin-bottom: 1.25rem;
}
.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.85rem;
  padding-bottom: 0.55rem;
  border-bottom: 1px solid var(--border);
}
.panel-head h2 {
  margin: 0;
  font-size: 1.08rem;
}
.panel-sub {
  font-size: 0.84rem;
  color: var(--muted);
}
h3.group-title {
  font-size: 0.92rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  margin: 1rem 0 0.5rem;
  display: flex;
  align-items: center;
  gap: 0.45rem;
}
h3.group-title:first-of-type { margin-top: 0.25rem; }
.badge {
  display: inline-block;
  padding: 0.12rem 0.5rem;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 600;
  line-height: 1.4;
  vertical-align: middle;
}
.badge-ro { background: var(--ok-bg); color: var(--ok-fg); }
.badge-neutral { background: var(--neutral-bg); color: var(--neutral-fg); }
.badge-accent { background: var(--accent-soft); color: var(--accent); }
.badge-warn { background: var(--warn-bg); color: var(--warn-fg); }
.badge-danger { background: var(--danger-bg); color: var(--danger-fg); }
.badge-ok { background: var(--ok-bg); color: var(--ok-fg); }
.table-wrap {
  width: 100%;
  overflow-x: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.92rem;
}
th, td {
  text-align: left;
  padding: 0.55rem 0.65rem;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}
th {
  font-size: 0.78rem;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--muted);
  font-weight: 600;
  white-space: nowrap;
}
tr:last-child td { border-bottom: none; }
tr.row-overdue { background: var(--danger-bg); }
tr.row-today { background: var(--warn-bg); }
.date-cell { white-space: nowrap; }
.date-cell .badge { margin-left: 0.35rem; }
.muted { color: var(--muted); }
.empty-state {
  padding: 0.85rem 1rem;
  background: var(--surface-alt);
  border-radius: 6px;
  color: var(--muted);
  font-size: 0.9rem;
}
.notice {
  padding: 0.75rem 0.95rem;
  border-radius: 6px;
  background: var(--warn-bg);
  color: var(--warn-fg);
  font-size: 0.9rem;
  margin-bottom: 0.85rem;
}
details.closed-box {
  margin-top: 1rem;
  border-top: 1px solid var(--border);
  padding-top: 0.75rem;
}
details.closed-box summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--muted);
  font-size: 0.9rem;
}
.md { font-size: 0.95rem; }
.md h1 { font-size: 1.25rem; margin: 0.8rem 0 0.4rem; }
.md h2 { font-size: 1.1rem; margin: 0.8rem 0 0.4rem; }
.md h3, .md h4, .md h5, .md h6 { font-size: 1rem; margin: 0.7rem 0 0.3rem; }
.md p { margin: 0.45rem 0; }
.md ul, .md ol { margin: 0.45rem 0; padding-left: 1.4rem; }
.md li { margin: 0.2rem 0; }
.md pre {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.75rem 0.9rem;
  overflow-x: auto;
}
.md blockquote {
  margin: 0.5rem 0;
  padding: 0.25rem 0.85rem;
  border-left: 3px solid var(--border);
  color: var(--muted);
}
.md hr {
  border: none;
  border-top: 1px solid var(--border);
  margin: 0.9rem 0;
}
.note-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.note-list li {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.55rem 0;
  border-bottom: 1px solid var(--border);
}
.note-list li:last-child { border-bottom: none; }
.detail-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}
.detail-field {
  background: var(--surface-alt);
  border-radius: 6px;
  padding: 0.65rem 0.8rem;
}
.detail-field .label {
  font-size: 0.75rem;
  text-transform: uppercase;
  color: var(--muted);
  letter-spacing: 0.03em;
}
.detail-field .value {
  margin-top: 0.2rem;
  word-break: break-word;
}
.pre-text {
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.85rem 1rem;
  margin: 0;
  font-family: inherit;
  font-size: 0.94rem;
}
.breadcrumb {
  margin-bottom: 0.9rem;
  font-size: 0.9rem;
}
"""


class UnsafePathError(Exception):
    """Raised when a symlinked or out-of-bounds state path is encountered."""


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
    return local_dt.strftime('%Y-%m-%d %H:%M %Z')


def date_flag(iso_date, today_iso):
    if not iso_date:
        return None
    if iso_date < today_iso:
        return 'overdue'
    if iso_date == today_iso:
        return 'today'
    return None


def check_staff_dir(root):
    staff_dir = root / '.staff'
    if staff_dir.is_symlink():
        raise UnsafePathError('Refusing symlinked .staff directory.')
    if not staff_dir.exists():
        return None
    if not staff_dir.is_dir():
        raise UnsafePathError('Expected .staff to be a directory.')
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


def open_readonly_db(path):
    """Open an existing SQLite file strictly read-only without creating files."""
    if path.is_symlink():
        raise UnsafePathError(f'Refusing symlinked database file: {path.name}.')
    for suffix in ('-wal', '-shm', '-journal'):
        if path.with_name(path.name + suffix).is_symlink():
            raise UnsafePathError(f'Refusing symlinked database companion file: {path.name}{suffix}.')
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


def table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def read_text_nofollow(path):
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
        with os.fdopen(fd, 'rb') as fh:
            fd = -1
            data = fh.read()
    finally:
        if fd != -1:
            os.close(fd)
    return data.decode('utf-8', errors='replace'), st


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
    if (
        not name
        or '/' in name
        or '\\' in name
        or '\x00' in name
        or name in ('.', '..')
        or Path(name).name != name
        or not name.endswith('.md')
        or name == '.md'
    ):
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
                    events.append({'id': erow['id'], 'reason': erow['reason'], 'snapshot': snap})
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
        if not entry.name.endswith('.md') or entry.name == '.md':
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
            'modified': mtime.strftime('%Y-%m-%d %H:%M %Z'),
        })
    return {'dir_present': True, 'notes': notes, 'skipped_symlinks': skipped_symlinks}


def load_note(root, raw_name):
    path = resolve_note_path(root, raw_name)
    if path is None:
        return None
    content, st = read_text_nofollow(path)
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    return {
        'name': path.name,
        'content': content,
        'size': st.st_size,
        'modified': mtime.strftime('%Y-%m-%d %H:%M %Z'),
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


def format_emphasis(text):
    escaped = e(text)
    escaped = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escaped)
    escaped = re.sub(r'(?<!\*)\*([^*]+?)\*(?!\*)', r'<em>\1</em>', escaped)
    return escaped


def render_inline(text):
    out = []
    pos = 0
    for match in INLINE_TOKEN_RE.finditer(text):
        if match.start() > pos:
            out.append(format_emphasis(text[pos:match.start()]))
        code_text, link_label, link_url = match.groups()
        if code_text is not None:
            out.append(f'<code>{e(code_text)}</code>')
        else:
            out.append(
                f'<a href="{e(link_url)}" rel="noopener noreferrer">'
                f'{format_emphasis(link_label)}</a>'
            )
        pos = match.end()
    if pos < len(text):
        out.append(format_emphasis(text[pos:]))
    return ''.join(out)


def render_markdown(text):
    """Safely render basic Markdown with strict HTML escaping."""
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
            blocks.append(f'<h{level}>{render_inline(heading_match.group(2).strip())}</h{level}>')
            i += 1
            continue
        if HR_RE.match(stripped):
            blocks.append('<hr>')
            i += 1
            continue
        if stripped.startswith('>'):
            quote_lines = []
            while i < total and lines[i].strip().startswith('>'):
                raw = lines[i].lstrip()
                raw = raw[1:]
                if raw.startswith(' '):
                    raw = raw[1:]
                quote_lines.append(render_inline(raw))
                i += 1
            blocks.append(f'<blockquote><p>{"<br>".join(quote_lines)}</p></blockquote>')
            continue
        if UL_RE.match(stripped):
            items = []
            while i < total:
                m = UL_RE.match(lines[i].strip())
                if not m:
                    break
                items.append(f'<li>{render_inline(m.group(1))}</li>')
                i += 1
            blocks.append('<ul>' + ''.join(items) + '</ul>')
            continue
        if OL_RE.match(stripped):
            items = []
            while i < total:
                m = OL_RE.match(lines[i].strip())
                if not m:
                    break
                items.append(f'<li>{render_inline(m.group(1))}</li>')
                i += 1
            blocks.append('<ol>' + ''.join(items) + '</ol>')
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
                or UL_RE.match(cur_stripped)
                or OL_RE.match(cur_stripped)
            ):
                break
            para_lines.append(render_inline(cur))
            i += 1
        blocks.append('<p>' + '<br>'.join(para_lines) + '</p>')
    return '<div class="md">' + '\n'.join(blocks) + '</div>'


def render_page(title, body_html, now_detroit, show_section_nav=False):
    nav = ''
    if show_section_nav:
        nav = (
            '<nav class="nav-links" aria-label="Dashboard sections">'
            '<a href="#commitments">Commitments</a>'
            '<a href="#priorities">Priorities</a>'
            '<a href="#notes">Private notes</a>'
            '<a href="#directory">Staff directory</a>'
            '</nav>'
        )
    clock_text = now_detroit.strftime('%a, %Y-%m-%d %H:%M %Z')
    return (
        '<!doctype html>\n'
        '<html lang="en">\n'
        '<head>\n'
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'  <title>{e(title)}</title>\n'
        '  <link rel="stylesheet" href="/style.css">\n'
        '</head>\n'
        '<body>\n'
        '  <header class="topbar">\n'
        '    <div class="topbar-inner">\n'
        '      <div class="brand">\n'
        '        <h1><a href="/">Staff dashboard</a></h1>\n'
        '        <span class="badge badge-ro">Read-only</span>\n'
        '      </div>\n'
        f'      {nav}\n'
        '      <div class="meta-bar">\n'
        f'        <span class="mono">{e(clock_text)}</span>\n'
        '        <span>America/Detroit</span>\n'
        '      </div>\n'
        '    </div>\n'
        '  </header>\n'
        f'  <main>\n{body_html}\n  </main>\n'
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


def render_commitment_table(items, today_iso, active, show_status=False):
    status_th = '<th>Status</th>' if show_status else ''
    rows_html = []
    for item in items:
        row_class = ''
        if active:
            flags = {date_flag(item.get('due'), today_iso), date_flag(item.get('review_on'), today_iso)}
            if 'overdue' in flags:
                row_class = ' class="row-overdue"'
            elif 'today' in flags:
                row_class = ' class="row-today"'
        key = item['key']
        link = f'/item/{url_seg(key)}'
        status_td = f'<td>{status_badge(item.get("status", ""))}</td>' if show_status else ''
        rows_html.append(
            f'<tr{row_class}>'
            f'<td class="mono"><a href="{e(link)}">{e(key)}</a></td>'
            f'{status_td}'
            f'<td>{e(item.get("action"))}</td>'
            f'<td>{e(item.get("owner"))}</td>'
            f'{render_date_cell(item.get("due"), today_iso, active)}'
            f'{render_date_cell(item.get("review_on"), today_iso, active)}'
            f'<td>{e(item.get("source"))}</td>'
            '</tr>'
        )
    return (
        '<div class="table-wrap"><table>'
        f'<thead><tr><th>Key</th>{status_th}<th>Action</th><th>Owner</th>'
        '<th>Confirmed due</th><th>Internal review</th><th>Source</th></tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table></div>'
    )


def render_home(root, now=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    today_iso = now_detroit.date().isoformat()

    commitments_data = load_commitments(root)
    priorities_data = load_priorities(root)
    notes_data = list_notes(root)
    dir_data = load_directory_and_jobs(root)

    items = commitments_data['items']
    grouped = {s: [] for s in ACTIVE_STATUSES}
    other_active = []
    closed_items = []
    flagged_count = 0
    for item in items:
        st = item.get('status')
        if st in CLOSED_STATUSES:
            closed_items.append(item)
            continue
        if date_flag(item.get('due'), today_iso) or date_flag(item.get('review_on'), today_iso):
            flagged_count += 1
        if st in grouped:
            grouped[st].append(item)
        else:
            other_active.append(item)

    summary_html = (
        '<div class="summary-grid">'
        f'<div class="stat-card"><div class="stat-label">Decisions</div><div class="stat-value">{len(grouped["decision"])}</div></div>'
        f'<div class="stat-card"><div class="stat-label">Open</div><div class="stat-value">{len(grouped["open"])}</div></div>'
        f'<div class="stat-card"><div class="stat-label">Waiting</div><div class="stat-value">{len(grouped["waiting"])}</div></div>'
        f'<div class="stat-card{" alert" if flagged_count else ""}"><div class="stat-label">Overdue or today</div><div class="stat-value">{flagged_count}</div></div>'
        f'<div class="stat-card"><div class="stat-label">Closed</div><div class="stat-value">{len(closed_items)}</div></div>'
        f'<div class="stat-card"><div class="stat-label">Private notes</div><div class="stat-value">{len(notes_data["notes"])}</div></div>'
        f'<div class="stat-card"><div class="stat-label">Staff threads</div><div class="stat-value">{len(dir_data["directory"])}</div></div>'
        f'<div class="stat-card"><div class="stat-label">Recent tickets</div><div class="stat-value">{len(dir_data["assignments"])}</div></div>'
        '</div>'
    )

    # Section 1: Commitments
    commitments_parts = []
    if commitments_data['error']:
        commitments_parts.append(f'<div class="notice">{e(commitments_data["error"])}</div>')
    elif not commitments_data['db_present']:
        commitments_parts.append(
            '<div class="empty-state">No commitments database found at .staff/staff.sqlite3.</div>'
        )
    elif not items:
        commitments_parts.append(
            '<div class="empty-state">No commitments recorded yet.</div>'
        )
    else:
        labels = [('decision', 'Decisions'), ('open', 'Open'), ('waiting', 'Waiting')]
        for status_key, label in labels:
            bucket = grouped[status_key]
            commitments_parts.append(
                f'<h3 class="group-title">{e(label)} '
                f'<span class="badge badge-neutral">{len(bucket)}</span></h3>'
            )
            if bucket:
                commitments_parts.append(render_commitment_table(bucket, today_iso, active=True))
            else:
                commitments_parts.append(f'<div class="empty-state">No {e(label.lower())} items.</div>')
        if other_active:
            commitments_parts.append(
                f'<h3 class="group-title">Other active '
                f'<span class="badge badge-neutral">{len(other_active)}</span></h3>'
            )
            commitments_parts.append(
                render_commitment_table(other_active, today_iso, active=True, show_status=True)
            )
        if closed_items:
            commitments_parts.append(
                '<details class="closed-box">'
                f'<summary>Closed commitments ({len(closed_items)})</summary>'
                f'{render_commitment_table(closed_items, today_iso, active=False, show_status=True)}'
                '</details>'
            )

    section_commitments = (
        '<section class="panel" id="commitments">'
        '<div class="panel-head">'
        '<h2>Commitments</h2>'
        '<span class="panel-sub">Source: .staff/staff.sqlite3, confirmed due and internal review dates</span>'
        '</div>'
        f'{"".join(commitments_parts)}'
        '</section>'
    )

    # Section 2: Priorities
    if priorities_data['present'] and priorities_data['content'].strip():
        priorities_body = render_markdown(priorities_data['content'])
    elif priorities_data['present']:
        priorities_body = '<div class="empty-state">.staff/priorities.md is empty.</div>'
    else:
        priorities_body = '<div class="empty-state">No priorities file found at .staff/priorities.md.</div>'

    section_priorities = (
        '<section class="panel" id="priorities">'
        '<div class="panel-head">'
        '<h2>Priorities</h2>'
        '<span class="panel-sub">Source: .staff/priorities.md</span>'
        '</div>'
        f'{priorities_body}'
        '</section>'
    )

    # Section 3: Private notes
    notes_parts = []
    if notes_data['skipped_symlinks']:
        count = notes_data['skipped_symlinks']
        word = 'entry' if count == 1 else 'entries'
        notes_parts.append(
            f'<div class="notice">Skipped {count} symlinked {word} in memory/private/.</div>'
        )
    if not notes_data['dir_present']:
        notes_parts.append(
            '<div class="empty-state">No private notes directory found at memory/private/.</div>'
        )
    elif not notes_data['notes']:
        notes_parts.append(
            '<div class="empty-state">No Markdown notes found in memory/private/.</div>'
        )
    else:
        note_rows = []
        for note in notes_data['notes']:
            href = f'/note/{url_seg(note["name"])}'
            note_rows.append(
                '<li>'
                f'<a class="mono" href="{e(href)}">{e(note["name"])}</a>'
                f'<span class="muted mono">{e(note["modified"])} · {note["size"]} bytes</span>'
                '</li>'
            )
        notes_parts.append('<ul class="note-list">' + ''.join(note_rows) + '</ul>')

    section_notes = (
        '<section class="panel" id="notes">'
        '<div class="panel-head">'
        '<h2>Private notes</h2>'
        '<span class="panel-sub">Source: memory/private/*.md</span>'
        '</div>'
        f'{"".join(notes_parts)}'
        '</section>'
    )

    # Section 4: Staff directory and recent assignment tickets
    dir_parts = []
    if dir_data['error']:
        dir_parts.append(f'<div class="notice">{e(dir_data["error"])}</div>')
    elif not dir_data['db_present']:
        dir_parts.append(
            '<div class="empty-state">No staff directory database found at .staff/directory.sqlite3.</div>'
        )
    else:
        dir_parts.append(
            f'<h3 class="group-title">Staff directory '
            f'<span class="badge badge-neutral">{len(dir_data["directory"])}</span></h3>'
        )
        if dir_data['directory']:
            d_rows = []
            for row in dir_data['directory']:
                thread_val = row.get('thread')
                thread_cell = f'<span class="mono">{e(thread_val)}</span>' if thread_val else '<span class="muted">Pending</span>'
                d_rows.append(
                    '<tr>'
                    f'<td class="mono">{e(row.get("role"))}</td>'
                    f'<td>{e(row.get("title"))}</td>'
                    f'<td>{thread_cell}</td>'
                    f'<td class="mono muted">{e(format_timestamp(row.get("created")))}</td>'
                    '</tr>'
                )
            dir_parts.append(
                '<div class="table-wrap"><table>'
                '<thead><tr><th>Role</th><th>Title</th><th>Thread ID</th><th>Created</th></tr></thead>'
                f'<tbody>{"".join(d_rows)}</tbody></table></div>'
            )
        else:
            dir_parts.append('<div class="empty-state">No staff threads registered yet.</div>')

        dir_parts.append(
            f'<h3 class="group-title">Recent assignment tickets '
            f'<span class="badge badge-neutral">{len(dir_data["assignments"])}</span></h3>'
        )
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
                    f'<td class="mono muted">{e(format_timestamp(job.get("updated")))}</td>'
                    '</tr>'
                )
            dir_parts.append(
                '<div class="table-wrap"><table>'
                '<thead><tr><th>Ticket</th><th>Role</th><th>State</th><th>Thread ID</th><th>Updated</th></tr></thead>'
                f'<tbody>{"".join(a_rows)}</tbody></table></div>'
            )
        else:
            dir_parts.append('<div class="empty-state">No assignment tickets recorded yet.</div>')

    section_directory = (
        '<section class="panel" id="directory">'
        '<div class="panel-head">'
        '<h2>Staff directory and tickets</h2>'
        '<span class="panel-sub">Source: .staff/directory.sqlite3</span>'
        '</div>'
        f'{"".join(dir_parts)}'
        '</section>'
    )

    body = summary_html + section_commitments + section_priorities + section_notes + section_directory
    return render_page('Staff dashboard', body, now_detroit, show_section_nav=True)


def render_item_page(root, key, now=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    today_iso = now_detroit.date().isoformat()
    item, events, _db_present, err = load_item_detail(root, key)
    if err:
        return 500, render_error_page(500, 'Database read error', err, now_detroit)
    if item is None and not events:
        return 404, render_error_page(404, 'Commitment not found', f'No commitment found for key "{key}".', now_detroit)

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
        parts.append(
            '<section class="panel">'
            '<div class="panel-head">'
            f'<h2 class="mono">{e(item["key"])}</h2>'
            f'<div>{status_badge(item.get("status", ""))}</div>'
            '</div>'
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
    return 200, render_page(f'Commitment {key} | Staff dashboard', ''.join(parts), now_detroit)


def render_note_page(root, raw_name, now=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    note = load_note(root, raw_name)
    if note is None:
        return 404, render_error_page(404, 'Note not found', 'The requested private note does not exist.', now_detroit)
    body_content = (
        render_markdown(note['content'])
        if note['content'].strip()
        else '<div class="empty-state">This note is empty.</div>'
    )
    body = (
        '<div class="breadcrumb"><a href="/">&larr; Back to dashboard</a></div>'
        '<section class="panel">'
        '<div class="panel-head">'
        f'<h2 class="mono">{e(note["name"])}</h2>'
        f'<span class="panel-sub mono">Updated {e(note["modified"])} · {note["size"]} bytes</span>'
        '</div>'
        f'{body_content}'
        '</section>'
    )
    return 200, render_page(f'Note {note["name"]} | Staff dashboard', body, now_detroit)


def render_job_page(root, ticket, now=None):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    job, _db_present, err = load_job_detail(root, ticket)
    if err:
        return 500, render_error_page(500, 'Database read error', err, now_detroit)
    if job is None:
        return 404, render_error_page(404, 'Ticket not found', f'No assignment ticket found for "{ticket}".', now_detroit)

    reply_text = job.get('reply')
    reply_html = (
        render_markdown(reply_text)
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
    return 200, render_page(f'Ticket {ticket} | Staff dashboard', body, now_detroit)


def render_error_page(status, title, message, now_detroit):
    body = (
        '<div class="breadcrumb"><a href="/">&larr; Back to dashboard</a></div>'
        '<section class="panel">'
        '<div class="panel-head">'
        f'<h2>{status} {e(title)}</h2>'
        '</div>'
        f'<p>{e(message)}</p>'
        '</section>'
    )
    return render_page(f'{status} {title} | Staff dashboard', body, now_detroit)


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = 'StaffDashboard/0'
    sys_version = ''

    def log_message(self, fmt, *args):
        if not getattr(self.server, 'quiet', False):
            super().log_message(fmt, *args)

    def _send_bytes(self, status, content_type, data, head_only=False, extra_headers=()):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        for header, value in SECURITY_HEADERS:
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

    def _method_not_allowed(self):
        now_detroit = datetime.now(TZ)
        html_text = render_error_page(
            405, 'Method not allowed', 'This dashboard is read-only. Only GET and HEAD are allowed.', now_detroit
        )
        self._send_html(405, html_text, extra_headers=(('Allow', 'GET, HEAD'),))

    def __getattr__(self, name):
        if name.startswith('do_') and name not in ('do_GET', 'do_HEAD'):
            return self._method_not_allowed
        raise AttributeError(name)

    def do_HEAD(self):
        self._dispatch(head_only=True)

    def do_GET(self):
        self._dispatch(head_only=False)

    def _dispatch(self, head_only=False):
        root = self.server.root
        path = urllib.parse.urlsplit(self.path).path
        now_detroit = datetime.now(TZ)

        if path == '/api/health':
            self._send_json(200, {'status': 'ok', 'read_only': True}, head_only=head_only)
            return

        if path == '/style.css':
            self._send_bytes(
                200, 'text/css; charset=utf-8', STYLESHEET.encode('utf-8'), head_only=head_only
            )
            return

        try:
            if path == '/':
                self._send_html(200, render_home(root, now=now_detroit), head_only=head_only)
                return

            if path.startswith('/item/'):
                raw_key = path[len('/item/'):]
                key = validate_route_segment(raw_key, 'commitment key')
                status, page = render_item_page(root, key, now=now_detroit)
                self._send_html(status, page, head_only=head_only)
                return

            if path.startswith('/note/'):
                raw_name = path[len('/note/'):]
                status, page = render_note_page(root, raw_name, now=now_detroit)
                self._send_html(status, page, head_only=head_only)
                return

            if path.startswith('/job/'):
                raw_ticket = path[len('/job/'):]
                ticket = validate_route_segment(raw_ticket, 'ticket identifier')
                status, page = render_job_page(root, ticket, now=now_detroit)
                self._send_html(status, page, head_only=head_only)
                return

            self._send_html(
                404,
                render_error_page(404, 'Not found', 'The requested page does not exist.', now_detroit),
                head_only=head_only,
            )
        except ValueError as exc:
            self._send_html(
                400, render_error_page(400, 'Bad request', str(exc), now_detroit), head_only=head_only
            )
        except UnsafePathError as exc:
            self._send_html(
                403, render_error_page(403, 'Forbidden', str(exc), now_detroit), head_only=head_only
            )
        except OSError:
            self._send_html(
                500,
                render_error_page(500, 'Read error', 'Could not read local workspace file.', now_detroit),
                head_only=head_only,
            )


class DashboardServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(host='127.0.0.1', port=8765, root=None, quiet=False):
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
    return server


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1',
                        help='Bind address: localhost, 127.0.0.0/8, ::1, or 100.64.0.0/10')
    parser.add_argument('--port', type=int, default=8765, help='TCP port (default: 8765)')
    parser.add_argument('--root', default=str(ROOT), help='Workspace root path')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    server = create_server(args.host, args.port, root=args.root)
    host_display = f'[{server.server_address[0]}]' if ':' in server.server_address[0] else server.server_address[0]
    actual_port = server.server_address[1]
    print(f'Staff dashboard (read-only) listening on http://{host_display}:{actual_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
