"""Local web dashboard for the Staff workspace. Python 3.9+."""
import argparse
from contextlib import closing
from datetime import date, datetime, timezone
import errno
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import urllib.parse
import zlib
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo('America/Detroit')
LOOPBACK_V4 = ipaddress.ip_network('127.0.0.0/8')
LOOPBACK_V6 = ipaddress.ip_network('::1/128')
TAILSCALE_CGNAT = ipaddress.ip_network('100.64.0.0/10')

ACTIVE_STATUSES = ('decision', 'open', 'waiting')
CLOSED_STATUSES = ('done', 'dropped')
ALL_STATUSES = ACTIVE_STATUSES + CLOSED_STATUSES

KEY_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,79}')
MAX_POST_BYTES = 2 * 1024 * 1024
MAX_CHAT_CHARS = 16000

CSP_HEADER = (
    "default-src 'none'; "
    "style-src 'self'; "
    "script-src 'self'; "
    "img-src 'self'; "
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


def _build_favicon_png(size=32):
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


FAVICON_PNG = _build_favicon_png(32)
FAVICON_ICO = (
    struct.pack('<HHH', 0, 1, 1)
    + struct.pack('<BBBBHHII', 32, 32, 0, 0, 1, 32, len(FAVICON_PNG), 22)
    + FAVICON_PNG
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
ABS_FILE_REF_RE = re.compile(r'^/[^\s<>"]+/[^\s<>"]+$')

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
code.file-ref {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 0.08rem 0.35rem;
}
.topbar {
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 10;
}
.topbar-inner, main {
  max-width: 1180px;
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
  margin-bottom: 1.25rem;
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
  align-items: center;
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
.panel-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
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
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.35rem;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--text);
  border-radius: 6px;
  padding: 0.35rem 0.7rem;
  font: inherit;
  font-size: 0.84rem;
  font-weight: 600;
  cursor: pointer;
}
.btn:hover { border-color: var(--accent); }
.btn:disabled { opacity: 0.6; cursor: not-allowed; }
.btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}
.btn-sm {
  padding: 0.2rem 0.5rem;
  font-size: 0.78rem;
}
.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  white-space: nowrap;
}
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
.align-center { text-align: center; }
.align-right { text-align: right; }
tr:last-child td { border-bottom: none; }
tr.row-overdue { background: var(--danger-bg); }
tr.row-today { background: var(--warn-bg); }
.date-cell { white-space: nowrap; }
.date-cell .badge { margin-left: 0.35rem; }
.muted { color: var(--muted); }
.hidden { display: none !important; }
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
.feedback {
  padding: 0.6rem 0.85rem;
  border-radius: 6px;
  font-size: 0.88rem;
  margin: 0.65rem 0;
}
.feedback-error { background: var(--danger-bg); color: var(--danger-fg); }
.feedback-ok { background: var(--ok-bg); color: var(--ok-fg); }
details.closed-box, details.action-drawer {
  margin-top: 0.85rem;
  border-top: 1px solid var(--border);
  padding-top: 0.75rem;
}
details.action-drawer {
  margin-top: 0;
  margin-bottom: 0.9rem;
  border-top: none;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.65rem 0.9rem;
  background: var(--surface-alt);
}
details.closed-box summary, details.action-drawer summary {
  cursor: pointer;
  font-weight: 600;
  font-size: 0.9rem;
}
details.closed-box summary { color: var(--muted); }
.form-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 0.7rem;
  margin-top: 0.75rem;
}
.form-field {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.form-field.full { grid-column: 1 / -1; }
.form-field label {
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
input[type="text"], input[type="date"], select, textarea {
  width: 100%;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  color: var(--text);
  padding: 0.45rem 0.6rem;
  font: inherit;
  font-size: 0.9rem;
}
textarea.md-editor {
  min-height: 220px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.88rem;
  line-height: 1.5;
  resize: vertical;
}
.form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.55rem;
  margin-top: 0.75rem;
}
.edit-drawer {
  border: 1px solid var(--accent);
  background: var(--surface-alt);
  border-radius: 8px;
  padding: 0.9rem 1rem;
  margin-bottom: 1rem;
}
.edit-drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.5rem;
  margin-bottom: 0.4rem;
}
.edit-drawer-head h3 {
  margin: 0;
  font-size: 0.96rem;
}
.md { font-size: 0.95rem; }
.md h1 { font-size: 1.25rem; margin: 0.8rem 0 0.4rem; }
.md h2 { font-size: 1.1rem; margin: 0.8rem 0 0.4rem; }
.md h3, .md h4, .md h5, .md h6 { font-size: 1rem; margin: 0.7rem 0 0.3rem; }
.md p { margin: 0.45rem 0; }
.md ul, .md ol { margin: 0.4rem 0; padding-left: 1.45rem; }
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
.md table {
  margin: 0.65rem 0;
  border: 1px solid var(--border);
}
.md th { background: var(--surface-alt); }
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
.chat-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.8rem;
}
.chat-tab {
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--text);
  border-radius: 999px;
  padding: 0.3rem 0.75rem;
  font: inherit;
  font-size: 0.84rem;
  font-weight: 600;
  cursor: pointer;
}
.chat-tab.active {
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}
.chat-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.55rem 0.75rem;
  background: var(--surface-alt);
  border-radius: 6px;
  margin-bottom: 0.75rem;
  font-size: 0.85rem;
}
.chat-meta-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.chat-messages {
  max-height: 440px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
  padding: 0.2rem 0.1rem;
  margin-bottom: 0.85rem;
}
.chat-msg {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.65rem 0.85rem;
  background: var(--surface);
}
.chat-msg.role-user {
  background: var(--accent-soft);
}
.chat-msg.chat-working {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  background: var(--surface-alt);
  border-style: dashed;
  color: var(--text);
  font-size: 0.9rem;
}
.pulse-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--accent);
  display: inline-block;
  flex-shrink: 0;
  animation: staff-pulse 1.2s ease-in-out infinite;
}
.badge.is-running {
  display: inline-flex;
  align-items: center;
  gap: 0.38rem;
}
@keyframes staff-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.35; transform: scale(0.8); }
}
@media (prefers-reduced-motion: reduce) {
  .pulse-dot { animation: none; }
}
.chat-msg-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.4rem;
  font-size: 0.78rem;
  color: var(--muted);
  margin-bottom: 0.35rem;
}
.chat-composer {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.chat-composer textarea {
  min-height: 82px;
  resize: vertical;
}
.chat-composer-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}
"""

APP_JS = """\
(function () {
  'use strict';

  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') || '' : '';
  }

  function showFeedback(el, message, isError) {
    if (!el) return;
    el.textContent = message;
    el.classList.remove('hidden', 'feedback-error', 'feedback-ok');
    el.classList.add(isError ? 'feedback-error' : 'feedback-ok');
  }

  function clearFeedback(el) {
    if (!el) return;
    el.textContent = '';
    el.classList.add('hidden');
  }

  async function postJson(url, payload) {
    var resp = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': getCsrfToken()
      },
      body: JSON.stringify(payload)
    });
    var data = {};
    try {
      data = await resp.json();
    } catch (_err) {
      data = { error: 'Unexpected server response.' };
    }
    if (!resp.ok) {
      throw new Error(data.error || ('Request failed with status ' + resp.status));
    }
    return data;
  }

  // Add commitment form
  var addForm = document.getElementById('add-commitment-form');
  if (addForm) {
    addForm.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      var fb = document.getElementById('add-commitment-feedback');
      clearFeedback(fb);
      var btn = addForm.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
      try {
        var fd = new FormData(addForm);
        await postJson('/api/commitments/add', {
          key: fd.get('key') || '',
          action: fd.get('action') || '',
          owner: fd.get('owner') || '',
          status: fd.get('status') || 'open',
          due: fd.get('due') || '',
          review_on: fd.get('review_on') || '',
          source: fd.get('source') || ''
        });
        window.location.reload();
      } catch (err) {
        showFeedback(fb, err.message, true);
        if (btn) btn.disabled = false;
      }
    });
  }

  // Inline commitment edit drawer (shared on / and /item/<key>)
  var editDrawer = document.getElementById('commitment-edit-drawer');
  var editForm = document.getElementById('edit-commitment-form');
  var editCancel = document.getElementById('edit-commitment-cancel');
  var editFeedback = document.getElementById('edit-commitment-feedback');
  var editTitle = document.getElementById('edit-commitment-title');

  function openEditDrawer(btn) {
    if (!editDrawer || !editForm) return;
    clearFeedback(editFeedback);
    var d = btn.dataset;
    editForm.elements.key.value = d.key || '';
    editForm.elements.action.value = d.action || '';
    editForm.elements.owner.value = d.owner || '';
    editForm.elements.status.value = d.status || 'open';
    editForm.elements.due.value = d.due || '';
    editForm.elements.review_on.value = d.reviewOn || '';
    editForm.elements.source.value = d.source || '';
    editForm.elements.reason.value = '';
    if (editTitle) {
      editTitle.textContent = 'Edit ' + (d.key || '');
    }
    editDrawer.classList.remove('hidden');
    editDrawer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  document.querySelectorAll('.js-edit-commitment').forEach(function (btn) {
    btn.addEventListener('click', function () {
      openEditDrawer(btn);
    });
  });

  if (editCancel && editDrawer) {
    editCancel.addEventListener('click', function () {
      editDrawer.classList.add('hidden');
      clearFeedback(editFeedback);
    });
  }

  if (editForm) {
    editForm.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      clearFeedback(editFeedback);
      var btn = editForm.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
      try {
        var fd = new FormData(editForm);
        await postJson('/api/commitments/update', {
          key: fd.get('key') || '',
          action: fd.get('action') || '',
          owner: fd.get('owner') || '',
          status: fd.get('status') || '',
          due: fd.get('due') || '',
          review_on: fd.get('review_on') || '',
          source: fd.get('source') || '',
          reason: fd.get('reason') || ''
        });
        window.location.reload();
      } catch (err) {
        showFeedback(editFeedback, err.message, true);
        if (btn) btn.disabled = false;
      }
    });
  }

  // Quick "Mark done" action
  document.querySelectorAll('.js-mark-done').forEach(function (btn) {
    btn.addEventListener('click', async function () {
      var key = btn.dataset.key;
      if (!key) return;
      btn.disabled = true;
      try {
        await postJson('/api/commitments/update', {
          key: key,
          status: 'done',
          reason: 'Marked done via dashboard'
        });
        window.location.reload();
      } catch (err) {
        btn.disabled = false;
        var fb = document.getElementById('commitments-feedback') || editFeedback;
        showFeedback(fb, err.message, true);
      }
    });
  });

  // Priorities inline editor
  var prioEditBtn = document.getElementById('priorities-edit-btn');
  var prioView = document.getElementById('priorities-view');
  var prioEditor = document.getElementById('priorities-editor');
  var prioTextarea = document.getElementById('priorities-textarea');
  var prioSaveBtn = document.getElementById('priorities-save-btn');
  var prioCancelBtn = document.getElementById('priorities-cancel-btn');
  var prioFeedback = document.getElementById('priorities-feedback');
  var prioSaved = prioTextarea ? prioTextarea.value : '';

  if (prioEditBtn && prioView && prioEditor && prioTextarea) {
    prioEditBtn.addEventListener('click', function () {
      clearFeedback(prioFeedback);
      prioTextarea.value = prioSaved;
      prioView.classList.add('hidden');
      prioEditor.classList.remove('hidden');
      prioEditBtn.classList.add('hidden');
      prioTextarea.focus();
    });
    prioCancelBtn.addEventListener('click', function () {
      clearFeedback(prioFeedback);
      prioTextarea.value = prioSaved;
      prioEditor.classList.add('hidden');
      prioView.classList.remove('hidden');
      prioEditBtn.classList.remove('hidden');
    });
    prioSaveBtn.addEventListener('click', async function () {
      clearFeedback(prioFeedback);
      prioSaveBtn.disabled = true;
      try {
        var data = await postJson('/api/priorities', { content: prioTextarea.value });
        prioSaved = data.content;
        prioTextarea.value = prioSaved;
        prioView.innerHTML = data.rendered_html;
        prioEditor.classList.add('hidden');
        prioView.classList.remove('hidden');
        prioEditBtn.classList.remove('hidden');
        showFeedback(prioFeedback, 'Priorities saved.', false);
      } catch (err) {
        showFeedback(prioFeedback, err.message, true);
      } finally {
        prioSaveBtn.disabled = false;
      }
    });
  }

  // Private note inline editor
  var noteEditBtn = document.getElementById('note-edit-btn');
  var noteView = document.getElementById('note-view');
  var noteEditor = document.getElementById('note-editor');
  var noteTextarea = document.getElementById('note-textarea');
  var noteSaveBtn = document.getElementById('note-save-btn');
  var noteCancelBtn = document.getElementById('note-cancel-btn');
  var noteFeedback = document.getElementById('note-feedback');
  var noteMeta = document.getElementById('note-meta');
  var noteSaved = noteTextarea ? noteTextarea.value : '';

  if (noteEditBtn && noteView && noteEditor && noteTextarea) {
    var noteName = noteEditBtn.dataset.noteName || '';
    noteEditBtn.addEventListener('click', function () {
      clearFeedback(noteFeedback);
      noteTextarea.value = noteSaved;
      noteView.classList.add('hidden');
      noteEditor.classList.remove('hidden');
      noteEditBtn.classList.add('hidden');
      noteTextarea.focus();
    });
    noteCancelBtn.addEventListener('click', function () {
      clearFeedback(noteFeedback);
      noteTextarea.value = noteSaved;
      noteEditor.classList.add('hidden');
      noteView.classList.remove('hidden');
      noteEditBtn.classList.remove('hidden');
    });
    noteSaveBtn.addEventListener('click', async function () {
      clearFeedback(noteFeedback);
      noteSaveBtn.disabled = true;
      try {
        var data = await postJson('/api/note/' + encodeURIComponent(noteName), {
          content: noteTextarea.value
        });
        noteSaved = data.content;
        noteTextarea.value = noteSaved;
        noteView.innerHTML = data.rendered_html;
        if (noteMeta && data.modified !== undefined) {
          noteMeta.textContent = 'Updated ' + data.modified + ' · ' + data.size + ' bytes';
        }
        noteEditor.classList.add('hidden');
        noteView.classList.remove('hidden');
        noteEditBtn.classList.remove('hidden');
        showFeedback(noteFeedback, 'Note saved.', false);
      } catch (err) {
        showFeedback(noteFeedback, err.message, true);
      } finally {
        noteSaveBtn.disabled = false;
      }
    });
  }

  // Thin T3-backed chat panel
  var chatPanel = document.getElementById('chat');
  if (chatPanel) {
    var tabButtons = Array.prototype.slice.call(chatPanel.querySelectorAll('.chat-tab'));
    var chatTitle = document.getElementById('chat-title');
    var chatModel = document.getElementById('chat-model');
    var chatStatus = document.getElementById('chat-status');
    var chatMessages = document.getElementById('chat-messages');
    var chatFeedback = document.getElementById('chat-feedback');
    var chatRefresh = document.getElementById('chat-refresh-btn');
    var chatForm = document.getElementById('chat-form');
    var chatInput = document.getElementById('chat-input');
    var chatSendBtn = document.getElementById('chat-send-btn');

    var activeRole = chatPanel.dataset.defaultRole || '';
    var pollTimer = null;
    var tickTimer = null;
    var requestSeq = 0;
    var pendingByRole = {};
    var lastDataByRole = {};
    var lastMsgFingerprint = {};

    function stopPolling() {
      if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
    }

    function schedulePoll(role, delayMs) {
      stopPolling();
      pollTimer = setTimeout(function () {
        if (role !== activeRole) return;
        if (document.hidden && delayMs > 2000) {
          schedulePoll(role, delayMs);
          return;
        }
        loadChat(role, true);
      }, delayMs);
    }

    function stopTicker() {
      if (tickTimer !== null) {
        clearInterval(tickTimer);
        tickTimer = null;
      }
    }

    function statusClass(status) {
      if (status === 'running' || status === 'queued' || status === 'in_progress' || status === 'streaming' || status === 'sending' || status === 'working') {
        return 'badge-accent is-running';
      }
      if (status === 'completed' || status === 'idle') {
        return 'badge-ok';
      }
      if (status === 'waiting' || status === 'error') {
        return 'badge-warn';
      }
      return 'badge-neutral';
    }

    function setChatStatusBadge(label, statusKey) {
      if (!chatStatus) return;
      var cls = statusClass(statusKey);
      chatStatus.className = 'badge ' + cls;
      while (chatStatus.firstChild) {
        chatStatus.removeChild(chatStatus.firstChild);
      }
      if (cls.indexOf('is-running') !== -1) {
        var dot = document.createElement('span');
        dot.className = 'pulse-dot';
        dot.setAttribute('aria-hidden', 'true');
        chatStatus.appendChild(dot);
      }
      chatStatus.appendChild(document.createTextNode(label));
    }

    function isRunningStatus(data) {
      if (!data) return false;
      var st = (data.status || '').toLowerCase();
      return Boolean(
        data.activeRunId ||
        st === 'running' ||
        st === 'queued' ||
        st === 'in_progress' ||
        st === 'streaming'
      );
    }

    function countAssistantMessages(messages) {
      if (!messages) return 0;
      var n = 0;
      for (var i = 0; i < messages.length; i++) {
        if (messages[i].role === 'assistant') n += 1;
      }
      return n;
    }

    function lastUserTextMatches(messages, text) {
      if (!messages || !messages.length) return false;
      for (var i = messages.length - 1; i >= 0; i--) {
        if (messages[i].role === 'user') {
          return (messages[i].text || '').indexOf(text) !== -1;
        }
      }
      return false;
    }

    function formatElapsed(sinceMs) {
      var secs = Math.max(0, Math.floor((Date.now() - sinceMs) / 1000));
      if (secs < 60) return secs + 's';
      var mins = Math.floor(secs / 60);
      var rem = secs % 60;
      return mins + 'm ' + (rem < 10 ? '0' : '') + rem + 's';
    }

    function updateWorkingElapsed() {
      var el = document.getElementById('chat-working-elapsed');
      if (!el) {
        stopTicker();
        return;
      }
      var since = Number(el.dataset.since || '0');
      if (since > 0) {
        el.textContent = formatElapsed(since);
      }
    }

    function renderMessages(messages, options) {
      if (!chatMessages) return;
      var opts = options || {};
      var forceScroll = Boolean(opts.forceScroll);
      var pending = opts.pending || null;
      var running = Boolean(opts.running);
      var roleTitle = opts.title || activeRole || 'Staff';

      var wasNearBottom = (
        forceScroll ||
        chatMessages.scrollHeight - chatMessages.scrollTop - chatMessages.clientHeight < 80
      );
      while (chatMessages.firstChild) {
        chatMessages.removeChild(chatMessages.firstChild);
      }

      var hasServerMsgs = Boolean(messages && messages.length > 0);
      var showOptimisticUser = Boolean(pending && !lastUserTextMatches(messages, pending.text));

      if (!hasServerMsgs && !showOptimisticUser && !running) {
        var empty = document.createElement('div');
        empty.className = 'empty-state';
        empty.textContent = 'No messages in this thread yet.';
        chatMessages.appendChild(empty);
        stopTicker();
        return;
      }

      if (hasServerMsgs) {
        messages.forEach(function (msg) {
          var item = document.createElement('article');
          var roleKey = (msg.role === 'user') ? 'role-user' : 'role-assistant';
          item.className = 'chat-msg ' + roleKey;

          var head = document.createElement('div');
          head.className = 'chat-msg-head';

          var who = document.createElement('strong');
          if (msg.role === 'user') {
            who.textContent = 'Bryan';
          } else if (msg.role === 'assistant') {
            who.textContent = roleTitle;
          } else {
            who.textContent = msg.role || 'unknown';
          }
          head.appendChild(who);

          if (msg.timestamp) {
            var ts = document.createElement('span');
            ts.className = 'mono';
            ts.textContent = msg.timestamp;
            head.appendChild(ts);
          }

          var body = document.createElement('div');
          body.className = 'chat-body';
          body.innerHTML = msg.rendered_html || '';

          item.appendChild(head);
          item.appendChild(body);
          chatMessages.appendChild(item);
        });
      }

      if (showOptimisticUser) {
        var optItem = document.createElement('article');
        optItem.className = 'chat-msg role-user';
        var optHead = document.createElement('div');
        optHead.className = 'chat-msg-head';
        var optWho = document.createElement('strong');
        optWho.textContent = 'Bryan';
        optHead.appendChild(optWho);
        var optTag = document.createElement('span');
        optTag.className = 'mono';
        optTag.textContent = pending.sending ? 'Sending...' : 'Received';
        optHead.appendChild(optTag);
        var optBody = document.createElement('div');
        optBody.className = 'chat-body';
        var optP = document.createElement('p');
        optP.textContent = pending.text;
        optBody.appendChild(optP);
        optItem.appendChild(optHead);
        optItem.appendChild(optBody);
        chatMessages.appendChild(optItem);
      }

      if (running || pending) {
        var workBox = document.createElement('div');
        workBox.className = 'chat-msg chat-working';
        workBox.setAttribute('role', 'status');
        workBox.setAttribute('aria-live', 'polite');

        var dot = document.createElement('span');
        dot.className = 'pulse-dot';
        dot.setAttribute('aria-hidden', 'true');
        workBox.appendChild(dot);

        var label = document.createElement('span');
        if (pending && pending.sending) {
          label.textContent = 'Sending message to ' + roleTitle + '...';
        } else if (pending) {
          label.textContent = 'Message received. ' + roleTitle + ' is working on a reply...';
        } else {
          label.textContent = roleTitle + ' is working...';
        }
        workBox.appendChild(label);

        var elapsed = document.createElement('span');
        elapsed.id = 'chat-working-elapsed';
        elapsed.className = 'mono muted';
        var startedAt = (pending && pending.startedAt) || opts.runningSince || Date.now();
        elapsed.dataset.since = String(startedAt);
        elapsed.textContent = formatElapsed(startedAt);
        workBox.appendChild(elapsed);

        chatMessages.appendChild(workBox);
        stopTicker();
        tickTimer = setInterval(updateWorkingElapsed, 1000);
      } else {
        stopTicker();
      }

      if (wasNearBottom) {
        chatMessages.scrollTop = chatMessages.scrollHeight;
      }
    }

    async function loadChat(role, keepScroll) {
      if (!role) return;
      stopPolling();
      var seq = ++requestSeq;
      if (!keepScroll) {
        clearFeedback(chatFeedback);
      }
      try {
        var resp = await fetch('/api/chat/' + encodeURIComponent(role) + '?messages=25', {
          headers: { 'Accept': 'application/json' }
        });
        var data = {};
        try {
          data = await resp.json();
        } catch (_err) {
          data = { error: 'Unexpected response from chat endpoint.' };
        }
        if (seq !== requestSeq || role !== activeRole) return;
        if (!resp.ok) {
          throw new Error(data.error || ('Chat load failed with status ' + resp.status));
        }

        var prevData = lastDataByRole[role] || null;
        var prevRunningSince = (prevData && prevData._runningSince) || null;
        var running = isRunningStatus(data);
        var pending = pendingByRole[role] || null;

        if (pending) {
          var asstCount = countAssistantMessages(data.messages);
          var hasReply = asstCount > pending.prevAssistantCount || (
            data.messages && data.messages.length > pending.prevTotalCount &&
            data.messages[data.messages.length - 1].role === 'assistant'
          );
          var agedOut = (Date.now() - pending.startedAt) > 15000;
          if (!running && (hasReply || agedOut)) {
            delete pendingByRole[role];
            pending = null;
            clearFeedback(chatFeedback);
          } else if (running) {
            pending.seenRunning = true;
          }
        }

        if (running) {
          data._runningSince = (pending && pending.startedAt) || prevRunningSince || Date.now();
        } else {
          data._runningSince = null;
        }
        lastDataByRole[role] = data;

        var title = data.title || role;
        if (chatTitle) {
          chatTitle.textContent = title;
        }
        if (chatModel) {
          var parts = [];
          if (data.providerInstanceId) parts.push(data.providerInstanceId);
          if (data.model) parts.push(data.model);
          chatModel.textContent = parts.length ? parts.join(' / ') : 'Default model';
        }
        if (data.waitingForInput) {
          setChatStatusBadge('waiting for input', 'waiting');
        } else if (running || pending) {
          setChatStatusBadge('working', 'working');
        } else {
          setChatStatusBadge(data.status || 'unknown', data.status);
        }

        var prevFingerprint = lastMsgFingerprint[role] || '';
        var nextMsgs = data.messages || [];
        var lastMsg = nextMsgs.length ? nextMsgs[nextMsgs.length - 1] : null;
        var nextFingerprint = (
          String(nextMsgs.length) + '|' +
          (lastMsg ? (String(lastMsg.role || '') + ':' + String((lastMsg.text || '').length) + ':' + String(lastMsg.runId || '')) : '') +
          '|' + String(running) + '|' + String(Boolean(pending))
        );
        lastMsgFingerprint[role] = nextFingerprint;

        if (!keepScroll || nextFingerprint !== prevFingerprint) {
          renderMessages(nextMsgs, {
            forceScroll: !keepScroll || (nextFingerprint !== prevFingerprint && !running),
            pending: pending,
            running: running,
            runningSince: data._runningSince,
            title: title
          });
        }

        if (running || pending) {
          schedulePoll(role, 1500);
        } else {
          schedulePoll(role, 8000);
        }
      } catch (err) {
        if (seq !== requestSeq) return;
        showFeedback(chatFeedback, err.message, true);
        setChatStatusBadge('unavailable', 'error');
        schedulePoll(role, 10000);
      }
    }

    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && activeRole) {
        loadChat(activeRole, true);
      }
    });
    window.addEventListener('focus', function () {
      if (activeRole) {
        loadChat(activeRole, true);
      }
    });

    tabButtons.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var role = btn.dataset.role || '';
        if (!role) return;
        activeRole = role;
        tabButtons.forEach(function (b) {
          b.classList.toggle('active', b === btn);
        });
        loadChat(activeRole, false);
      });
    });

    if (chatRefresh) {
      chatRefresh.addEventListener('click', function () {
        loadChat(activeRole, false);
      });
    }

    if (chatForm && chatInput) {
      chatInput.addEventListener('keydown', function (ev) {
        if ((ev.metaKey || ev.ctrlKey) && ev.key === 'Enter') {
          ev.preventDefault();
          chatForm.requestSubmit();
        }
      });

      chatForm.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        if (!activeRole) return;
        var role = activeRole;
        var text = chatInput.value.trim();
        if (!text) return;
        clearFeedback(chatFeedback);
        if (chatSendBtn) {
          chatSendBtn.disabled = true;
          chatSendBtn.textContent = 'Sending...';
        }
        var currentData = lastDataByRole[role] || { messages: [] };
        var title = currentData.title || (chatTitle ? chatTitle.textContent : role) || role;
        var pending = {
          text: text,
          startedAt: Date.now(),
          sending: true,
          seenRunning: false,
          prevAssistantCount: countAssistantMessages(currentData.messages),
          prevTotalCount: (currentData.messages || []).length
        };
        pendingByRole[role] = pending;
        setChatStatusBadge('sending', 'sending');
        renderMessages(currentData.messages || [], {
          forceScroll: true,
          pending: pending,
          running: true,
          title: title
        });

        try {
          await postJson('/api/chat/' + encodeURIComponent(role), { message: text });
          chatInput.value = '';
          pending.sending = false;
          setChatStatusBadge('working', 'working');
          showFeedback(chatFeedback, 'Message received. Working on a reply...', false);
          renderMessages(currentData.messages || [], {
            forceScroll: true,
            pending: pending,
            running: true,
            title: title
          });
          stopPolling();
          pollTimer = setTimeout(function () {
            loadChat(role, true);
          }, 1200);
        } catch (err) {
          delete pendingByRole[role];
          showFeedback(chatFeedback, err.message, true);
          loadChat(role, true);
        } finally {
          if (chatSendBtn) {
            chatSendBtn.disabled = false;
            chatSendBtn.textContent = 'Send message';
          }
        }
      });
    }

    if (activeRole) {
      loadChat(activeRole, false);
    }
  }
})();
"""


class UnsafePathError(Exception):
    """Raised when a symlinked or out-of-bounds state path is encountered."""


class ConflictError(Exception):
    """Raised when a write conflicts with existing state."""


class NotFoundError(Exception):
    """Raised when a requested resource does not exist."""


class T3UnavailableError(Exception):
    """Raised when the local T3 CLI is unavailable or fails."""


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


def atomic_write_text(directory, filename, content, must_exist=False):
    """Write UTF-8 content via a 0o600 temp file and os.replace, refusing symlinks."""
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
            fh.write(content.encode('utf-8'))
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


def is_valid_note_basename(name):
    return (
        bool(name)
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


def save_priorities(root, content):
    if not isinstance(content, str):
        raise ValueError('Expected text content for priorities.')
    staff_dir = ensure_staff_dir(root)
    atomic_write_text(staff_dir, 'priorities.md', content, must_exist=False)
    rendered = (
        render_markdown(content, root=root)
        if content.strip()
        else '<div class="empty-state">.staff/priorities.md is empty.</div>'
    )
    return {'ok': True, 'content': content, 'rendered_html': rendered}


def save_note(root, raw_name, content):
    if not isinstance(content, str):
        raise ValueError('Expected text content for note.')
    path = resolve_note_path(root, raw_name)
    if path is None:
        raise NotFoundError('The requested private note does not exist.')
    st = atomic_write_text(path.parent, path.name, content, must_exist=True)
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone(TZ)
    rendered = (
        render_markdown(content, root=root)
        if content.strip()
        else '<div class="empty-state">This note is empty.</div>'
    )
    return {
        'ok': True,
        'name': path.name,
        'content': content,
        'rendered_html': rendered,
        'size': st.st_size,
        'modified': mtime.strftime('%Y-%m-%d %H:%M %Z'),
    }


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


def fetch_chat_thread(root, role, limit, t3_runner):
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
        entry = {
            'role': str(msg.get('role') or 'unknown'),
            'text': text,
            'rendered_html': render_markdown(text, root=root),
        }
        if msg.get('runId') is not None:
            entry['runId'] = msg['runId']
        ts = msg.get('timestamp') or msg.get('createdAt') or msg.get('created')
        if ts is not None:
            entry['timestamp'] = format_timestamp(ts)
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
        'messages': messages,
    }


def send_chat_message(root, role, message, t3_runner):
    if not isinstance(message, str):
        raise ValueError('Message must be text.')
    if not message.strip() or len(message) > MAX_CHAT_CHARS:
        raise ValueError(f'Message must be between 1 and {MAX_CHAT_CHARS} characters.')
    bound = lookup_bound_role(root, role)
    tid = bound['thread']
    result = t3_runner(['send', tid, '-'], cwd=root, prompt=message, timeout=20)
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
    if not target or not target.startswith('/') or target.startswith('//'):
        return False
    if '\\' in target or '\x00' in target:
        return False
    return bool(ABS_FILE_REF_RE.match(target))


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


def render_inline(text, root=None):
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
            if (lower_target.startswith('http://') or lower_target.startswith('https://')) and not any(
                ch.isspace() or ch in '<>"' for ch in target
            ):
                out.append(
                    f'<a href="{e(target)}" rel="noopener noreferrer" target="_blank">'
                    f'{format_emphasis(link_label)}</a>'
                )
            elif SCHEME_RE.match(target):
                out.append(format_emphasis(match.group(0)))
            else:
                note_href = resolve_markdown_note_link(target, root=root)
                if note_href is not None:
                    out.append(f'<a href="{e(note_href)}">{format_emphasis(link_label)}</a>')
                elif is_local_file_ref(target):
                    out.append(f'<code class="file-ref">{e(link_label)}</code>')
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


def join_prose_lines(raw_lines, root=None):
    parts = []
    last = len(raw_lines) - 1
    for idx, raw in enumerate(raw_lines):
        hard_break = raw.endswith('  ')
        rendered = render_inline(raw.rstrip(), root=root)
        if idx < last:
            parts.append(rendered + ('<br>' if hard_break else ' '))
        else:
            parts.append(rendered)
    return ''.join(parts)


def render_list_block(lines, start_idx, root=None):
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
            out.append(f'<li>{render_inline(content.strip(), root=root)}')
        elif indent > stack[-1][1]:
            out.append(f'<{tag}>')
            stack.append((tag, indent))
            out.append(f'<li>{render_inline(content.strip(), root=root)}')
        elif tag != stack[-1][0]:
            out.append('</li>')
            out.append(f'</{stack[-1][0]}>')
            stack.pop()
            out.append(f'<{tag}>')
            stack.append((tag, indent))
            out.append(f'<li>{render_inline(content.strip(), root=root)}')
        else:
            out.append('</li>')
            out.append(f'<li>{render_inline(content.strip(), root=root)}')
        i += 1

    while stack:
        out.append('</li>')
        out.append(f'</{stack[-1][0]}>')
        stack.pop()
    return ''.join(out), i


def render_markdown(text, root=None):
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
                f'<h{level}>{render_inline(heading_match.group(2).strip(), root=root)}</h{level}>'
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
                th_html.append(f'<th{cls}>{render_inline(cell, root=root)}</th>')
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
                    tds.append(f'<td{cls}>{render_inline(val, root=root)}</td>')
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
            blocks.append(f'<blockquote><p>{join_prose_lines(quote_lines, root=root)}</p></blockquote>')
            continue
        if LIST_ITEM_RE.match(line):
            list_html, i = render_list_block(lines, i, root=root)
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
        blocks.append('<p>' + join_prose_lines(para_lines, root=root) + '</p>')
    return '<div class="md">' + '\n'.join(blocks) + '</div>'


def render_page(title, body_html, now_detroit, read_only=False, csrf_token='', show_section_nav=False):
    nav = ''
    if show_section_nav:
        nav = (
            '<nav class="nav-links" aria-label="Dashboard sections">'
            '<a href="#chat">Chat</a>'
            '<a href="#commitments">Commitments</a>'
            '<a href="#priorities">Priorities</a>'
            '<a href="#notes">Private notes</a>'
            '<a href="#directory">Staff directory</a>'
            '</nav>'
        )
    mode_badge = (
        '<span class="badge badge-ro">Read-only</span>'
        if read_only
        else '<span class="badge badge-accent">Interactive</span>'
    )
    csrf_meta = f'  <meta name="csrf-token" content="{e(csrf_token)}">\n' if not read_only and csrf_token else ''
    clock_text = now_detroit.strftime('%a, %Y-%m-%d %H:%M %Z')
    return (
        '<!doctype html>\n'
        '<html lang="en">\n'
        '<head>\n'
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'{csrf_meta}'
        f'  <title>{e(title)}</title>\n'
        '  <link rel="icon" type="image/svg+xml" href="/favicon.svg">\n'
        '  <link rel="icon" type="image/png" sizes="32x32" href="/favicon.png">\n'
        '  <link rel="apple-touch-icon" sizes="32x32" href="/favicon.png">\n'
        '  <link rel="stylesheet" href="/style.css">\n'
        '  <script src="/app.js" defer></script>\n'
        '</head>\n'
        '<body>\n'
        '  <header class="topbar">\n'
        '    <div class="topbar-inner">\n'
        '      <div class="brand">\n'
        '        <h1><a href="/">Staff dashboard</a></h1>\n'
        f'        {mode_badge}\n'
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


def render_commitment_table(items, today_iso, active, show_status=False, read_only=False):
    status_th = '<th>Status</th>' if show_status else ''
    actions_th = '' if read_only else '<th>Actions</th>'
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
        actions_td = ''
        if not read_only:
            done_btn = (
                f'<button type="button" class="btn btn-sm js-mark-done" data-key="{e(key)}">Mark done</button>'
                if active
                else ''
            )
            actions_td = (
                '<td><div class="row-actions">'
                f'<button type="button" class="btn btn-sm js-edit-commitment" '
                f'data-key="{e(key)}" data-action="{e(item.get("action"))}" '
                f'data-owner="{e(item.get("owner"))}" data-status="{e(item.get("status"))}" '
                f'data-due="{e(item.get("due") or "")}" data-review-on="{e(item.get("review_on") or "")}" '
                f'data-source="{e(item.get("source"))}">Edit</button>'
                f'{done_btn}'
                '</div></td>'
            )
        rows_html.append(
            f'<tr{row_class}>'
            f'<td class="mono"><a href="{e(link)}">{e(key)}</a></td>'
            f'{status_td}'
            f'<td>{e(item.get("action"))}</td>'
            f'<td>{e(item.get("owner"))}</td>'
            f'{render_date_cell(item.get("due"), today_iso, active)}'
            f'{render_date_cell(item.get("review_on"), today_iso, active)}'
            f'<td>{e(item.get("source"))}</td>'
            f'{actions_td}'
            '</tr>'
        )
    return (
        '<div class="table-wrap"><table>'
        f'<thead><tr><th>Key</th>{status_th}<th>Action</th><th>Owner</th>'
        f'<th>Confirmed due</th><th>Internal review</th><th>Source</th>{actions_th}</tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table></div>'
    )


def render_chat_section(directory_rows, read_only=False):
    bound = [row for row in directory_rows if row.get('thread')]
    bound.sort(key=lambda r: (0 if r.get('role') == 'chief' else 1, r.get('role') or ''))
    if not bound:
        return (
            '<section class="panel" id="chat">'
            '<div class="panel-head">'
            '<h2>Staff chat</h2>'
            '<span class="panel-sub">Bound T3 threads from .staff/directory.sqlite3</span>'
            '</div>'
            '<div class="empty-state">No bound staff threads found in .staff/directory.sqlite3.</div>'
            '</section>'
        )

    default_role = bound[0]['role']
    tabs = []
    for row in bound:
        r = row['role']
        cls = 'chat-tab active' if r == default_role else 'chat-tab'
        tabs.append(f'<button type="button" class="{cls}" data-role="{e(r)}">{e(row.get("title") or r)}</button>')

    composer_html = ''
    if not read_only:
        composer_html = (
            '<form id="chat-form" class="chat-composer">'
            '<textarea id="chat-input" name="message" placeholder="Write a message to the selected staff thread (Cmd/Ctrl+Enter to send)..."></textarea>'
            '<div class="chat-composer-bar">'
            '<span class="panel-sub">Cmd/Ctrl+Enter to send. Auto-polls every 2s while running.</span>'
            '<button type="submit" id="chat-send-btn" class="btn btn-primary">Send message</button>'
            '</div>'
            '</form>'
        )
    else:
        composer_html = '<div class="panel-sub">Read-only mode enabled. Sending chat messages is disabled.</div>'

    return (
        f'<section class="panel" id="chat" data-default-role="{e(default_role)}">'
        '<div class="panel-head">'
        '<h2>Staff chat</h2>'
        '<div class="panel-actions">'
        '<button type="button" id="chat-refresh-btn" class="btn btn-sm">Refresh</button>'
        '</div>'
        '</div>'
        f'<div class="chat-tabs" role="tablist">{"".join(tabs)}</div>'
        '<div class="chat-meta">'
        '<div class="chat-meta-left">'
        f'<strong id="chat-title">{e(bound[0].get("title") or default_role)}</strong>'
        '<span id="chat-model" class="mono muted">Loading...</span>'
        '</div>'
        '<span id="chat-status" class="badge badge-neutral">loading</span>'
        '</div>'
        '<div id="chat-feedback" class="feedback hidden"></div>'
        '<div id="chat-messages" class="chat-messages">'
        '<div class="empty-state">Loading thread messages...</div>'
        '</div>'
        f'{composer_html}'
        '</section>'
    )


def render_home(root, now=None, read_only=False, csrf_token=''):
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

    section_chat = render_chat_section(dir_data['directory'], read_only=read_only)

    # Commitments section
    commitments_parts = ['<div id="commitments-feedback" class="feedback hidden"></div>']
    if not read_only:
        commitments_parts.append(
            '<details class="action-drawer">'
            '<summary>+ Add commitment</summary>'
            '<div id="add-commitment-feedback" class="feedback hidden"></div>'
            '<form id="add-commitment-form" method="post" action="/api/commitments/add">'
            f'<input type="hidden" name="csrf_token" value="{e(csrf_token)}">'
            '<div class="form-grid">'
            '<div class="form-field"><label for="add-key">Key slug</label>'
            '<input id="add-key" name="key" type="text" placeholder="project-review" required></div>'
            '<div class="form-field"><label for="add-owner">Owner</label>'
            '<input id="add-owner" name="owner" type="text" placeholder="Bryan" required></div>'
            '<div class="form-field"><label for="add-status">Status</label>'
            '<select id="add-status" name="status">'
            '<option value="open">open</option>'
            '<option value="decision">decision</option>'
            '<option value="waiting">waiting</option>'
            '</select></div>'
            '<div class="form-field full"><label for="add-action">Action</label>'
            '<input id="add-action" name="action" type="text" placeholder="Describe the commitment" required></div>'
            '<div class="form-field"><label for="add-due">Confirmed due</label>'
            '<input id="add-due" name="due" type="text" placeholder="YYYY-MM-DD"></div>'
            '<div class="form-field"><label for="add-review">Internal review</label>'
            '<input id="add-review" name="review_on" type="text" placeholder="YYYY-MM-DD"></div>'
            '<div class="form-field"><label for="add-source">Source</label>'
            '<input id="add-source" name="source" type="text" placeholder="meeting note" required></div>'
            '</div>'
            '<div class="form-actions">'
            '<button type="submit" class="btn btn-primary">Add commitment</button>'
            '</div>'
            '</form>'
            '</details>'
        )
        commitments_parts.append(render_edit_commitment_drawer(csrf_token))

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
                commitments_parts.append(
                    render_commitment_table(bucket, today_iso, active=True, read_only=read_only)
                )
            else:
                commitments_parts.append(f'<div class="empty-state">No {e(label.lower())} items.</div>')
        if other_active:
            commitments_parts.append(
                f'<h3 class="group-title">Other active '
                f'<span class="badge badge-neutral">{len(other_active)}</span></h3>'
            )
            commitments_parts.append(
                render_commitment_table(
                    other_active, today_iso, active=True, show_status=True, read_only=read_only
                )
            )
        if closed_items:
            commitments_parts.append(
                '<details class="closed-box">'
                f'<summary>Closed commitments ({len(closed_items)})</summary>'
                f'{render_commitment_table(closed_items, today_iso, active=False, show_status=True, read_only=read_only)}'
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

    # Priorities section
    if priorities_data['present'] and priorities_data['content'].strip():
        priorities_body = render_markdown(priorities_data['content'], root=root)
    elif priorities_data['present']:
        priorities_body = '<div class="empty-state">.staff/priorities.md is empty.</div>'
    else:
        priorities_body = '<div class="empty-state">No priorities file found at .staff/priorities.md.</div>'

    prio_edit_btn = '' if read_only else '<button type="button" id="priorities-edit-btn" class="btn btn-sm">Edit</button>'
    prio_editor_html = ''
    if not read_only:
        prio_editor_html = (
            '<div id="priorities-editor" class="hidden">'
            f'<textarea id="priorities-textarea" class="md-editor">{e(priorities_data["content"])}</textarea>'
            '<div class="form-actions">'
            '<button type="button" id="priorities-save-btn" class="btn btn-primary">Save</button>'
            '<button type="button" id="priorities-cancel-btn" class="btn">Cancel</button>'
            '</div>'
            '</div>'
        )

    section_priorities = (
        '<section class="panel" id="priorities">'
        '<div class="panel-head">'
        '<h2>Priorities</h2>'
        '<div class="panel-actions">'
        '<span class="panel-sub">Source: .staff/priorities.md</span>'
        f'{prio_edit_btn}'
        '</div>'
        '</div>'
        '<div id="priorities-feedback" class="feedback hidden"></div>'
        f'<div id="priorities-view">{priorities_body}</div>'
        f'{prio_editor_html}'
        '</section>'
    )

    # Private notes section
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

    # Staff directory and recent assignment tickets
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

    body = (
        summary_html
        + section_chat
        + section_commitments
        + section_priorities
        + section_notes
        + section_directory
    )
    return render_page(
        'Staff dashboard', body, now_detroit,
        read_only=read_only, csrf_token=csrf_token, show_section_nav=True,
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


def render_note_page(root, raw_name, now=None, read_only=False, csrf_token=''):
    now_detroit = (now or datetime.now(TZ)).astimezone(TZ)
    note = load_note(root, raw_name)
    if note is None:
        return 404, render_error_page(
            404, 'Note not found', 'The requested private note does not exist.',
            now_detroit, read_only=read_only,
        )
    body_content = (
        render_markdown(note['content'], root=root)
        if note['content'].strip()
        else '<div class="empty-state">This note is empty.</div>'
    )
    edit_btn = (
        ''
        if read_only
        else f'<button type="button" id="note-edit-btn" class="btn btn-sm" data-note-name="{e(note["name"])}">Edit</button>'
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
        f'<div id="note-view">{body_content}</div>'
        f'{editor_html}'
        '</section>'
    )
    return 200, render_page(
        f'Note {note["name"]} | Staff dashboard', body, now_detroit,
        read_only=read_only, csrf_token=csrf_token,
    )


def render_job_page(root, ticket, now=None, read_only=False, csrf_token=''):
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
        render_markdown(reply_text, root=root)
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
    server_version = 'StaffDashboard/1'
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

    def _read_post_payload(self):
        raw_len = self.headers.get('Content-Length')
        if raw_len is None:
            return {}
        try:
            length = int(raw_len.strip())
        except ValueError:
            raise ValueError('Invalid Content-Length header.')
        if length < 0:
            raise ValueError('Invalid Content-Length header.')
        if length > MAX_POST_BYTES:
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
        split = urllib.parse.urlsplit(self.path)
        path = split.path
        now_detroit = datetime.now(TZ)

        if path == '/api/health':
            self._send_json(200, {'status': 'ok', 'read_only': read_only}, head_only=head_only)
            return

        if path == '/style.css':
            self._send_bytes(
                200, 'text/css; charset=utf-8', STYLESHEET.encode('utf-8'), head_only=head_only
            )
            return

        if path == '/favicon.svg':
            self._send_bytes(
                200, 'image/svg+xml; charset=utf-8', FAVICON_SVG, head_only=head_only
            )
            return

        if path == '/favicon.png':
            self._send_bytes(200, 'image/png', FAVICON_PNG, head_only=head_only)
            return

        if path == '/favicon.ico':
            self._send_bytes(200, 'image/x-icon', FAVICON_ICO, head_only=head_only)
            return

        if path == '/app.js':
            self._send_bytes(
                200, 'application/javascript; charset=utf-8', APP_JS.encode('utf-8'), head_only=head_only
            )
            return

        if path.startswith('/api/chat/'):
            raw_role = path[len('/api/chat/'):]
            try:
                role = validate_route_segment(raw_role, 'role')
                params = urllib.parse.parse_qs(split.query)
                limit = 25
                if 'messages' in params and params['messages']:
                    try:
                        limit = int(params['messages'][-1])
                    except ValueError:
                        raise ValueError('messages query parameter must be an integer.')
                data = fetch_chat_thread(root, role, limit, self.server.t3_runner)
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
                    render_home(root, now=now_detroit, read_only=read_only, csrf_token=csrf_token),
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
                    root, raw_name, now=now_detroit, read_only=read_only, csrf_token=csrf_token
                )
                self._send_html(status, page, head_only=head_only)
                return

            if path.startswith('/job/'):
                raw_ticket = path[len('/job/'):]
                ticket = validate_route_segment(raw_ticket, 'ticket identifier')
                status, page = render_job_page(
                    root, ticket, now=now_detroit, read_only=read_only, csrf_token=csrf_token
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
            path in ('/api/commitments/add', '/api/commitments/update', '/api/priorities')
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
            payload = self._read_post_payload()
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
                result = save_priorities(root, payload['content'])
                self._send_json(200, result)
                return

            if path.startswith('/api/note/'):
                raw_name = path[len('/api/note/'):]
                if 'content' not in payload:
                    raise ValueError('Missing content field.')
                result = save_note(root, raw_name, payload['content'])
                self._send_json(200, result)
                return

            if path.startswith('/api/chat/'):
                raw_role = path[len('/api/chat/'):]
                role = validate_route_segment(raw_role, 'role')
                msg = payload.get('message') if 'message' in payload else payload.get('prompt')
                result = send_chat_message(root, role, msg, self.server.t3_runner)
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
        except T3UnavailableError as exc:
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
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    server = create_server(args.host, args.port, root=args.root, read_only=args.read_only)
    host_display = (
        f'[{server.server_address[0]}]'
        if ':' in server.server_address[0]
        else server.server_address[0]
    )
    actual_port = server.server_address[1]
    mode = 'read-only' if server.read_only else 'interactive'
    print(f'Staff dashboard ({mode}) listening on http://{host_display}:{actual_port}', flush=True)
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
